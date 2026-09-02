from __future__ import annotations

from server.config import AppConfig
from server.detection.base import TrackInfo
from server.logging_setup import get_logger

log = get_logger("nowplaying")


class NowPlayingWriter:
    """Writes plain-text Now Playing files for OBS Text Sources (req. #18)."""

    def __init__(self, config: AppConfig):
        self._config = config
        self._dir = config.resolve_path(config.nowplaying.output_dir)
        self._dir.mkdir(parents=True, exist_ok=True)

    def write(self, track: TrackInfo) -> None:
        files = self._config.nowplaying.files
        combined = self._config.nowplaying.combined_format.format(
            artist=track.artist, title=track.title
        )
        self._write_file(files.artist, track.artist)
        self._write_file(files.title, track.title)
        self._write_file(files.combined, combined)

    def clear(self) -> None:
        files = self._config.nowplaying.files
        for name in (files.artist, files.title, files.combined):
            self._write_file(name, "")

    def _write_file(self, filename: str, content: str) -> None:
        path = self._dir / filename
        try:
            path.write_text(content, encoding="utf-8")
        except OSError as exc:
            log.warning("failed to write %s: %s", path, exc)
