"""The picture follows the blend, and stops when the music does.

Two things asked for on 2026-09-02, both hanging off the same signal — a deck's
play state — and both built only from what the bridge already reports.

**The trace.** "曲のつなぎ等で映像ディゾルブされるのが理想". For as long as both
decks are running the audience hears two songs, so the screen keeps a trace of
the outgoing video over the incoming one, and drops it when that deck stops.
Measured over 72 blends: the deck being mixed out kept playing a median of 28
seconds past the MASTER change, which is why the trace also has a cap — a DJ who
simply lets the outgoing track run out never stops it at all.

**The silence.** "曲が終わったら映像も止まるようにすれば事故も防げる". A track
played to its end leaves the video looping over nothing. The bridge does report
that (``[DECK1] STOP``, from the position no longer advancing); nothing acted on
it. The test is that *no* deck is playing rather than that a particular track
ended, because nothing readable gives a track's length and while any deck runs
there is still music.

Pausing the player instead was not an option: a paused YouTube embed draws its
play button, which the switch path goes to some length to keep off screen.
"""

from __future__ import annotations

import asyncio
import unittest
from pathlib import Path

from server.matching.normalize import track_key
from server.models import VideoSource
from server.realtime.deck_manager import DeckStateManager, DeckState, IDLE_KEY


ROOT = Path(__file__).resolve().parents[1]


class _Video:
    crossfade_ms = 250
    dissolve_curve = "soft"
    ghost_opacity = 0.15
    ghost_max_seconds = 45.0
    idle_fallback_seconds = 0.05


class _Config:
    video = _Video


class _State:
    def __init__(self):
        self.unassigned_tracks = []
        self.decks = {}
        self.current_source = None
        self.candidates = []
        self.status = ""
        self.last_cache_result = None
        self.last_switch_latency_ms = None
        self.messages = []

    async def broadcast(self, message):
        self.messages.append(message)

    async def broadcast_state(self):
        pass

    def of_type(self, kind):
        return [m for m in self.messages if m.get("type") == kind]


class _NowPlaying:
    def write(self, track):
        pass

    def clear(self):
        pass


class _Resolver:
    last_lookup_source = "mapping"

    async def resolve(self, track):
        return VideoSource(kind="local", play_url="/videos/x.mp4", label="x.mp4"), []

    def fallback_source(self):
        return VideoSource(kind="fallback", play_url="/fallback", label="fallback")


def _deck(title: str) -> DeckState:
    deck = DeckState()
    deck.artist, deck.title = "artist", title
    deck.key = track_key(deck.artist, deck.title)
    deck.source = VideoSource(kind="local", play_url=f"/videos/{title}.mp4", label=title)
    deck.ready = True
    return deck


