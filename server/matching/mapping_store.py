from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from server.config import AppConfig
from server.logging_setup import get_logger
from server.matching.normalize import track_key

log = get_logger("match.mapping")


class MappingStore:
    """User-curated overrides (mapping.json). Always takes priority over auto search, and is
    only ever written to when the DJ explicitly confirms a choice in the admin UI."""

    def __init__(self, config: AppConfig):
        self._path = config.resolve_path(config.mapping.path)
        self._data: dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        if self._path.exists():
            with open(self._path, "r", encoding="utf-8") as fh:
                self._data = json.load(fh)
        else:
            self._data = {}

    def get(self, artist: str, title: str) -> dict | None:
        return self._data.get(track_key(artist, title))

    def set(self, artist: str, title: str, entry: dict) -> None:
        self._data[track_key(artist, title)] = entry
        self._save()

    def items(self) -> dict[str, Any]:
        return dict(self._data)

    def delete_key(self, key: str) -> bool:
        if key not in self._data:
            return False
        del self._data[key]
        self._save()
        return True

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._path, "w", encoding="utf-8") as fh:
            json.dump(self._data, fh, ensure_ascii=False, indent=2, sort_keys=True)
        log.info("mapping.json updated (%d entries)", len(self._data))
