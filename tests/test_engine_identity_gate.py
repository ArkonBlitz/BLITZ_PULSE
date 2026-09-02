from __future__ import annotations

import asyncio
import time
import unittest

from bridge.core.event_bus import EventBus
from bridge.core.event_engine import EventEngine


class RecordingBus(EventBus):
    def __init__(self):
        super().__init__()
        self.events: list[dict] = []

    async def publish(self, event: dict) -> None:  # type: ignore[override]
        self.events.append(event)
        await super().publish(event)


class HistoryIdentityGateTests(unittest.IsolatedAsyncioTestCase):
    """Direct memory outranks History for state but supplies no identity."""

    async def asyncSetUp(self):
        self.bus = RecordingBus()
        self.engine = EventEngine(self.bus, decks=2)

    def _titles(self) -> list[str]:
        return [
            event["track"]["title"]
            for event in self.bus.events
            if event.get("type") == "history_track_detected"
        ]

    async def test_history_identity_survives_direct_memory_connecting(self):
        await self.engine.set_provider_connected("history", True, degraded=True)
        await self.engine.set_provider_connected("direct_memory", True, degraded=True)
        # direct_memory now wins the ranking; identity must still get through.
        self.assertEqual(self.engine.provider, "direct_memory")
        await self.engine.observe_history_track("artist", "song")
        self.assertEqual(self._titles(), ["song"])

    async def test_nothing_is_published_when_history_is_not_connected(self):
        await self.engine.set_provider_connected("direct_memory", True, degraded=True)
        await self.engine.observe_history_track("artist", "song")
        self.assertEqual(self._titles(), [])

    async def test_history_alone_still_publishes(self):
        await self.engine.set_provider_connected("history", True, degraded=True)
        await self.engine.observe_history_track("artist", "song")
        self.assertEqual(self._titles(), ["song"])

    async def test_a_disconnected_history_stops_publishing(self):
        await self.engine.set_provider_connected("history", True, degraded=True)
        await self.engine.observe_history_track("artist", "first")
        await self.engine.set_provider_connected("history", False)
        await self.engine.observe_history_track("artist", "second")
        self.assertEqual(self._titles(), ["first"])

    async def test_an_empty_title_is_ignored(self):
        await self.engine.set_provider_connected("history", True, degraded=True)
        await self.engine.observe_history_track("artist", "   ")
        self.assertEqual(self._titles(), [])


class MasterSwitchTests(unittest.IsolatedAsyncioTestCase):
    """The whole point: video switches the instant a deck becomes MASTER."""

    async def asyncSetUp(self):
        self.bus = RecordingBus()
        self.engine = EventEngine(self.bus, decks=2, play_start_samples=2, settle_seconds=0.0)
        await self.engine.set_provider_connected("history", True, degraded=True)
        await self.engine.set_provider_connected("direct_memory", True, degraded=True)

    async def _start_deck(self, deck: int, base: float = 10.0):
        for step in range(4):
            await self.engine.observe_deck_position(deck, base + step * 0.1)

    async def _name(self, title: str):
        """Deck metadata is built by a settle task, so let it run."""
        await self.engine.observe_history_track("artist", title)
        await asyncio.sleep(0.02)

    def _started_ago(self, deck: int, seconds: float):
        """Backdate a deck's start.

        Attribution matches the History write delay, so a test where every deck
        started in the same millisecond is not testing the rule — real starts are
        seconds apart and that is what decides.
        """
        self.engine._deck_started_at[deck] = time.monotonic() - seconds

    def _master_events(self) -> list[tuple[int, str]]:
        return [
            (event["deck"], event["track"]["title"])
            for event in self.bus.events
            if event.get("type") == "master_track_changed"
        ]

    async def test_a_track_is_attributed_to_the_deck_that_started_it(self):
        await self._start_deck(1)
        self._started_ago(1, 6.0)
        await self._name("song A")
        self.assertEqual(self.engine.decks[1].track.title, "song A")
        self.assertIsNone(self.engine.decks[2].track)

    async def test_the_switch_emits_the_incoming_deck_track(self):
        # Deck 1 plays and is named, then becomes master.
        await self._start_deck(1)
        self._started_ago(1, 6.0)
        await self._name("song A")
        await self._start_deck(1, base=11.0)
        await self.engine.observe_tempo_master(1)

        # Deck 2 is cued up and named while deck 1 is still master and long past
        # its own start.
        await self._start_deck(2, base=3.0)
        self._started_ago(1, 90.0)
        self._started_ago(2, 6.0)
        await self._name("song B")
        await self._start_deck(2, base=4.0)
        self.assertEqual(self.engine.decks[2].track.title, "song B")

        # Becoming master switches immediately: no lookup, no waiting.
        await self.engine.observe_tempo_master(2)
        self.assertEqual(self._master_events()[-1], (2, "song B"))

    async def test_the_deck_that_started_a_write_delay_ago_wins(self):
        await self._start_deck(1)
        await self._start_deck(2)
        self._started_ago(1, 40.0)
        self._started_ago(2, 6.0)
        await self._name("song")
        self.assertIsNone(self.engine.decks[1].track)
        self.assertEqual(self.engine.decks[2].track.title, "song")

    async def test_a_second_track_on_the_same_deck_is_still_attributed(self):
        # The bug this covers: the movement streak survives a stop, so keying
        # attribution on it reaching the threshold fired only once per session
        # and every later track went unnamed.
        await self._start_deck(1, base=10.0)
        self._started_ago(1, 6.0)
        await self._name("song A")
        self.assertEqual(self.engine.decks[1].track.title, "song A")
        first_start = self.engine._deck_started_at[1]

        # Deck stops, a new track is loaded (position jumps back), and plays.
        for _ in range(4):
            await self.engine.observe_deck_position(1, 10.4)
        await self.engine.observe_deck_position(1, 0.0)
        await self._start_deck(1, base=0.1)
        self.assertGreater(self.engine._deck_started_at[1], first_start)

        self._started_ago(1, 6.0)
        await self._name("song B")
        self.assertEqual(self.engine.decks[1].track.title, "song B")

    async def test_a_cue_jump_does_not_steal_the_incoming_deck_name(self):
        # Deck 2 started around when History would have been written; deck 1 was
        # cued a moment ago. The name belongs to deck 2.
        await self._start_deck(2, base=1.0)
        self.engine._deck_started_at[2] = time.monotonic() - 6.0
        await self._start_deck(1, base=30.0)
        self.engine._deck_started_at[1] = time.monotonic() - 0.2
        await self._name("song")
        self.assertEqual(self.engine.decks[2].track.title, "song")
        self.assertIsNone(self.engine.decks[1].track)

    async def test_a_track_with_no_deck_moving_is_still_published(self):
        await self._name("song")
        titles = [
            event["track"]["title"]
            for event in self.bus.events
            if event.get("type") == "history_track_detected"
        ]
        self.assertEqual(titles, ["song"])
        self.assertIsNone(self.engine.decks[1].track)


if __name__ == "__main__":
    unittest.main()
