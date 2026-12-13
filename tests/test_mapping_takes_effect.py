"""Pressing 登録 has to change the picture, not just the mapping file.

Reported 2026-09-02: a track was loaded, found in the admin page, given a video
through the new YouTube search, and registered — and the OBS browser source went
black until it was reloaded by hand. Two independent faults produced that, one on
each side of the WebSocket, and either one alone is enough to reproduce it.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from server.matching.normalize import track_key
from server.models import VideoSource
from server.realtime.deck_manager import DeckStateManager, DeckState


ROOT = Path(__file__).resolve().parents[1]


class _Config:
    class video:
        crossfade_ms = 250
        idle_fallback_seconds = 0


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
        self.state_broadcasts = 0

    async def broadcast(self, message):
        self.messages.append(message)

    async def broadcast_state(self):
        self.state_broadcasts += 1


class _NowPlaying:
    def write(self, track):
        pass

    def clear(self):
        pass


class _Resolver:
    last_lookup_source = "mapping"

    def __init__(self):
        self.calls = 0

    async def resolve(self, track):
        self.calls += 1
        return VideoSource(kind="local", play_url="/videos/new.mp4", label="new.mp4"), []

    def fallback_source(self):
        return VideoSource(kind="fallback", play_url="/static/fallback.mp4", label="fallback")


class ReresolveReportsWhetherItSwitches(unittest.IsolatedAsyncioTestCase):
    """The deck path only puts a video on screen for the MASTER deck.

    Identity usually arrives from History, so the song on screen frequently
    belongs to no MASTER deck at all. The caller has to be able to tell, or the
    registration silently changes nothing visible.
    """

    def _manager(self):
        state = _State()
        manager = DeckStateManager(
            config=_Config(),
            state=state,
            resolver=_Resolver(),
            nowplaying_writer=_NowPlaying(),
        )
        deck = DeckState()
        deck.artist, deck.title = "水樹奈々", "DISCOTHEQUE"
        deck.key = track_key(deck.artist, deck.title)
        deck.source = VideoSource(kind="fallback", play_url="/static/fallback.mp4", label="fallback")
        manager._decks[2] = deck
        return manager, deck

    async def test_a_non_master_deck_reports_that_it_will_not_switch(self):
        manager, deck = self._manager()
        manager._master_key = "someone else"
        found, switching = await manager.reresolve_key(deck.key)
        self.assertTrue(found)
        self.assertFalse(switching)

    async def test_the_master_deck_reports_that_it_will(self):
        manager, deck = self._manager()
        manager._master_key = deck.key
        found, switching = await manager.reresolve_key(deck.key)
        self.assertTrue(found)
        self.assertTrue(switching)

    async def test_a_key_on_no_deck_is_reported_as_not_found(self):
        manager, _ = self._manager()
        found, switching = await manager.reresolve_key("nothing|here")
        self.assertFalse(found)
        self.assertFalse(switching)


class AdminAppliesToTheSongOnScreen(unittest.TestCase):
    """The route has to fall back to the current-track path when the deck won't."""

    def _source(self) -> str:
        text = (ROOT / "server" / "web" / "routes_admin.py").read_text(encoding="utf-8")
        start = text.index("async def _show_now_if_current")
        return text[start : text.index("\nclass ", start)]

    def test_registering_applies_when_the_mapped_song_is_the_one_playing(self):
        body = self._source()
        self.assertIn("ctx.state.current_track", body)
        self.assertIn("ctx.apply_source(", body)

    def test_it_does_nothing_for_a_song_that_is_not_playing(self):
        self.assertIn("return False", self._source())

    def test_both_add_and_delete_go_through_it(self):
        text = (ROOT / "server" / "web" / "routes_admin.py").read_text(encoding="utf-8")
        self.assertEqual(text.count("await _show_now_if_current(ctx"), 2)


class OutputPageReplacesAChangedSource(unittest.TestCase):
    """The browser side of the same bug.

    Layers are keyed by track, so a mapping registered for a track already on
    screen arrived as a preload and a switch carrying the *same* key. ``prepare``
    returned the existing layer and ``activate`` returned early on
    ``key === activeKey``, so the old video stayed — and when the old video was
    the fallback, "stayed" looked like a black screen.
    """

    def _script(self) -> str:
        return (ROOT / "server" / "web" / "static" / "output.js").read_text(encoding="utf-8")

    def test_a_layer_records_which_video_it_is_showing(self):
        script = self._script()
        self.assertIn("function sourceId(source)", script)
        self.assertIn("srcId: sourceId(source)", script)

    def test_the_early_return_is_conditional_on_the_video_being_the_same(self):
        script = self._script()
        self.assertNotRegex(script, r"if \(key === activeKey\) return;")
        self.assertIn("showing.srcId === sourceId(source)", script)

    def test_a_hidden_layer_with_a_stale_video_is_rebuilt(self):
        script = self._script()
        prepare = script[script.index("async function prepare(") : script.index("async function activate(")]
        self.assertIn("existing.srcId === sourceId(source)", prepare)
        self.assertIn("destroyEntry(key)", prepare)

    def test_the_visible_layer_is_retired_rather_than_torn_down(self):
        # Destroying it first would black the screen for the length of the
        # rebuild, which on a YouTube embed is seconds.
        script = self._script()
        self.assertIn("function retireActive()", script)
        activate = script[script.index("async function activate(") :]
        self.assertIn("retireActive();", activate)

    def test_a_layer_being_switched_to_cannot_be_evicted(self):
        """The race that kept the fallback on screen mid-song.

        A YouTube layer takes a second or two to cue. Every preload arriving in
        that window ran the eviction loop, which counted the layer being
        switched to as spare — and file-access load notifications repeat for a
        playing track, so they arrive in bursts. The switch then hit the
        "evicted while waiting" return and the screen kept the fallback.
        """
        script = self._script()
        self.assertIn("const activating = new Set();", script)
        self.assertIn("!activating.has(k)", script)
        activate = script[script.index("async function activate(") :]
        self.assertIn("activating.add(key);", activate)
        self.assertIn("activating.delete(key);", activate)

    def test_a_layer_lost_anyway_is_rebuilt_rather_than_abandoned(self):
        activate = self._script()
        activate = activate[activate.index("async function activate(") :]
        # One rebuild attempt, then give up — never a loop.
        self.assertEqual(activate.count("entry = await prepare(key, source);"), 2)

    def test_the_page_reports_what_it_did_to_the_server_log(self):
        # An OBS browser source has no console anyone can open mid-set.
        script = self._script()
        self.assertIn("function report(text)", script)
        self.assertIn('socket.send(`video:${text}`)', script)
        routes = (ROOT / "server" / "web" / "routes_output.py").read_text(encoding="utf-8")
        self.assertIn('message.startswith("video:")', routes)

    def test_the_script_url_carries_a_fresh_version(self):
        # An already-open browser source keeps its old script otherwise, and
        # this fix only exists in the new one.
        html = (ROOT / "server" / "web" / "static" / "output.html").read_text(encoding="utf-8")
        self.assertRegex(html, r"output\.js\?v=\d{8}-\d+")


if __name__ == "__main__":
    unittest.main()
