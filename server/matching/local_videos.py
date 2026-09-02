from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time

from rapidfuzz import fuzz

from server.config import AppConfig
from server.logging_setup import get_logger
from server.matching.normalize import normalize

log = get_logger("match.local")


@dataclass
class LocalVideo:
    path: Path
    stem_normalized: str


class LocalVideoIndex:
    """Scans `local_video.directory` for files like "Artist - Title.mp4" (or "Title - Artist.mp4"
    — word order doesn't matter, see below) and fuzzy-matches them against detected tracks.
    Rebuilt on demand (cheap: filesystem listing only)."""

    def __init__(self, config: AppConfig):
        self._config = config
        self._videos: list[LocalVideo] = []
        self._last_refresh = 0.0
        self.refresh()

    def refresh(self) -> None:
        directory = self._config.resolve_path(self._config.local_video.directory)
        videos: list[LocalVideo] = []
        if directory.exists():
            exts = set(self._config.local_video.extensions)
            for path in directory.rglob("*"):
                if path.is_file() and path.suffix.lower() in exts:
                    stem = normalize(path.stem.replace("-", " ").replace("_", " "))
                    videos.append(LocalVideo(path=path, stem_normalized=stem))
        previous = tuple(video.path for video in self._videos)
        self._videos = videos
        self._last_refresh = time.monotonic()
        current = tuple(video.path for video in videos)
        if current != previous:
            log.info("local video index: %d files", len(videos))

    def refresh_if_due(self, interval_seconds: float = 2.0) -> None:
        """Notice newly added videos without requiring an admin-page rescan."""
        if time.monotonic() - self._last_refresh >= interval_seconds:
            self.refresh()

    def paths(self) -> list[Path]:
        return [video.path for video in self._videos]

    def find(self, artist: str, title: str) -> Path | None:
        self.refresh_if_due()
        if not self._videos:
            return None
        # token_sort_ratio is word-order independent, so "Artist - Title" and "Title - Artist"
        # filenames both match the same query.
        query = normalize(f"{artist} {title}")
        best: tuple[float, LocalVideo | None] = (0.0, None)
        for video in self._videos:
            score = fuzz.token_sort_ratio(query, video.stem_normalized)
            if score > best[0]:
                best = (score, video)

        threshold = self._config.local_video.fuzzy_match_threshold
        if best[1] is not None and best[0] >= threshold:
            log.info("local match: '%s' -> %s (score=%.0f)", query, best[1].path.name, best[0])
            return best[1].path
        return None
