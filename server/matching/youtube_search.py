from __future__ import annotations

from html import unescape

from rapidfuzz import fuzz

from server.matching.normalize import normalize

from server.config import AppConfig
from server.logging_setup import get_logger
from server.matching.blacklist import Blacklist
from server.matching.youtube_api import YoutubeApiClient, YoutubeApiError, is_playable
from server.models import Candidate

log = get_logger("match.youtube")


class SearchUnavailable(Exception):
    """The API refused to answer, so nothing is known about this track yet.

    Distinct from finding no match: that is an answer, and repeating it wastes
    quota. This one means the question was never asked, and is worth asking
    again once the API is willing.
    """

_POSITIVE_TERMS = [
    "official", "official music video", "mv", "music video", "pv",
    " op", " ed", "opening", "ending", "ノンクレジット", "ノンクレ", "公式",
]

_NEGATIVE_TERMS = [
    "cover", "歌ってみた", "karaoke", "カラオケ", "instrumental", "reaction",
    "piano", "guitar", "nightcore", "slowed", "sped up", "speed up", "shorts", "short",
]

# Not excluded outright — only used as a fallback candidate pool when nothing official is found.
_LOW_PRIORITY_TERMS = ["amv", "mad", "remix"]

_LABEL_HINTS = [
    "vevo", "records", "music", "aniplex", "sony music", "avex", "lantis",
    "geneon", "pony canyon", "ポニーキャニオン", "flying dog", "king records",
]


def manual_query(artist: str, title: str) -> str:
    """What a DJ typing an artist and a title means by it.

    Deliberately not the staged, keyword-padded queries the automatic search
    uses. Those exist to make an unattended guess defensible; here a person is
    reading the results, and adding "official" behind their back only pushes the
    thing they were looking for off the first page.
    """
    return " ".join(part for part in (artist.strip(), title.strip()) if part)


def manual_search(
    config: AppConfig, query: str, blacklist: Blacklist, *, limit: int | None = None
) -> list[Candidate]:
    """Top results for a hand-typed query, in YouTube's own order.

    Blocking (HTTP) — run via ``asyncio.to_thread``. Nothing is re-ranked: the
    DJ asked to choose from the top results, and quietly reordering them makes
    "the third one" mean something different on screen than it does on YouTube.
    ``score`` still carries the official-ness heuristic so the page can hint at
    it, but it never changes the order.
    """
    from server.matching.youtube_scrape import ScrapeUnavailable, check_embeddable, search

    query = query.strip()
    if not query:
        return []
    wanted = min(20, limit or config.youtube.manual_results)
    try:
        entries = search(query, wanted + 5)
    except ScrapeUnavailable as exc:
        raise SearchUnavailable(str(exc)) from exc

    candidates: list[Candidate] = []
    for entry in entries:
        if blacklist.is_blocked(entry["video_id"], entry.get("channel_id")):
            continue
        channel = entry.get("channel", "")
        official = _official_score(channel, query)
        candidates.append(
            Candidate(
                video_id=entry["video_id"],
                title=entry["title"],
                channel=channel,
                channel_id=entry.get("channel_id"),
                score=_content_score(f"{entry['title']} {channel}", query) + official,
                official_score=official,
                thumbnail=entry.get("thumbnail"),
                duration=entry.get("length") or None,
                views=entry.get("views") or None,
                live=bool(entry.get("live")),
            )
        )
        if len(candidates) >= wanted:
            break

    playable = check_embeddable([c.video_id for c in candidates])
    for candidate in candidates:
        candidate.embeddable = playable.get(candidate.video_id)
    return candidates


def _query_stages(artist: str, title: str) -> list[str]:
    return [
        f"{artist} {title} official",
        f"{artist} {title} Music Video",
        f"{title} アニメ OP",
        f"{title} アニメ ED",
        f"{title} ノンクレジット OP",
        f"{title} ゲーム OP",
        f"{artist} {title} PV",
        f"{artist} {title}",
    ]


def _content_score(text: str, query_title: str) -> float:
    text = text.lower()
    remix_in_original = "remix" in query_title.lower()
    score = 0.0

    for term in _POSITIVE_TERMS:
        if term in text:
            score += 2.0

    for term in _NEGATIVE_TERMS:
        if term in text:
            score -= 5.0

    for term in _LOW_PRIORITY_TERMS:
        if term == "remix" and remix_in_original:
            continue
        if term in text:
            score -= 3.0

    return score


def _official_score(channel_title: str, artist: str) -> float:
    channel_lower = channel_title.lower()
    channel_compact = channel_lower.replace(" ", "")  # "FlyingDog" vs "flying dog"
    score = 0.0

    if channel_title.strip().endswith("- Topic"):
        score += 4.0  # YouTube auto-generated official artist channel — strong signal

    name_similarity = fuzz.token_sort_ratio(channel_lower, artist.lower())
    if name_similarity >= 85:
        score += 3.0

    if any(hint in channel_lower or hint.replace(" ", "") in channel_compact for hint in _LABEL_HINTS):
        score += 2.0

    if "official" in channel_lower:
        score += 1.0

    return score