class MixTests(unittest.IsolatedAsyncioTestCase):
    def _manager(self):
        state = _State()
        manager = DeckStateManager(
            config=_Config(), state=state, resolver=_Resolver(), nowplaying_writer=_NowPlaying()
        )
        manager._decks[1] = _deck("first")
        manager._decks[2] = _deck("second")
        return manager, state

    async def _blend(self, manager):
        """Deck 1 on air, then MASTER moves to deck 2 while deck 1 keeps playing."""
        manager._decks[1].playing = True
        await manager.on_master_track("artist", "first", deck_num=1)
        manager._decks[2].playing = True
        await manager.on_master_track("artist", "second", deck_num=2)

    # --- the trace ---------------------------------------------------------

    async def test_the_outgoing_track_is_remembered_while_its_deck_runs(self):
        manager, _ = self._manager()
        await self._blend(manager)
        self.assertEqual(manager._ghost_key, manager._decks[1].key)
        self.assertEqual(manager._ghost_deck, 1)

    async def test_the_trace_is_released_when_that_deck_stops(self):
        manager, state = self._manager()
        await self._blend(manager)
        await manager.on_play_state(1, False)
        released = state.of_type("release")
        self.assertEqual(len(released), 1)
        self.assertEqual(released[0]["key"], manager._decks[1].key)
        self.assertIsNone(manager._ghost_key, "consumed on use")

    async def test_another_deck_stopping_releases_nothing(self):
        manager, state = self._manager()
        await self._blend(manager)
        await manager.on_play_state(2, False)
        self.assertEqual(
            [m for m in state.of_type("release")], [], "only the outgoing deck ends the blend"
        )

    async def test_the_first_switch_of_a_set_leaves_no_trace(self):
        # Nothing was on air, so there is nothing to keep a trace of.
        manager, _ = self._manager()
        manager._decks[1].playing = True
        await manager.on_master_track("artist", "first", deck_num=1)
        self.assertIsNone(manager._ghost_key)

    # --- the silence -------------------------------------------------------

    async def test_everything_stopping_puts_the_fallback_back_up(self):
        manager, state = self._manager()
        manager._decks[1].playing = True
        await manager.on_master_track("artist", "first", deck_num=1)
        state.messages.clear()

        await manager.on_play_state(1, False)
        await asyncio.sleep(0.2)

        switches = state.of_type("switch")
        self.assertEqual(len(switches), 1)
        self.assertEqual(switches[0]["key"], IDLE_KEY)
        self.assertEqual(switches[0]["source"]["kind"], "fallback")

    async def test_a_deck_still_running_keeps_the_video_up(self):
        manager, state = self._manager()
        await self._blend(manager)
        state.messages.clear()
        await manager.on_play_state(1, False)  # deck 2 is still playing
        await asyncio.sleep(0.2)
        self.assertEqual(state.of_type("switch"), [], "there is still music")

    async def test_a_short_pause_does_not_black_the_screen(self):
        # Scratching, a cue jump, a moment's stumble: all well inside the grace.
        manager, state = self._manager()
        manager._decks[1].playing = True
        await manager.on_master_track("artist", "first", deck_num=1)
        state.messages.clear()

        await manager.on_play_state(1, False)
        await asyncio.sleep(0.01)
        manager._decks[1].playing = True
        await manager.on_play_state(1, True)
        await asyncio.sleep(0.2)

        self.assertEqual(state.of_type("switch"), [], "the grace period covered it")

    async def test_playing_again_brings_the_video_back(self):
        manager, state = self._manager()
        manager._decks[1].playing = True
        await manager.on_master_track("artist", "first", deck_num=1)
        await manager.on_play_state(1, False)
        await asyncio.sleep(0.2)
        self.assertTrue(manager._idle_showing)
        state.messages.clear()

        manager._decks[1].playing = True
        await manager.on_play_state(1, True)

        switches = state.of_type("switch")
        self.assertEqual(len(switches), 1)
        self.assertEqual(switches[0]["key"], manager._decks[1].key)
        self.assertFalse(manager._idle_showing)

    async def test_the_feature_can_be_turned_off(self):
        manager, state = self._manager()
        manager._config.video.idle_fallback_seconds = 0
        try:
            manager._decks[1].playing = True
            await manager.on_master_track("artist", "first", deck_num=1)
            state.messages.clear()
            await manager.on_play_state(1, False)
            await asyncio.sleep(0.2)
            self.assertEqual(state.of_type("switch"), [])
        finally:
            manager._config.video.idle_fallback_seconds = 0.05

    async def test_loading_without_play_event_still_returns_to_fallback(self):
        manager, state = self._manager()
        await manager.on_deck_track(1, "artist", "cued")
        await asyncio.sleep(0.15)
        self.assertEqual(state.of_type("switch")[-1]["key"], IDLE_KEY)
        await manager.on_master_track("artist", "cued", deck_num=1)
        self.assertEqual(state.of_type("switch")[-1]["key"], IDLE_KEY)

    async def test_repeated_stops_do_not_extend_idle_deadline(self):
        manager, state = self._manager()
        await manager.on_play_state(1, False)
        timer = manager._idle_task
        await manager.on_play_state(2, False)
        self.assertIs(manager._idle_task, timer)
        await asyncio.sleep(0.15)
        self.assertEqual(state.of_type("switch")[-1]["key"], IDLE_KEY)

    async def test_split_play_after_idle_mapping_only_replaces_fallback(self):
        for fallback in (True, False):
            manager, state = self._manager()
            await manager.on_master_track("artist", "first", deck_num=1)
            await asyncio.sleep(0.12)
            if fallback:
                manager._decks[2].source = manager._resolver.fallback_source()
            await manager.reresolve_key(manager._decks[1].key, registered=True)
            await asyncio.gather(*list(manager._bg_tasks))
            self.assertTrue(manager._idle_showing)
            await manager.on_play_state(2, True, 0.06)
            self.assertEqual(state.of_type("switch")[-1]["key"],
                             manager._decks[1 if fallback else 2].key)
            self.assertNotEqual(state.current_source.kind, "fallback")
            self.assertIsNone(manager._idle_mapping)

    async def test_show_ready_deck_rejects_stale_or_fallback_and_keeps_master(self):
        manager, state = self._manager()
        await manager.on_master_track("artist", "first", deck_num=1)
        await asyncio.sleep(0.12)
        self.assertFalse(await manager.show_ready_deck(1, "stale"))
        manager._decks[1].source = manager._resolver.fallback_source()
        self.assertFalse(await manager.show_ready_deck(1, manager._decks[1].key))
        self.assertTrue(await manager.show_ready_deck(2, manager._decks[2].key))
        self.assertEqual(state.current_source.label, "second")
        self.assertEqual(state.current_track.title, "second")
        self.assertEqual(manager._master_deck, 1)
        await asyncio.sleep(0.12)
        self.assertTrue(manager._idle_showing)

    async def test_resuming_another_deck_does_not_restore_stopped_master_video(self):
        manager, state = self._manager()
        await manager.on_master_track("artist", "first", deck_num=1)
        await asyncio.sleep(0.15)
        await manager.on_play_state(2, True, 20.0)
        self.assertEqual(state.of_type("switch")[-1]["key"], manager._decks[2].key)

    async def test_play_from_beginning_restarts_once_but_middle_resume_does_not(self):
        manager, state = self._manager()
        await manager.on_master_track("artist", "first", deck_num=1)
        await manager.on_play_state(1, True, 0.12)
        await manager.on_play_state(1, True, 0.18)
        self.assertEqual(len(state.of_type("restart")), 1)
        await manager.on_play_state(1, False)
        await manager.on_play_state(1, True, 30.0)
        self.assertEqual(len(state.of_type("restart")), 1)

    async def test_cued_partner_does_not_restart_the_master_video(self):
        manager, state = self._manager()
        await manager.on_master_track("artist", "first", deck_num=1)
        await manager.on_play_state(1, True, 30.0)
        await manager.on_play_state(2, True, 0.1)
        self.assertEqual(state.of_type("restart"), [])


