"""Niconico metadata only. Playback stays inside the external player."""
from __future__ import annotations

import asyncio
import logging
import re
from urllib.parse import urlparse
from xml.etree import ElementTree

import requests

from server.matching.normalize import normalize
from server.matching.youtube_search import SearchUnavailable, matches_track, manual_query
from server.models import Candidate

ID = re.compile(r"(?:sm|so|nm)[0-9]{1,12}")
SNAPSHOT = "https://snapshot.search.nicovideo.jp/api/v2/snapshot/video/contents/search"


def extract(value: str) -> str | None:
    value = value.strip()
    if value.startswith("nico:"):
        value = value[5:]
    elif "://" in value:
        try:
            url = urlparse(value)
        except ValueError:
            return None
        if url.scheme not in ("https", "http"):
            return None
        if url.hostname == "nico.ms":
            value = url.path.strip("/")
        elif url.hostname in ("www.nicovideo.jp", "nicovideo.jp", "sp.nicovideo.jp",
                               "embed.nicovideo.jp") and url.path.startswith("/watch/"):
            value = url.path[7:].rstrip("/")
        else:
            return None
    return "nico:" + value if ID.fullmatch(value) else None


def metadata(raw_id):
    """Only check the highest-ranked few. Unknown entries need a manual preview."""
    try:
        r = requests.get("https://ext.nicovideo.jp/api/getthumbinfo/" + raw_id, timeout=3)
        r.raise_for_status()
        doc = ElementTree.fromstring(r.content)
    except (requests.RequestException, ElementTree.ParseError):
        return None, ""
    if doc.findtext("thumb/video_id") != raw_id:
        return None, ""
    flag = doc.findtext("thumb/embeddable")
    return (flag == "1" if flag in ("0", "1") else None,
            doc.findtext("thumb/user_nickname") or doc.findtext("thumb/ch_name") or "")


def search(artist, title, blacklist, client, query=None):
    words = query or manual_query(artist, title)
    if not words:
        return []
    try:
        r = requests.get(SNAPSHOT, params={
            "q": words, "targets": "title,tags", "_context": "BLITZ-PULSE",
            "fields": "contentId,title,thumbnailUrl,lengthSeconds,viewCounter,userId,channelId,tags",
            "_sort": "-viewCounter", "_limit": 25,
        }, timeout=5)
        r.raise_for_status()
        rows = r.json()["data"]
        if not isinstance(rows, list):
            raise ValueError
    except (requests.RequestException, KeyError, ValueError, TypeError):
        raise SearchUnavailable("ニコニコ動画の検索に失敗しました") from None
    result = []
    checked = 0
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("title"), str):
            continue
        raw = str(row.get("contentId") or "")
        if not ID.fullmatch(raw) or raw in seen:
            continue
        seen.add(raw)
        vid = "nico:" + raw
        owner = row.get("channelId") or row.get("userId")
        channel = "nico:" + str(owner) if owner else None
        if blacklist.is_blocked(vid, channel) or client.output_rejected(vid):
            continue
        name = row.get("title") or ""
        allowed, author = None, ""
        if checked < 3:
            checked += 1
            allowed, author = metadata(raw)
            if allowed is False:
                continue
        try:
            seconds = int(row.get("lengthSeconds") or 0)
            views = int(row.get("viewCounter") or 0)
        except (ValueError, TypeError):
            continue
        thumb = row.get("thumbnailUrl") or ""
        candidate = Candidate(
            video_id=vid, title=name, channel=author or "ニコニコ動画", channel_id=channel,
            score=0, embeddable=allowed, views=f"{views:,} 再生",
            duration=f"{seconds // 60}:{seconds % 60:02d}" if seconds else None,
            thumbnail=thumb if re.match(r"https://[\w.-]+\.nimg\.jp/", thumb) else None,
        )
        words_in_video = normalize(name + " " + (row.get("tags") or ""))
        alternate = any(term in words_in_video and term not in normalize(title) for term in
                        ("歌ってみた", "踊ってみた", "弾いてみた", "演奏してみた", "カバー",
                         "作ってみた", "替え歌", "手描き", "mad", "remix", "カラオケ", "歌わせてみた"))
        if matches_track(artist, title, candidate) and not alternate:
            original = any(term in words_in_video for term in ("オリジナル曲", "公式", "original", "mv"))
            if original or (author and normalize(author) == normalize(artist)):
                candidate.score = 8 if original else 6
        result.append(candidate)
    return result[:20]


async def combined(youtube_job, nico_job):
    """Each backend may fail independently. Keep the best of both on screen."""
    jobs = [job for job in (youtube_job, nico_job) if job is not None]
    groups = await asyncio.gather(*jobs, return_exceptions=True)
    for group in groups:
        if isinstance(group, SearchUnavailable):
            logging.getLogger("match.search").warning("%s", group)
        if isinstance(group, BaseException) and not isinstance(group, SearchUnavailable):
            raise group
    good = [group for group in groups if isinstance(group, list)]
    if not good:
        if groups:
            raise groups[0]
        return []
    if len(good) == 1:
        if not good[0] and len(groups) > 1:
            raise next(g for g in groups if isinstance(g, SearchUnavailable))
        return good[0][:20]
    yt, nico = good
    # Reserve space for both sources, filling unused slots from the other.
    nico.sort(key=lambda c: c.score, reverse=True)
    hits = yt[:max(10, 20-len(nico))] + nico[:max(10, 20-len(yt))]
    return sorted(hits, key=lambda c: (c.embeddable is True, c.score), reverse=True)[:20]
