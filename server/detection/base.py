from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class TrackInfo:
    artist: str
    title: str
    source: str  # 'rekordbox' | 'audio_recognition'

    @property
    def display(self) -> str:
        return f"{self.artist} - {self.title}"


class Detector(Protocol):
    """Detects the currently playing track. Returns None if unknown."""

    async def poll(self) -> TrackInfo | None: ...