def matches_track(artist: str, title: str, candidate: Candidate) -> bool:
    """Official-looking labels cannot compensate for a different track."""
    song = normalize(title)
    name = normalize(artist)
    text = normalize(candidate.title)
    channel = normalize(candidate.channel)
    if not song or not name or candidate.live:
        return False
    if song not in text or not (name in text or name in channel):
        return False
    return not any(word in text and word not in song for word in
                   ("cover", "歌ってみた", "カラオケ", "karaoke", "reaction", "remix", "shorts"))


def search_candidates(
    config: AppConfig, artist: str, title: str, blacklist: Blacklist, client: YoutubeApiClient,
    *, query: str | None = None,
) -> list[Candidate]:
    """Blocking call (HTTP) — run via asyncio.to_thread. Staged search.list calls, stopping as
    soon as a candidate crosses the auto-accept threshold, to conserve quota. Ends with a single
    videos.list call to verify embeddability of the shortlist."""

    if not client.available:
        log.warning("YOUTUBE_API_KEY not configured — skipping YouTube search")
        return []

    seen: dict[str, Candidate] = {}
    threshold = config.youtube.auto_accept_score_threshold
    max_stages = config.youtube.max_search_stages

    # Cooldown applies once per track (between this track's search session and the previous
    # one), not between stages of the same track — see YoutubeApiClient.wait_for_cooldown().
    try:
        client.wait_for_cooldown()
    except YoutubeApiError as exc:
        raise SearchUnavailable(str(exc)) from exc

    # A manual query keeps the typed words. The live mode uses one search
    # even with an older portable config that specified three fallback stages.
    automatic = getattr(config.youtube, "auto_search_enabled", False)
    wide = automatic or query is not None
    queries = [query] if query else _query_stages(artist, title)[:1 if automatic else max_stages]
    ranked: list[Candidate] = []
    for stage_num, query in enumerate(queries, start=1):
        try:
            items = client.search(query, 25 if wide else config.youtube.max_results_per_query)
        except YoutubeApiError as exc:
            log.warning("youtube search stage %d failed: %s", stage_num, exc)
            # "Nothing matched" and "the API would not answer" both ended up as
            # an empty list, so a track blocked by rate limiting fell to the
            # fallback and was never looked for again. Marked here so the caller
            # can tell the difference and come back to it.
            if not seen:
                raise SearchUnavailable(str(exc)) from exc
            break

        for item in items:
            video_id = item.get("id", {}).get("videoId")
            snippet = item.get("snippet", {})
            if not video_id or video_id in seen:
                continue
            channel_id = snippet.get("channelId")
            if blacklist.is_blocked(video_id, channel_id):
                continue

            entry_title = unescape(snippet.get("title", ""))
            channel_title = unescape(snippet.get("channelTitle", ""))
            content_score = _content_score(f"{entry_title} {channel_title}", title)
            official_score = _official_score(channel_title, artist)

            seen[video_id] = Candidate(
                video_id=video_id,
                title=entry_title,
                channel=channel_title,
                channel_id=channel_id,
                score=content_score + official_score,
                live=snippet.get("liveBroadcastContent") in ("live", "upcoming"),
                official_score=official_score,
                thumbnail=(snippet.get("thumbnails", {}).get("medium", {}) or {}).get("url"),
            )

        ranked = sorted(seen.values(), key=lambda c: (matches_track(artist, title, c), c.score), reverse=True)
        if ranked and matches_track(artist, title, ranked[0]) and ranked[0].score >= threshold:
            log.info(
                "stage %d yielded score %.1f >= threshold %.1f, stopping search early",
                stage_num, ranked[0].score, threshold,
            )
            break

    limit = 20 if wide else max(1, min(20, config.youtube.max_candidates))
    # Verify extra hits in the same batch to fill gaps left by blocked videos.
    shortlist = ranked[:50]
    if not shortlist:
        return []

    try:
        verification = client.verify([c.video_id for c in shortlist])
    except YoutubeApiError as exc:
        log.warning("videos.list verification failed: %s (keeping unverified shortlist)", exc)
        verification = None

    playable: list[Candidate] = []
    rejected = getattr(client, "output_rejected", None)
    for c in shortlist:
        if rejected and rejected(c.video_id):
            continue
        if verification is None:
            # Allow a manual preview but never auto-accept an unchecked result.
            playable.append(c)
            continue
        status = verification.get(c.video_id)
        c.embeddable = status is not None and is_playable(status)
        if c.embeddable:
            playable.append(c)
        else:
            log.info("dropping non-playable candidate %s (%s)", c.video_id, status)

    return playable[:limit]
