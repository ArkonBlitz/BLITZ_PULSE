"""The first load of a set has to end up with a name on it.

Reported 2026-09-02: "最初のロードの時が曲名取得不安定になる。Deckの認識は終わって
いるが曲名が取得できない." The log for that evening says the same thing four times
over — 51 loads across the day were seen, named, and attributed to no deck:

    20:05:53.048  BLITZ PULSE server ready
    20:06:32.550  deck numbering: deck 1 = 0x…EA20
    20:07:12.846  deck numbering: deck 1 = 0x…EA20, deck 2 = 0x…F380
    20:07:51.335  [LOAD] mizna - LAMU…
    20:07:51.335  [ATTRIBUTE] no deck moved for mizna - LAMU…
    20:07:58.696  [DECK1] playing a track BLITZ PULSE never saw loaded
    20:08:05.023  [LOAD] mizna - LAMU…            ← the DJ loading it a second time
    20:08:05.027  [ATTRIBUTE] load -> deck 2      ← which finally worked

Attribution pairs a load with the deck whose position moved at that instant. A
deck resting exactly where the incoming track cues does not move — the normal
state of both decks at the start of a set, and the reason this is a *first load*
problem rather than a general one.

Two things follow, and both are tested here. A name that could not be placed is
kept and shown instead of vanishing, so the DJ can say which deck it is on. And
the existing play-start recovery, which was capped at two seconds and so had
always expired by the time anyone pressed play, gets the full holding period
wherever only one visible deck is still nameless.
"""

from __future__ import annotations

import asyncio
import time
import unittest
from unittest import mock

from bridge.core import event_engine as module_engine
from bridge.core.event_bus import EventBus
from bridge.core.event_engine import EventEngine


class FirstLoadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bus = EventBus()
        self.engine = EventEngine(self.bus, decks=2, play_start_samples=2, settle_seconds=0.0)
        await self.engine.set_provider_connected("file_access", True, degraded=True)
        await self.engine.set_provider_connected("direct_memory", True, degraded=True)

    async def _name(self, title: str, source: str = module_engine.SOURCE_LOAD):
        await self.engine.observe_history_track("artist", title, source=source)
        await asyncio.sleep(0.02)

    async def _play(self, deck: int, *positions: float):
        for position in positions:
            await self.engine.observe_deck_position(deck, position)
        await asyncio.sleep(0.02)

    async def _visible(self):
        """Both decks discovered and sitting still at the start of a track."""
        await self._play(1, 0.0)
        await self._play(2, 0.0)

    # --- the name survives ------------------------------------------------

    async def test_an_unplaceable_load_is_shown_instead_of_disappearing(self):
        await self._visible()
        await self._name("nobody moved for me")
        waiting = self.engine._waiting_track_payload()
        self.assertIsNotNone(waiting, "the DJ has to be able to see it")
        self.assertEqual(waiting["title"], "nobody moved for me")
        self.assertFalse(waiting["claimable"], "and to be asked, not guessed at")

    async def test_master_still_refuses_to_place_it_by_itself(self):
        # The whole reason it is only offered: previewing a track in the browser
        # opens the file and moves no deck, exactly like this.
        await self._visible()
        await self._name("only previewed")
        await self.engine.observe_tempo_master(1)
        await asyncio.sleep(0.02)
        self.assertIsNone(self.engine.decks[1].track)

    async def test_placing_it_by_hand_names_the_deck(self):
        await self._visible()
        await self._name("mizna - LAMU")
        artist, title = await self.engine.place_waiting_track(2)
        await asyncio.sleep(0.02)
        self.assertEqual((artist, title), ("artist", "mizna - LAMU"))
        self.assertEqual(self.engine.decks[2].track.title, "mizna - LAMU")
        self.assertIsNone(self.engine.decks[1].track)
        self.assertIsNone(self.engine._waiting_track_payload(), "consumed on use")

    async def test_placing_it_by_hand_survives_the_history_row_that_follows(self):
        # History reports the same track about six seconds later. It must read
        # as confirmation of the placement, not as a second load to put
        # somewhere else — the ghost-deck failure this codebase already knows.
        await self._visible()
        await self._name("placed then confirmed")
        await self.engine.place_waiting_track(2)
        await asyncio.sleep(0.02)
        await self._name("placed then confirmed", source=module_engine.SOURCE_HISTORY)
        self.assertEqual(self.engine.decks[2].track.title, "placed then confirmed")
        self.assertIsNone(self.engine.decks[1].track)

    async def test_there_is_nothing_to_place_when_nothing_is_waiting(self):
        with self.assertRaises(ValueError):
            await self.engine.place_waiting_track(1)

    async def test_a_deck_that_does_not_exist_is_refused(self):
        await self._visible()
        await self._name("waiting")
        with self.assertRaises(ValueError):
            await self.engine.place_waiting_track(7)
        self.assertIsNotNone(self.engine._waiting_track_payload(), "still waiting")

    # --- pressing play recovers it ---------------------------------------

    async def test_pressing_play_minutes_later_still_claims_the_name(self):
        """The measured failure: load, beatmatch, then play.

        The recovery existed and was capped at two seconds, so in a real set it
        had always expired by the time the DJ brought the track in.
        """
        real_monotonic = time.monotonic
        await self._play(1, 30.0, 30.1, 30.2)  # deck 1 is on air
        await self._name("on air", source=module_engine.SOURCE_HISTORY)
        await self._play(2, 0.0)
        await self._name("cued for a while")
        self.assertIsNone(self.engine.decks[2].track)

        with mock.patch.object(
            module_engine.time, "monotonic", lambda: real_monotonic() + 90.0
        ):
            await self._play(2, 0.1, 0.2, 0.3)
        self.assertEqual(self.engine.decks[2].track.title, "cued for a while")

    async def test_two_nameless_decks_are_still_not_guessed_between(self):
        """The counter-example from the same log, at 20:07:58.

        The load was on deck 2, but deck 1 — holding a track from before BLITZ
        PULSE started, so equally nameless — was the one that started playing
        seven seconds later. With nothing to choose between them, a long window
        would have put LAMU on the wrong deck and the wrong video on air.
        """
        real_monotonic = time.monotonic
        await self._visible()
        await self._name("actually on deck two")
        with mock.patch.object(
            module_engine.time, "monotonic", lambda: real_monotonic() + 7.0
        ):
            await self._play(1, 0.1, 0.2, 0.3)  # the other deck starts
            await asyncio.sleep(0.02)
        self.assertIsNone(self.engine.decks[1].track, "not guessed onto deck 1")
        self.assertIsNotNone(self.engine._waiting_track_payload(), "still on offer")

    async def test_a_stale_name_does_not_wait_for_ever(self):
        real_monotonic = time.monotonic
        await self._play(1, 30.0, 30.1, 30.2)
        await self._name("on air", source=module_engine.SOURCE_HISTORY)
        await self._play(2, 0.0)
        await self._name("passed over")
        with mock.patch.object(
            module_engine.time,
            "monotonic",
            lambda: real_monotonic() + module_engine.PREPARED_TRACK_SECONDS + 1,
        ):
            await self._play(2, 0.1, 0.2, 0.3)
        self.assertIsNone(self.engine.decks[2].track)

    async def test_a_reset_keeps_its_short_window(self):
        # A position reset is the strong signal and pairs a name with *that*
        # load. An old name must not be picked up by an unrelated later one.
        real_monotonic = time.monotonic
        await self._play(1, 30.0, 30.1, 30.2)
        await self._name("on air", source=module_engine.SOURCE_HISTORY)
        await self._play(2, 0.0)
        await self._name("long ago")
        with mock.patch.object(
            module_engine.time, "monotonic", lambda: real_monotonic() + 30.0
        ):
            await self.engine.observe_deck_position(2, 41.0)  # some later load
            await asyncio.sleep(0.02)
        self.assertIsNone(self.engine.decks[2].track)

    # --- the diagnostic ---------------------------------------------------

    async def test_the_log_says_what_each_deck_looked_like(self):
        """Without this the log records only that nothing moved, which leaves
        "the deck was not being sampled" and "it was, and did not move"
        indistinguishable after the fact."""
        await self._visible()
        with self.assertLogs("blitzpulse.bridge.engine", level="INFO") as logs:
            await self._name("unplaceable")
        line = next(entry for entry in logs.output if "no deck moved" in entry)
        self.assertIn("deck1 pos=0.000", line)
        self.assertIn("deck2 pos=0.000", line)
        self.assertIn("unnamed", line)


if __name__ == "__main__":
    unittest.main()
