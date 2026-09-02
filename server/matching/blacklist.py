from __future__ import annotations

import json
from datetime import datetime, timezone

from server.config import AppConfig
from server.logging_setup import get_logger

log = get_logger("match.blacklist")


class Blacklist:
    def __init__(self, config: AppConfig):
        self._path = config.resolve_path(config.blacklist.path)
        self._video_ids: set[str] = set()
        self._channel_ids: set[str] = set()
        self.reload()

    def reload(self) -> None:
        if self._path.exists():
            with open(self._path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self._video_ids = set(data.get("video_ids", []))
            self._channel_ids = set(data.get("channel_ids", []))
        else:
            self._video_ids = set()
            self._channel_ids = set()

    def is_blocked(self, video_id: str | None, channel_id: str | None = None) -> bool:
        if video_id and video_id in self._video_ids:
            return True
        if channel_id and channel_id in self._channel_ids:
            return True
        return False

    def add_video(self, video_id: str, reason: str = "") -> None:
        self._video_ids.add(video_id)
        self._save()
        log.info("blacklisted video_id=%s reason=%s", video_id, reason)

    def add_channel(self, channel_id: str, reason: str = "") -> None:
        self._channel_ids.add(channel_id)
        self._save()
        log.info("blacklisted channel_id=%s reason=%s", channel_id, reason)

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._path, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "video_ids": sorted(self._video_ids),
                    "channel_ids": sorted(self._channel_ids),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                fh,
                ensure_ascii=False,
                indent=2,
            )
