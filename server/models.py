from __future__ import annotations

from dataclasses import dataclass, field
from time import time


@dataclass
class VideoSource:
    """A resolved playable video, independent of where it came from.

    For kind == 'youtube', playback happens entirely client-side via the official YouTube
    IFrame Player API using `video_id` (see server/web/static/output.js) — `play_url` is unused.
    For kind in ('local', 'fallback'), `play_url` is a same-origin path served by
    server/web static mounts and played through a plain <video> element.
    """

    kind: str  # 'local' | 'youtube' | 'niconico' | 'fallback'
    label: str  # human readable, for admin UI / logs
    play_url: str | None = None  # local/fallback: /media/... path
    video_id: str | None = None  # youtube: official video id
    channel_name: str | None = None
    resolved_at: float = field(default_factory=time)


@dataclass
class Candidate:
    video_id: str
    title: str
    channel: str
    channel_id: str | None
    score: float
    official_score: float = 0.0
    duration: str | None = None
    thumbnail: str | None = None
    embeddable: bool | None = None  # confirmed via videos.list; None = not yet verified
    # Shown next to a hand-picked candidate so the DJ can tell a full song from
    # a 30-second clip, and a stream from a video, before choosing it.
    views: str | None = None
    live: bool = False

    @property
    def url(self) -> str:
        if self.video_id.startswith("nico:"):
            return f"https://www.nicovideo.jp/watch/{self.video_id[5:]}"
        return f"https://www.youtube.com/watch?v={self.video_id}"
