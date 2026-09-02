from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

from server.config import AppConfig
from server.detection.audio_recognition import AudioRecognitionDetector
from server.detection.base import TrackInfo
from server.detection.rekordbox_history import RekordboxHistoryDetector
from server.logging_setup import get_logger
from server.matching.normalize import track_key

log = get_logger("detect.manager")

OnTrackChange = Callable[[TrackInfo], Awaitable[None]]
OnRecentTracksChange = Callable[[list[TrackInfo]], Awaitable[None]]


class DetectionManager:
    """Runs the configured detector(s) on their own cadences, and applies a debounce
    ("track_detection.confirmation_seconds") before firing `on_track_change` — a candidate key
    must be the *most recent* detection continuously for that long before it's treated as "Now
    Playing". This absorbs momentary noise (deck loading, cueing, a track briefly becoming
    master during a crossfade, or a mid-transition audio-recognition misread).

    `rekordbox.detection_method` selects the strategy:
    - "history_db": rekordbox History DB only.
    - "audio":      audio fingerprint recognition only (see detection/audio_recognition.py) —
                     identifies whatever is actually audible, so it has no per-deck ambiguity,
                     at the cost of needing a few seconds of clean audio per check.
    - "auto":       History DB primary, audio recognition as fallback when History is
                     unavailable (requires `recognition.enabled: true`).

    Also exposes the last 2 distinct rekordbox History tracks (`recent_tracks`, history_db/auto
    modes only) so the admin UI can offer a manual "crossfader" override (see `force_confirm`)
    for the 2-deck ambiguity documented in detection/rekordbox_history.py.
    """

    def __init__(
        self,
        config: AppConfig,
        on_track_change: OnTrackChange,
        on_recent_tracks_change: OnRecentTracksChange | None = None,
        suppressed: Callable[[], bool] | None = None,
    ):
        self._config = config
        self._on_track_change = on_track_change
        self._on_recent_tracks_change = on_recent_tracks_change
        # While the realtime Bridge is healthy, this whole manager idles. History-DB polling
        # and audio recognition are degraded fallbacks only.
        self._suppressed = suppressed or (lambda: False)
        self._was_suppressed = False

        method = config.rekordbox.detection_method
        self._use_history = method in ("history_db", "auto")
        self._use_audio_fallback = method == "auto" and config.recognition.enabled
        # `recognition.enabled` has to hold here too. Keying audio-only mode on
        # the method alone made the switch do nothing: recognition kept running
        # and kept overriding the track the bridge had already identified.
        self._audio_only = method == "audio" and config.recognition.enabled

        self._primary = RekordboxHistoryDetector(config) if self._use_history else None
        self._audio = (
            AudioRecognitionDetector(config)
            if (self._use_audio_fallback or self._audio_only)
            else None
        )

        self._confirmed_key: str | None = None
        self._candidate_key: str | None = None
        self._candidate_track: TrackInfo | None = None
        self._candidate_since = 0.0
        self._next_primary_poll = 0.0
        self._next_audio_poll = 0.0
        self._last_recent_keys: list[str] = []
        self._running = False

        log.info(
            "detection mode: %s (history=%s, audio=%s)",
            method, self._primary is not None, self._audio is not None,
        )

    async def run(self) -> None:
        self._running = True
        log.info("detection manager started")
        while self._running:
            suppressed = self._suppressed()
            if suppressed != self._was_suppressed:
                self._was_suppressed = suppressed
                log.info(
                    "fallback detection %s (realtime link %s)",
                    "paused" if suppressed else "resumed",
                    "active" if suppressed else "lost",
                )
            if suppressed:
                await asyncio.sleep(1.0)
                continue

            now = time.monotonic()
            track: TrackInfo | None = None

            if self._primary is not None and now >= self._next_primary_poll:
                self._next_primary_poll = now + self._config.rekordbox.poll_interval_seconds
                track = await self._primary.poll()
                await self._maybe_report_recent_tracks()

            if self._audio is not None and now >= self._next_audio_poll:
                if self._audio_only or track is None:
                    self._next_audio_poll = now + self._config.recognition.interval_seconds
                    audio_track = await self._audio.poll()
                    if audio_track is not None:
                        track = audio_track

            if track is not None:
                await self._observe(track)

            await asyncio.sleep(0.5)

    def stop(self) -> None:
        self._running = False

    @property
    def recent_tracks(self) -> list[TrackInfo]:
        return list(self._primary.recent_tracks) if self._primary is not None else []

    def force_confirm(self, track: TrackInfo) -> None:
        """Manual override (admin "crossfader" control): immediately treat `track` as Now
        Playing, bypassing the confirmation debounce, and pin it so the next automatic poll
        doesn't instantly flip back to whichever History row happens to be newest."""
        key = track_key(track.artist, track.title)
        self._confirmed_key = key
        self._candidate_key = key
        self._candidate_track = track
        self._candidate_since = time.monotonic()
        log.info("Track Confirmed (manual): %s - %s", track.artist, track.title)

    async def _maybe_report_recent_tracks(self) -> None:
        if self._on_recent_tracks_change is None or self._primary is None:
            return
        tracks = self._primary.recent_tracks
        keys = [track_key(t.artist, t.title) for t in tracks]
        if keys == self._last_recent_keys:
            return
        self._last_recent_keys = keys
        await self._on_recent_tracks_change(tracks)

    async def _observe(self, track: TrackInfo) -> None:
        key = track_key(track.artist, track.title)
        now = time.monotonic()

        if key != self._candidate_key:
            self._candidate_key = key
            self._candidate_track = track
            self._candidate_since = now
            if key != self._confirmed_key:
                log.info("Candidate Track: %s - %s", track.artist, track.title)
            return

        if key == self._confirmed_key:
            return

        elapsed = now - self._candidate_since
        if elapsed >= self._config.track_detection.confirmation_seconds:
            self._confirmed_key = key
            log.info("Track Confirmed: %s - %s", track.artist, track.title)
            await self._on_track_change(self._candidate_track)
