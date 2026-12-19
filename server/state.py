from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass, field
from typing import Any

from server.detection.base import TrackInfo
from server.models import Candidate, VideoSource


@dataclass
class AppState:
    current_track: TrackInfo | None = None
    current_source: VideoSource | None = None
    manual: bool = False  # manual fallback, also restored on OBS reconnect
    manual_output: bool = False  # explicit ready-deck override
    candidates: list[Candidate] = field(default_factory=list)
    status: str = "starting"  # starting | searching | ready | error
    normalized_key: str | None = None
    youtube_api_configured: bool = False
    last_youtube_error: str | None = None
    last_cache_result: str | None = None  # 'hit' | 'miss' | None
    recent_tracks: list[TrackInfo] = field(default_factory=list)  # newest first, for crossfader UI
    link_connected: bool = False  # independent Bridge realtime liveness
    link_last_packet_ms: float | None = None
    connection_state: str = "DISCONNECTED"
    provider: str | None = None
    rekordbox_version: str | None = None
    tempo_master_deck: int | None = None
    audible_deck: int | None = None
    last_bridge_event: dict | None = None
    last_detection_latency_ms: float | None = None
    last_switch_latency_ms: float | None = None
    decks: dict = field(default_factory=dict)  # per-deck preload state, see DeckStateManager
    # A loaded track whose deck could not be worked out. Its video is prepared
    # anyway; MASTER selecting a deck that holds nothing is what claims it.
    side_lock: str | None = None
    auto_left_deck: int = 0
    read_apple_titles: bool = False
    flx4_swapped: bool = False
    live_fx: dict = field(default_factory=lambda: {
        "fx_target": "both", "effect": "off", "strength": 55, "overlay": "", "opacity": 80,
        "visual": "off", "visual_mode": "missing", "visual_opacity": 55,
        "sync": "off", "bpm": 120, "interval": 4, "auto": False, "anchor": 0,
    })
    prepared_track: dict | None = None
    unassigned_tracks: list[dict] = field(default_factory=list)
    # Deck link takes about half a minute to find the decks at startup. Until it
    # has, the pages say so rather than looking broken.
    deck_link_expected: bool = False
    deck_link_ready: bool = False
    deck_link_detected_count: int = 0
    deck_link_required_count: int = 2

    _clients: set[Any] = field(default_factory=set, repr=False)

    @property
    def client_count(self) -> int:
        return len(self._clients)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    async def register(self, ws) -> None:
        async with self._lock:
            self._clients.add(ws)

    async def unregister(self, ws) -> None:
        async with self._lock:
            self._clients.discard(ws)

    _visual_track: tuple[str, str] | None = field(default=None, init=False, repr=False)
    _visual_pick: str | None = field(default=None, init=False, repr=False)
    _visual_bag: list[str] = field(default_factory=list, init=False, repr=False)

    def visual_settings(self) -> dict:
        """Keep one choice across OBS clients, reloads, cueing and slider changes."""
        if self.live_fx.get("visual") != "random":
            return self.live_fx
        playing = {str(n): d for n, d in self.decks.items() if d.get("playing")}
        deck = playing.get(str(self.tempo_master_deck))
        if len(playing) == 1:
            deck = next(iter(playing.values()))
        key = None
        if deck and deck.get("title"):
            key = (deck.get("artist") or "", deck["title"])
        elif not self.decks and self.current_track and self.status == "ready":
            key = (self.current_track.artist, self.current_track.title)
        if key:
            key = tuple(part.strip().casefold() for part in key)
        if self._visual_pick is None or (key and self._visual_track and key != self._visual_track):
            if not self._visual_bag:
                self._visual_bag = ["tunnel", "laser", "particles", "kaleido", "shader", "spectrum"]
                random.shuffle(self._visual_bag)
                if self._visual_bag[-1] == self._visual_pick:
                    self._visual_bag[0], self._visual_bag[-1] = self._visual_bag[-1], self._visual_bag[0]
            self._visual_pick = self._visual_bag.pop()
        if key:
            self._visual_track = key
        return {**self.live_fx, "resolved_visual": self._visual_pick}

    def snapshot(self) -> dict:
        return {
            "type": "state",
            "key": self.normalized_key,
            "manual": self.manual,
            "manual_output": self.manual_output,
            "track": (
                {"artist": self.current_track.artist, "title": self.current_track.title}
                if self.current_track
                else None
            ),
            "source": (
                {
                    "kind": self.current_source.kind,
                    "play_url": self.current_source.play_url,
                    "label": self.current_source.label,
                    "video_id": self.current_source.video_id,
                    "channel_name": self.current_source.channel_name,
                }
                if self.current_source
                else None
            ),
            "candidates": [
                {
                    "video_id": c.video_id,
                    "title": c.title,
                    "channel": c.channel,
                    "score": c.score,
                    "official_score": c.official_score,
                    "embeddable": c.embeddable,
                    "thumbnail": c.thumbnail,
                }
                for c in self.candidates
            ],
            "status": self.status,
            "youtube_api_configured": self.youtube_api_configured,
            "last_youtube_error": self.last_youtube_error,
            "last_cache_result": self.last_cache_result,
            "recent_tracks": [
                {"artist": t.artist, "title": t.title} for t in self.recent_tracks
            ],
            "link_connected": self.link_connected,
            "link_last_packet_ms": self.link_last_packet_ms,
            "connection_state": self.connection_state,
            "provider": self.provider,
            "rekordbox_version": self.rekordbox_version,
            "tempo_master_deck": self.tempo_master_deck,
            "audible_deck": self.audible_deck,
            "last_bridge_event": self.last_bridge_event,
            "last_detection_latency_ms": self.last_detection_latency_ms,
            "last_switch_latency_ms": self.last_switch_latency_ms,
            "decks": self.decks,
            "side_lock": self.side_lock,
            "auto_left_deck": self.auto_left_deck,
            "read_apple_titles": self.read_apple_titles,
            "flx4_swapped": self.flx4_swapped,
            "live_fx": self.visual_settings(),
            "prepared_track": self.prepared_track,
            "unassigned_tracks": self.unassigned_tracks,
            "deck_link_expected": self.deck_link_expected,
            "deck_link_ready": self.deck_link_ready,
            "deck_link_detected_count": self.deck_link_detected_count,
            "deck_link_required_count": self.deck_link_required_count,
        }

    async def broadcast(self, message: dict) -> None:
        payload = json.dumps(message, ensure_ascii=False)
        async with self._lock:
            dead = set()
            for ws in self._clients:
                try:
                    await ws.send_text(payload)
                except Exception:
                    dead.add(ws)
            self._clients -= dead

    async def broadcast_state(self) -> None:
        await self.broadcast(self.snapshot())
