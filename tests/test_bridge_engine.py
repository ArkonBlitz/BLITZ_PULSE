from __future__ import annotations

import asyncio
import time
import unittest

from bridge.core.event_bus import EventBus
from bridge.core.event_engine import EventEngine


class EventEngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bus = EventBus()
        self.queue = self.bus.subscribe()
        self.engine = EventEngine(
            self.bus,
            decks=4,
            settle_seconds=0.005,
            play_start_samples=2,
            play_stop_seconds=0.025,
        )

    async def _load(self, deck: int, artist: str, title: str, album: str = ""):
        # Deliberately send fields in a possible asynchronous arrival order.
        await self.engine.observe_deck_metadata(deck, "title", title)
        await self.engine.observe_deck_metadata(deck, "artist", artist)
        await self.engine.observe_deck_metadata(deck, "album", album)
        await self.engine.flush_settles()

    def _events(self) -> list[dict]:
        events = []
        while not self.queue.empty():
            events.append(self.queue.get_nowait())
        return events

    async def _start_playing(self, deck: int, base: float = 0.0):
        await self.engine.observe_deck_position(deck, base)
        await self.engine.observe_deck_position(deck, base + 0.02)
        await self.engine.observe_deck_position(deck, base + 0.04)

    async def test_split_metadata_settles_to_one_load_event(self):
        await self._load(1, "ClariS", "コネクト", "BIRTHDAY")
        events = self._events()
        loads = [event for event in events if event["type"] == "deck_track_loaded"]
        self.assertEqual(len(loads), 1)
        self.assertEqual(loads[0]["deck"], 1)
        self.assertEqual(loads[0]["track"]["artist"], "ClariS")
        self.assertEqual(loads[0]["track"]["title"], "コネクト")
        self.assertIn("received_timestamp", loads[0])
        self.assertIn("emitted_timestamp", loads[0])

        await self._load(1, "ClariS", "コネクト", "BIRTHDAY")
        self.assertFalse(any(e["type"] == "deck_track_loaded" for e in self._events()))

    async def test_withdrawn_startup_identity_does_not_block_real_deck_load(self):
        await self.engine.set_provider_connected("file_access", True, degraded=True)
        await self.engine.set_provider_connected("direct_memory", True, degraded=True)
        await self._load(1, "Hana", "Sakura")
        await self._start_playing(1, 1173.0)
        await self.engine.observe_tempo_master(1)
        self._events()
        await self.engine.invalidate_deck(1)
        self.assertIsNone(self.engine.decks[1].track)
        self.assertIsNone(self.engine.decks[1].position)
        self.assertNotIn(1, self.engine._deck_link_seen)
        self.assertNotIn(1, self.engine._deck_reset_at)
        self.assertIsNone(self.engine.tempo_master_deck)
        self.assertTrue(any(e["type"] == "deck_track_cleared" for e in self._events()))
        # Now the confirmed transport starts. The old 1173-second counter
        # cannot steal or suppress the same song's fresh file-open evidence.
        await self._start_playing(1, 0.0)
        await self.engine.observe_history_track("Hana", "Sakura", source="load")
        await self.engine.flush_settles()
        await self._start_playing(1, 0.06)
        await self.engine.observe_tempo_master(1)
        self.assertEqual(self.engine.decks[1].track.title, "Sakura")
        self.assertTrue(any(e["type"] == "master_track_changed" for e in self._events()))

    async def test_withdrawal_cancels_pending_metadata_and_preserves_other_deck(self):
        await self._load(2, "Artist", "Outgoing")
        await self.engine.observe_tempo_master(2)
        await self.engine.observe_deck_metadata(1, "title", "Stale")
        await self.engine.invalidate_deck(1)
        await self.engine.flush_settles()
        self.assertIsNone(self.engine.decks[1].track)
        self.assertEqual(self.engine.decks[2].track.title, "Outgoing")
        self.assertEqual(self.engine.tempo_master_deck, 2)

    async def test_calibration_does_not_guess_between_two_track_identities(self):
        await self._load(1, "Hana", "Sakura")
        await self._load(2, "Ayana", "Last regrets")
        await self.engine.observe_tempo_master(3)
        self.assertFalse(await self.engine.reconcile_calibrated_master_identity(3))
        self.assertIsNone(self.engine.decks[3].track)
        self.assertEqual(self.engine.decks[1].track.title, "Sakura")
        self.assertEqual(self.engine.decks[2].track.title, "Last regrets")

    async def test_calibration_moves_misattributed_identity_without_moving_master(self):
        await self._load(2, "ryo", "Ex-Otogibanashi")
        await self.engine.observe_tempo_master(1)
        self._events()

        moved = await self.engine.reconcile_calibrated_master_identity(1)

        self.assertTrue(moved)
        self.assertEqual(self.engine.tempo_master_deck, 1)
        self.assertEqual(self.engine.decks[1].track.title, "Ex-Otogibanashi")
        self.assertIsNone(self.engine.decks[2].track)
        events = self._events()
        self.assertEqual(
            [event["type"] for event in events],
            ["deck_track_cleared", "deck_track_loaded", "master_track_changed"],
        )

    async def test_manual_clear_removes_only_an_inactive_non_master_identity(self):
        await self._load(2, "fripSide", "Hesitation Snow")
        self._events()

        cleared = await self.engine.clear_inactive_deck_identity(2)

        self.assertTrue(cleared)
        self.assertIsNone(self.engine.decks[2].track)
        self.assertEqual(self.engine.decks[2].play_state.value, "STOPPED")
        self.assertEqual([event["type"] for event in self._events()], ["deck_track_cleared"])

    async def test_manual_clear_refuses_master_or_playing_decks(self):
        await self._load(1, "fripSide", "fortissimo")
        await self.engine.observe_tempo_master(1)
        self._events()
        with self.assertRaises(ValueError):
            await self.engine.clear_inactive_deck_identity(1)

        await self._load(2, "fripSide", "Hesitation Snow")
        await self._start_playing(2)
        self._events()
        with self.assertRaises(ValueError):
            await self.engine.clear_inactive_deck_identity(2)

    async def test_master_before_play_can_be_made_to_wait_for_the_deck_to_start(self):
        """The conservative option: switch_on_master_before_play = false.

        The product default is to switch on the MASTER press, because the way
        this gets used is load, MASTER, play. Turned off, the video never runs
        ahead of the audio while the outgoing track is still on air.
        """
        await self._load(2, "LiSA", "crossing field")
        self._events()
        await self.engine.observe_tempo_master(2)
        types = [event["type"] for event in self._events()]
        self.assertEqual(types, ["tempo_master_changed"])

        await self._start_playing(2)
        events = self._events()
        self.assertEqual(
            [event["type"] for event in events],
            ["deck_play_started", "master_track_changed"],
        )
        self.assertEqual(events[-1]["deck"], 2)
        self.assertTrue(events[-1]["playing"])

    async def test_pressing_master_switches_before_the_deck_is_started(self):
        # The default. Waiting for playback put the switch on the play that
        # followed the MASTER press rather than on the press itself.
        engine = EventEngine(
            self.bus, decks=2, settle_seconds=0.0, switch_on_master_before_play=True
        )
        await engine.set_provider_connected("mock", True)
        for field, value in (("artist", "LiSA"), ("title", "crossing field")):
            await engine.observe_deck_metadata(2, field, value)
        await engine.flush_settles()
        self._events()

        await engine.observe_tempo_master(2)
        events = self._events()
        self.assertEqual(
            [event["type"] for event in events],
            ["tempo_master_changed", "master_track_changed"],
        )
        self.assertEqual(events[-1]["deck"], 2)
        self.assertFalse(events[-1]["playing"])

    async def test_a_track_named_after_master_already_exists_reaches_now_playing(self):
        engine = EventEngine(
            self.bus, decks=2, settle_seconds=0.0, switch_on_master_before_play=True
        )
        await engine.set_provider_connected("direct_memory", True, degraded=True)
        await engine.observe_tempo_master(1)
        self._events()

        for field, value in (("artist", "fripSide"), ("title", "Hesitation Snow")):
            await engine.observe_deck_metadata(1, field, value)
        await engine.flush_settles()

        events = self._events()
        self.assertEqual(
            [event["type"] for event in events],
            ["deck_track_loaded", "master_track_changed"],
        )
        self.assertEqual(events[-1]["track"]["title"], "Hesitation Snow")

    async def test_direct_memory_disconnect_clears_master_and_allows_same_track_to_republish(self):
        engine = EventEngine(
            self.bus, decks=2, settle_seconds=0.0, switch_on_master_before_play=True
        )
        await engine.set_provider_connected("history", True, degraded=True)
        await engine.set_provider_connected("direct_memory", True, degraded=True)
        for field, value in (("artist", "fripSide"), ("title", "Hesitation Snow")):
            await engine.observe_deck_metadata(1, field, value)
        await engine.flush_settles()
        await engine.observe_tempo_master(1)
        self._events()

        await engine.set_provider_connected("direct_memory", False, degraded=True)
        self.assertIsNone(engine.tempo_master_deck)
        await engine.set_provider_connected("direct_memory", True, degraded=True)
        await engine.observe_tempo_master(1)

        events = self._events()
        masters = [event for event in events if event["type"] == "master_track_changed"]
        self.assertEqual(len(masters), 1)
        self.assertEqual(masters[0]["track"]["title"], "Hesitation Snow")

    async def test_remapped_same_master_label_waits_for_deck_motion_before_claiming_identity(self):
        engine = EventEngine(
            self.bus, decks=2, settle_seconds=0.0, switch_on_master_before_play=True
        )
        await engine.set_provider_connected("file_access", True, degraded=True)
        await engine.set_provider_connected("direct_memory", True, degraded=True)
        for field, value in (("artist", "Old Artist"), ("title", "Old Song")):
            await engine.observe_deck_metadata(1, field, value)
        await engine.flush_settles()
        await engine.observe_tempo_master(1)
        self._events()

        # The new deck was not visible when its file-open identity arrived.
        engine._pending_identity = (
            "New Artist", "New Song", None, 1000.0, time.monotonic()
        )
        await engine.observe_tempo_master(1, force=True, reset_identity=True)
        await engine.flush_settles()

        self.assertIsNone(engine.decks[1].track)
        await engine.observe_deck_position(1, 0.0)
        await engine.observe_deck_position(1, 0.1)
        await engine.observe_deck_position(1, 0.2)
        await engine.flush_settles()

        self.assertEqual(engine.decks[1].track.title, "New Song")
        events = self._events()
        masters = [event for event in events if event["type"] == "master_track_changed"]
        self.assertEqual(masters[-1]["track"]["title"], "New Song")

    async def test_hotcue_beatjump_loop_do_not_repeat_master_track(self):
        await self._load(1, "A", "Song")
        await self.engine.observe_tempo_master(1)
        await self._start_playing(1)
        self._events()

        # Forward jump, backward hot cue, and loop wrap. None changes track metadata.
        await self.engine.observe_deck_position(1, 64.0)
        await self.engine.observe_deck_position(1, 64.02)
        await self.engine.observe_deck_position(1, 12.0)
        await self.engine.observe_deck_position(1, 12.02)
        await self.engine.observe_deck_position(1, 11.5)
        await self.engine.observe_deck_position(1, 11.52)
        self.assertFalse(any(e["type"] == "master_track_changed" for e in self._events()))

    async def test_same_track_can_load_again_after_eject(self):
        await self._load(1, "A", "Song")
        self._events()
        await self._load(1, "", "")
        self._events()
        await self._load(1, "A", "Song")
        loads = [e for e in self._events() if e["type"] == "deck_track_loaded"]
        self.assertEqual(len(loads), 1)

    async def test_long_utf8_metadata_is_not_truncated(self):
        artist = "アーティスト🎧" * 40
        title = "非常に長い日本語の曲名・特殊記号☆" * 40
        await self._load(4, artist, title)
        event = next(e for e in self._events() if e["type"] == "deck_track_loaded")
        self.assertEqual(event["track"]["artist"], artist)
        self.assertEqual(event["track"]["title"], title)

    async def test_master_metadata_infers_deck_number(self):
        await self._load(3, "ClariS", "コネクト")
        self._events()
        await self.engine.observe_master_metadata("title", "コネクト")
        await self.engine.observe_master_metadata("artist", "ClariS")
        await self.engine.flush_settles()
        self.assertEqual(self.engine.tempo_master_deck, 3)
        self.assertTrue(any(e["type"] == "tempo_master_changed" for e in self._events()))

    async def test_connection_states_prioritize_primary_provider(self):
        await self.engine.set_provider_connected("history", True, degraded=True)
        self.assertEqual(self.engine.connection_state.value, "DEGRADED")
        await self.engine.set_provider_connected("direct_memory", True)
        self.assertEqual(self.engine.connection_state.value, "CONNECTED")
        self.assertEqual(self.engine.provider, "direct_memory")
        await self.engine.set_provider_connected("direct_memory", False)
        self.assertEqual(self.engine.connection_state.value, "DEGRADED")
        self.assertEqual(self.engine.provider, "history")


if __name__ == "__main__":
    unittest.main()