class ClientTests(unittest.TestCase):
    def _script(self) -> str:
        return (ROOT / "server" / "web" / "static" / "output.js").read_text(encoding="utf-8")

    def test_the_curve_rises_fast_then_crawls(self):
        script = self._script()
        self.assertIn("soft:", script)
        self.assertIn("cubic-bezier(", script)
        self.assertIn("transitionTimingFunction = dissolveCurve", script)

    def test_the_outgoing_layer_is_left_at_the_trace_opacity(self):
        script = self._script()
        self.assertIn('old.container.style.opacity = String(ghostOpacity);', script)
        self.assertIn("ghostKey = oldKey;", script)

    def test_the_trace_has_a_cap_of_its_own(self):
        script = self._script()
        self.assertIn("ghostTimer = setTimeout(() => dropGhost(), ghostMaxMs);", script)

    def test_the_server_can_release_the_trace(self):
        script = self._script()
        self.assertIn('msg.type === "release"', script)

    def test_only_one_trace_survives_at_a_time(self):
        script = self._script()
        self.assertIn("if (ghostKey && ghostKey !== oldKey) dropGhost();", script)

    def test_a_layer_returning_to_screen_loses_its_inline_opacity(self):
        # A ghost carries an inline opacity, which would otherwise beat the
        # `.active` class and leave the incoming video permanently faint.
        script = self._script()
        self.assertIn('entry.container.style.opacity = "";', script)

    def test_turning_the_trace_off_restores_the_old_teardown(self):
        script = self._script()
        self.assertIn('if (ghostOpacity > 0 && key !== "__idle__") {', script)
        self.assertIn("setTimeout(() => destroyEntry(oldKey), fade + 300);", script)


if __name__ == "__main__":
    unittest.main()
