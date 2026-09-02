"""Search YouTube without the Data API.

The Data API needs a key the DJ has to create, bills every search against a
daily quota, and answers 429 during a set — the one time the search is actually
wanted. This reads the public results page instead: no key, no quota, and the
results arrive in YouTube's own ranking order, which is what somebody typing a
song name is expecting to see.

The results page ships its data as one JSON blob assigned to ``ytInitialData``
in a script tag. That blob's shape is YouTube's, not ours, so everything here
walks it defensively: unknown keys are skipped, a renderer missing a video id is
dropped, and a page that yields nothing recognisable raises rather than quietly
returning an empty list — "YouTube changed the page" and "no such song" must not
look the same to the caller.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote_plus

from server.logging_setup import get_logger

log = get_logger("match.youtube_scrape")

_RESULTS_URL = "https://www.youtube.com/results?search_query={query}&sp={filter}"

# YouTube's own "Type: Video" search filter, so playlists, channels and shelves
# never take one of the ten places the DJ is choosing from.
_VIDEO_ONLY = "EgIQAQ%3D%3D"

_OEMBED_URL = "https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"

# A plain browser request. Without a UA the page comes back in a stripped form
# with no ytInitialData at all; without the consent cookie an EU IP is bounced
# to a consent interstitial that has no results on it.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ja,en;q=0.8",
}
_COOKIES = {"CONSENT": "YES+cb"}

_INITIAL_DATA = re.compile(r"ytInitialData\s*=\s*(\{.*?\})\s*;\s*</script>", re.DOTALL)


class ScrapeUnavailable(Exception):
    """The results page could not be read or understood.

    Never raised for an honest "no results": that is an answer, and the caller
    shows it as one.
    """


def _text(node) -> str:
    """Pull a string out of YouTube's several text shapes."""
    if not isinstance(node, dict):
        return ""
    if isinstance(node.get("simpleText"), str):
        return node["simpleText"]
    runs = node.get("runs")
    if isinstance(runs, list):
        return "".join(run.get("text", "") for run in runs if isinstance(run, dict))
    return ""


def _walk(node, key: str):
    """Every value stored under ``key`` anywhere in the blob.

    The path to the result list has moved between page versions (sectionList vs
    richGrid vs an inserted shelf), so the renderers are collected by name
    rather than by a path that would need editing every time.
    """
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key:
                yield value
            else:
                yield from _walk(value, key)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item, key)


def _thumbnail(renderer: dict, video_id: str) -> str:
    thumbnails = (renderer.get("thumbnail") or {}).get("thumbnails")
    if isinstance(thumbnails, list) and thumbnails:
        url = thumbnails[-1].get("url")
        if isinstance(url, str) and url:
            return url
    return f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"


def _parse(payload: dict, limit: int) -> list[dict]:
    results: list[dict] = []
    seen: set[str] = set()
    for renderer in _walk(payload, "videoRenderer"):
        if not isinstance(renderer, dict):
            continue
        video_id = renderer.get("videoId")
        if not isinstance(video_id, str) or video_id in seen:
            continue
        title = _text(renderer.get("title"))
        if not title:
            continue
        owner = renderer.get("ownerText") or renderer.get("longBylineText") or {}
        channel_id = None
        runs = owner.get("runs") if isinstance(owner, dict) else None
        if isinstance(runs, list) and runs:
            endpoint = (runs[0].get("navigationEndpoint") or {}).get("browseEndpoint") or {}
            browse_id = endpoint.get("browseId")
            if isinstance(browse_id, str):
                channel_id = browse_id
        # A stream that has not started, or is running now, is not something to
        # cue behind a track. Marked rather than dropped: the DJ can still see
        # why the obvious hit is missing.
        badges = " ".join(_text(badge) for badge in _walk(renderer, "label") if isinstance(badge, dict))
        length = _text(renderer.get("lengthText"))
        seen.add(video_id)
        results.append(
            {
                "video_id": video_id,
                "title": title,
                "channel": _text(owner),
                "channel_id": channel_id,
                "thumbnail": _thumbnail(renderer, video_id),
                "length": length,
                "views": _text(renderer.get("shortViewCountText")),
                "published": _text(renderer.get("publishedTimeText")),
                # No length is how a live or upcoming stream presents itself.
                "live": not length or "LIVE" in badges.upper(),
            }
        )
        if len(results) >= limit:
            break
    return results


def search(query: str, limit: int = 10, *, timeout: float = 10.0) -> list[dict]:
    """Top results for ``query``, in YouTube's order. Blocking — use a thread."""
    import requests

    url = _RESULTS_URL.format(query=quote_plus(query), filter=_VIDEO_ONLY)
    log.info("youtube results page query=%r", query)
    try:
        response = requests.get(url, headers=_HEADERS, cookies=_COOKIES, timeout=timeout)
    except requests.RequestException as exc:
        raise ScrapeUnavailable(f"YouTubeに接続できませんでした: {exc}") from exc
    if response.status_code != 200:
        raise ScrapeUnavailable(f"YouTubeが応答しませんでした (HTTP {response.status_code})")

    match = _INITIAL_DATA.search(response.text)
    if match is None:
        raise ScrapeUnavailable(
            "YouTubeの検索結果を読み取れませんでした。"
            "ページの形式が変わった可能性があります"
        )
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise ScrapeUnavailable(f"YouTubeの検索結果を解析できませんでした: {exc}") from exc
    return _parse(payload, limit)


def check_embeddable(video_ids: list[str], *, timeout: float = 5.0) -> dict[str, bool]:
    """Which of these can actually be played in the output page.

    oEmbed needs no key and refuses (401/403) exactly the videos that have
    embedding switched off, which is the failure the DJ must not discover on
    stage. Anything that cannot be determined is reported as playable: a guess
    that hides a working video is worse than one that shows a broken one, and
    the DJ can see the result either way.
    """
    import requests

    def one(video_id: str) -> tuple[str, bool]:
        try:
            response = requests.get(
                _OEMBED_URL.format(video_id=video_id),
                headers=_HEADERS,
                timeout=timeout,
            )
        except requests.RequestException:
            return video_id, True
        if response.status_code in (401, 403):
            return video_id, False
        return video_id, True

    if not video_ids:
        return {}
    with ThreadPoolExecutor(max_workers=min(10, len(video_ids))) as pool:
        return dict(pool.map(one, video_ids))
