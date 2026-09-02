from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import datetime, timezone

from bridge.normalize import track_key
from bridge.providers.base import ProviderSink
from server.config import AppConfig
from server.detection.rekordbox_history import RekordboxHistoryDetector
from server.logging_setup import get_logger

log = get_logger("bridge.provider.history")

# A row this fresh at startup is the track on the decks, not history. Measured:
# about six seconds from pressing play to the row appearing, so this is far
# wider than the write delay and far narrower than "an earlier session".
STARTUP_FRESH_SECONDS = 600.0


def _row_age_seconds(created_at) -> float | None:
    """Seconds since the DB wrote a row, or None if the stamp is unusable.

    Two shapes occur. Read over raw SQL the column is text carrying an explicit
    ``+00:00``; read through the ORM it arrives as a *naive* datetime already
    converted to local time. Treating the naive form as UTC put the row nine
    hours in the future here, and a negative age passed the freshness test — so
    the stale track it was meant to suppress got published anyway.

    An unparsable value returns None rather than a guess: guessing young
    republishes an old track, which is the failure being prevented.
    """
    if created_at is None:
        return None
    if isinstance(created_at, datetime):
        stamp = created_at
    else:
        text = str(created_at).strip().replace(" +", "+").replace(" -", "-", 1)
        try:
            stamp = datetime.fromisoformat(text)
        except ValueError:
            try:
                stamp = datetime.fromisoformat(str(created_at).strip()[:26])
            except ValueError:
                return None
    if stamp.tzinfo is None:
        return (datetime.now() - stamp).total_seconds()
    return (datetime.now(timezone.utc) - stamp).total_seconds()


class HistoryProvider:
    """Metadata-only last fallback; it never fabricates Deck, PLAY, or MASTER state.

    The History database records tracks that were *played*, so its newest row at
    startup is whatever was last played — possibly hours ago. Publishing that as
    now-playing made BLITZ PULSE open the wrong video the moment it launched.

    The row's age settles it. A row written minutes ago is the track on the
    decks right now and is published, so starting BLITZ PULSE mid-set works. A row
    written hours ago is history in the ordinary sense and is adopted silently
    as the baseline. Only its age separates the two cases; the rows look alike.
    """

    name = "history"

    def __init__(
        self,
        sink: ProviderSink,
        config: AppConfig,
        should_poll: Callable[[], bool] | None = None,
    ):
        self._sink = sink
        self._detector = RekordboxHistoryDetector(config)
        self._interval = max(0.5, config.rekordbox.poll_interval_seconds)
        self._should_poll = should_poll or (lambda: True)
        self._task: asyncio.Task | None = None
        self._connected = False
        self._last_key: str | None = None
        self._primed = False

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
        if self._connected:
            self._connected = False
            await self._sink.set_provider_connected(self.name, False)

    async def _run(self) -> None:
        try:
            while True:
                if not self._should_poll():
                    if self._connected:
                        self._connected = False
                        await self._sink.set_provider_connected(self.name, False)
                    await asyncio.sleep(self._interval)
                    continue
                track = await self._detector.poll()
                if track is not None:
                    now = time.time()
                    if not self._connected:
                        self._connected = True
                        await self._sink.set_provider_connected(
                            self.name, True, degraded=True, received_timestamp=now
                        )
                    key = track_key(track.artist, track.title)
                    if not self._primed:
                        self._primed = True
                        age = _row_age_seconds(self._detector.last_song_created_at)
                        # A negative age means the stamp was misread, not that
                        # the row is fresh; falling that way publishes exactly
                        # the stale track this check exists to suppress.
                        if age is not None and 0 <= age <= STARTUP_FRESH_SECONDS:
                            log.info(
                                "history row is %.0fs old; treating it as the current track",
                                age,
                            )
                        else:
                            self._last_key = key
                            log.info(
                                "history baseline adopted without publishing "
                                "(newest row is %s old, a past play)",
                                f"{age:.0f}s" if age is not None else "of unknown age",
                            )
                            await asyncio.sleep(self._interval)
                            continue
                    if key != self._last_key:
                        self._last_key = key
                        await self._sink.observe_history_track(
                            track.artist,
                            track.title,
                            received_timestamp=now,
                        )
                await asyncio.sleep(self._interval)
        except asyncio.CancelledError:
            return
