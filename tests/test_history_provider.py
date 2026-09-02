from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from datetime import datetime, timedelta, timezone

from bridge.providers import history as history_module
from bridge.core.event_bus import EventBus
from bridge.core.event_engine import EventEngine
from bridge.providers.history import HistoryProvider
from server.detection.base import TrackInfo


class RecordingSink:
    def __init__(self):
        self.tracks: list[tuple[str, str]] = []
        self.connected: list[tuple[str, bool]] = []

    async def observe_history_track(self, artist, title, *, source_timestamp=None, received_timestamp=None):
        self.tracks.append((artist, title))

    async def set_provider_connected(self, provider, connected, *, degraded=False, received_timestamp=None, version=None):
        self.connected.append((provider, connected))


class ScriptedDetector:
    def __init__(self, sequence: list[TrackInfo | None], age_seconds: float = 3600.0):
        self._sequence = list(sequence)
        self.polls = 0
        self.last_song_created_at = (
            datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
        ).strftime("%Y-%m-%d %H:%M:%S.%f +00:00")

    async def poll(self):
        self.polls += 1
        if self._sequence:
            return self._sequence.pop(0)
        return None


def _config():
    return SimpleNamespace(rekordbox=SimpleNamespace(poll_interval_seconds=0.01))


def _track(title: str) -> TrackInfo:
    return TrackInfo(artist="artist", title=title, source="rekordbox")


class HistoryIsOnlyAFallbackTests(unittest.IsolatedAsyncioTestCase):
    """Load detection knows the track *and* the deck; History guesses the deck.

    While the better witness is available the weaker one stays quiet. Left
    polling, it put tracks on the wrong deck, displaced ones a load had already
    placed, and pushed an eight-minute-old track on screen at startup.
    """

    def _engine(self):
        return EventEngine(EventBus(), decks=2, settle_seconds=0.0)

    async def test_it_stays_quiet_while_load_detection_is_connected(self):
        engine = self._engine()
        await engine.set_provider_connected("file_access", True, degraded=True)
        should_poll = lambda: not engine.is_provider_connected("file_access")  # noqa: E731
        self.assertFalse(should_poll())

    async def test_it_takes_over_when_load_detection_is_not_there(self):
        engine = self._engine()
        should_poll = lambda: not engine.is_provider_connected("file_access")  # noqa: E731
        self.assertTrue(should_poll())
        await engine.set_provider_connected("file_access", True, degraded=True)
        self.assertFalse(should_poll())
        await engine.set_provider_connected("file_access", False)
        self.assertTrue(should_poll())


class HistoryBaselineTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, sequence, cycles: int = 6, age_seconds: float = 3600.0):
        detector = ScriptedDetector(sequence, age_seconds=age_seconds)
        sink = RecordingSink()
        with mock.patch.object(
            history_module, "RekordboxHistoryDetector", lambda config: detector
        ):
            provider = HistoryProvider(sink, _config())
            # The provider floors its interval at 0.5s; drop it so the test does
            # not have to wait seconds for a handful of polls.
            provider._interval = 0.005
            await provider.start()
            while detector.polls < cycles:
                await asyncio.sleep(0.005)
            await provider.stop()
        return sink, detector

    async def test_the_row_present_at_startup_is_never_published(self):
        # This is the reported bug: a track played hours ago opened its video
        # the moment BLITZ PULSE launched.
        sink, _ = await self._run(
            [_track("stale"), _track("stale"), _track("stale")], cycles=3
        )
        self.assertEqual(sink.tracks, [])
        self.assertIn(("history", True), sink.connected)

    async def test_a_track_played_after_startup_is_published(self):
        sink, _ = await self._run(
            [_track("stale"), _track("stale"), _track("fresh"), _track("fresh")], cycles=4
        )
        self.assertEqual(sink.tracks, [("artist", "fresh")])

    async def test_returning_to_the_baseline_track_publishes_it(self):
        # Playing the startup track again is a real play and must be announced.
        sink, _ = await self._run(
            [_track("stale"), _track("fresh"), _track("stale")], cycles=3
        )
        self.assertEqual(sink.tracks, [("artist", "fresh"), ("artist", "stale")])

    async def test_an_empty_history_does_not_prime_or_connect(self):
        sink, _ = await self._run([None, None], cycles=2)
        self.assertEqual(sink.tracks, [])
        self.assertEqual(sink.connected, [])

    async def test_a_fresh_row_at_startup_is_the_current_track_and_is_published(self):
        # Starting BLITZ PULSE mid-set: the newest row was written seconds ago, so it
        # names what is on the decks right now.
        sink, _ = await self._run(
            [_track("now playing"), _track("now playing")], cycles=2, age_seconds=20.0
        )
        self.assertEqual(sink.tracks, [("artist", "now playing")])

    async def test_a_naive_orm_timestamp_is_local_time_not_utc(self):
        # pyrekordbox hands back a naive datetime already in local time. Reading
        # it as UTC put the row hours in the future, and the negative age passed
        # the freshness test, republishing the stale track.
        from bridge.providers.history import _row_age_seconds

        recent = datetime.now().replace(tzinfo=None) - timedelta(seconds=45)
        age = _row_age_seconds(recent)
        self.assertIsNotNone(age)
        self.assertAlmostEqual(age, 45, delta=2)

        old = datetime.now().replace(tzinfo=None) - timedelta(hours=5)
        self.assertAlmostEqual(_row_age_seconds(old), 5 * 3600, delta=2)

    async def test_a_future_timestamp_is_not_treated_as_fresh(self):
        detector = ScriptedDetector([_track("stale"), _track("stale")])
        detector.last_song_created_at = datetime.now() + timedelta(hours=8)
        sink = RecordingSink()
        with mock.patch.object(
            history_module, "RekordboxHistoryDetector", lambda config: detector
        ):
            provider = HistoryProvider(sink, _config())
            provider._interval = 0.005
            await provider.start()
            while detector.polls < 2:
                await asyncio.sleep(0.005)
            await provider.stop()
        self.assertEqual(sink.tracks, [])

    async def test_an_unparsable_timestamp_falls_back_to_staying_quiet(self):
        detector = ScriptedDetector([_track("stale"), _track("stale")])
        detector.last_song_created_at = "not a timestamp"
        sink = RecordingSink()
        with mock.patch.object(
            history_module, "RekordboxHistoryDetector", lambda config: detector
        ):
            provider = HistoryProvider(sink, _config())
            provider._interval = 0.005
            await provider.start()
            while detector.polls < 2:
                await asyncio.sleep(0.005)
            await provider.stop()
        self.assertEqual(sink.tracks, [])

    async def test_should_poll_false_keeps_the_provider_quiet(self):
        detector = ScriptedDetector([_track("stale"), _track("fresh")])
        sink = RecordingSink()
        with mock.patch.object(
            history_module, "RekordboxHistoryDetector", lambda config: detector
        ):
            provider = HistoryProvider(sink, _config(), should_poll=lambda: False)
            await provider.start()
            await asyncio.sleep(0.05)
            await provider.stop()
        self.assertEqual(detector.polls, 0)
        self.assertEqual(sink.tracks, [])


if __name__ == "__main__":
    unittest.main()
