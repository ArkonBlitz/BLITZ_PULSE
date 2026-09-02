from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from bridge.normalize import track_key


class PlayState(str, Enum):
    UNKNOWN = "UNKNOWN"
    STOPPED = "STOPPED"
    CUED = "CUED"
    PLAYING = "PLAYING"


class ConnectionState(str, Enum):
    CONNECTED = "CONNECTED"
    DEGRADED = "DEGRADED"
    DISCONNECTED = "DISCONNECTED"


@dataclass(frozen=True)
class Track:
    artist: str
    title: str
    album: str = ""
    track_id: str | None = None

    @property
    def key(self) -> str:
        return track_key(self.artist, self.title)

    def snapshot(self) -> dict[str, Any]:
        return {
            "artist": self.artist,
            "title": self.title,
            "album": self.album,
            "track_id": self.track_id,
        }


@dataclass
class DeckState:
    deck: int
    track: Track | None = None
    play_state: PlayState = PlayState.UNKNOWN
    playing: bool = False
    position: float | None = None
    is_tempo_master: bool = False
    # Reserved for Phase 2. It is intentionally not derived from tempo-master state.
    is_audible: bool | None = None
    audibility_score: float | None = None
    last_received_timestamp: float | None = None

    def snapshot(self) -> dict[str, Any]:
        track = self.track.snapshot() if self.track else None
        return {
            "deck": self.deck,
            "track": track,
            "artist": self.track.artist if self.track else "",
            "title": self.track.title if self.track else "",
            "album": self.track.album if self.track else "",
            "track_id": self.track.track_id if self.track else None,
            "play_state": self.play_state.value,
            "playing": self.playing,
            "position": self.position,
            "tempo_master": self.is_tempo_master,
            "audible": self.is_audible,
            "audibility_score": self.audibility_score,
            "last_received_timestamp": self.last_received_timestamp,
        }

