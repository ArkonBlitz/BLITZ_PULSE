from __future__ import annotations

import asyncio
import json
import socket
import tempfile
import unittest
import urllib.request
from pathlib import Path

import uvicorn

from bridge.app import build_bridge_app
from server.config import AppConfig
from server.main import build_app
from server.matching.normalize import track_key


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class BlitzPulseBridgeIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        (root / "videos").mkdir()

        self.bridge_port = _free_port()
        self.blitzpulse_port = _free_port()
        config = AppConfig()
        config.bridge.port = self.bridge_port
        config.bridge.metadata_settle_ms = 5
        config.bridge.play_stop_seconds = 0.05
        config.realtime.bridge_url = f"ws://127.0.0.1:{self.bridge_port}/events"
        config.rekordbox.detection_method = "none"
        config.youtube.enabled = False
        config.local_video.directory = str(root / "videos")
        config.cache.db_path = str(root / "cache.db")
        config.mapping.path = str(root / "mapping.json")
        config.blacklist.path = str(root / "blacklist.json")
        config.nowplaying.output_dir = str(root / "output")
        config.fallback.video = str(root / "missing-fallback.mp4")

        self.bridge_app = build_bridge_app(config, mock=True)
        self.blitzpulse_app = build_app(config)
        self.bridge_server, self.bridge_task = await self._start_server(
            self.bridge_app, self.bridge_port
        )
        self.blitzpulse_server, self.blitzpulse_task = await self._start_server(
            self.blitzpulse_app, self.blitzpulse_port
        )
        self.bridge_base = f"http://127.0.0.1:{self.bridge_port}"
        self.blitzpulse_base = f"http://127.0.0.1:{self.blitzpulse_port}"

    async def asyncTearDown(self):
        self.blitzpulse_server.should_exit = True
        self.bridge_server.should_exit = True
        await asyncio.wait_for(
            asyncio.gather(self.blitzpulse_task, self.bridge_task), timeout=4
        )
        self.temp.cleanup()

    async def _start_server(self, app, port: int):
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_config=None,
            access_log=False,
        )
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None
        task = asyncio.create_task(server.serve())
        for _ in range(500):
            if server.started:
                return server, task
            await asyncio.sleep(0.01)
        self.fail(f"server failed to start on port {port}")

    async def _request(self, base: str, method: str, path: str, body: dict | None = None):
        def run():
            data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
            request = urllib.request.Request(
                base + path,
                data=data,
                method=method,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=3) as response:
                return json.loads(response.read().decode("utf-8"))

        return await asyncio.to_thread(run)

    async def _wait_state(self, predicate, timeout: float = 2.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            state = await self._request(self.blitzpulse_base, "GET", "/api/state")
            if predicate(state):
                return state
            await asyncio.sleep(0.02)
        self.fail("BLITZ PULSE state did not reach expected condition")

    async def test_730_load_switches_without_master(self):
        await self._wait_state(lambda state: state["link_connected"])
        ctx = self.bridge_app.state.ctx
        await ctx.bus.publish({
            "type": "compatibility_changed", "connection_state": "DEGRADED",
            "provider": "file_access", "rekordbox_version": "7.3.0",
            "compatibility": {"ready": False},
        })
        await ctx.engine.set_provider_connected("file_access", True, degraded=True)
        await ctx.engine.observe_history_track("Artist", "First", source="load")
        await self._wait_state(lambda s: (s.get("track") or {}).get("title") == "First")
        await ctx.engine.observe_history_track("Artist", "Second", source="load")
        state = await self._wait_state(lambda s: (s.get("track") or {}).get("title") == "Second")
        self.assertIsNone(state.get("tempo_master_deck"))

    async def test_load_preloads_without_switch_then_master_play_switches(self):
        await self._wait_state(lambda state: state["link_connected"])
        await self._request(
            self.bridge_base,
            "POST",
            "/debug/deck/2/load",
            {"artist": "LiSA", "title": "crossing field"},
        )
        loaded = await self._wait_state(
            lambda state: state.get("decks", {}).get("2", {}).get("ready") is True
        )
        self.assertEqual(loaded["decks"]["2"]["title"], "crossing field")
        self.assertIsNone(loaded["track"])
        self.assertIsNone(loaded["source"])

        # MASTER is the switch. The deck has not been started yet, and the video
        # changes anyway: the preload above is what makes that instant.
        await self._request(self.bridge_base, "POST", "/debug/master/2", {})
        switched = await self._wait_state(
            lambda state: state.get("track", {}).get("title") == "crossing field"
            if state.get("track")
            else False
        )
        self.assertEqual(switched["tempo_master_deck"], 2)
        self.assertFalse(switched["decks"]["2"]["playing"])
        self.assertEqual(switched["source"]["kind"], "fallback")

        await self._request(self.bridge_base, "POST", "/debug/deck/2/play", {})
        playing = await self._wait_state(
            lambda state: state.get("decks", {}).get("2", {}).get("playing") is True
        )
        self.assertEqual(playing["track"]["title"], "crossing field")

    async def test_master_deck_is_visible_before_its_track_identity_arrives(self):
        await self._wait_state(lambda state: state["link_connected"])
        await self._request(self.bridge_base, "POST", "/debug/master/3", {})
        state = await self._wait_state(
            lambda current: current.get("tempo_master_deck") == 3
            and "3" in current.get("decks", {})
        )
        self.assertTrue(state["decks"]["3"]["tempo_master"])
        self.assertEqual(state["decks"]["3"]["title"], "")

    async def test_admin_deck_selector_script_is_never_stale_cached(self):
        def fetch(path: str):
            with urllib.request.urlopen(self.blitzpulse_base + path, timeout=3) as response:
                return response.read().decode("utf-8"), response.headers

        html, html_headers = await asyncio.to_thread(fetch, "/admin")
        script, script_headers = await asyncio.to_thread(
            fetch, "/static/admin.js?v=20260831-11"
        )
        # The point is that a version is present, not which one: pinning the
        # string turned every UI change into an unrelated test edit.
        self.assertRegex(html, r"/static/admin\.js\?v=\d{8}-\d+")
        self.assertIn("searchForDeck('1')", html)
        self.assertIn("searchForDeck('2')", html)
        self.assertIn("searchPreparedTrack()", html)
        self.assertIn("fillFromMaster()", html)
        self.assertEqual(html.count("clearDeckDisplay("), 2)
        self.assertIn("window.selectDeckSlot", script)
        self.assertIn('id="admin-menu-button"', html)
        self.assertIn('data-jump-target="registered-mappings"', html)
        self.assertIn('data-collapse-key="registered-mappings"', html)
        self.assertIn('id="settings-card"', html)
        self.assertIn('id="local-folder-card"', html)
        self.assertIn('id="local-video-options"', html)
        self.assertIn("初期認識中でも曲を割り当て", html)
        self.assertIn("/api/local_dir/browse", script)
        self.assertIn("setInterval(loadLocalFiles, 5000)", script)
        # The hand-typed YouTube search: a free-text box, and results rendered
        # as a picture list one click away from being registered.
        self.assertIn('id="premap-query"', html)
        self.assertIn("function renderCandidate", script)
        self.assertIn("cand-thumb", script)
        self.assertIn("cand-thumb", html)  # its style has to ship too
        self.assertIn("registerMappingCandidate", script)
        self.assertNotIn('id="youtube-candidates-card"', html)
        self.assertNotIn('id="quick-actions-card"', html)
        self.assertIn("initAdminMenu", script)
        self.assertIn("initCollapsibles", script)
        self.assertIn("no-store", html_headers.get("Cache-Control", ""))
        self.assertIn("no-store", script_headers.get("Cache-Control", ""))

    async def test_apple_track_loaded_before_startup_can_be_placed_without_a_load_event(self):
        from unittest.mock import patch
        await self._wait_state(lambda state: state["link_connected"])
        with patch("server.web.routes_admin.read_apple_tracks",
                   return_value=[{"artist": "Singer", "title": "Song"}]):
            await self._request(self.blitzpulse_base, "POST", "/api/decks/place_named/1",
                                {"key": track_key("Singer", "Song"), "collection": True})
        state = await self._wait_state(
            lambda s: s.get("decks", {}).get("1", {}).get("title") == "Song")
        self.assertIsNone(state["track"])

    async def test_two_decks_keep_their_tracks_and_only_master_reaches_now_playing(self):
        await self._wait_state(lambda state: state["link_connected"])
        await self._request(
            self.bridge_base,
            "POST",
            "/debug/deck/1/load",
            {"artist": "Artist One", "title": "Deck One Song"},
        )
        await self._request(
            self.bridge_base,
            "POST",
            "/debug/deck/2/load",
            {"artist": "Artist Two", "title": "Deck Two Song"},
        )
        loaded = await self._wait_state(
            lambda state: all(
                state.get("decks", {}).get(str(deck), {}).get("ready") is True
                for deck in (1, 2)
            )
        )
        self.assertEqual(loaded["decks"]["1"]["title"], "Deck One Song")
        self.assertEqual(loaded["decks"]["2"]["title"], "Deck Two Song")
        self.assertIsNone(loaded["track"])
        self.assertIsNone(loaded["source"])

        output_dir = Path(self.temp.name) / "output"
        self.assertFalse((output_dir / "ArtistTitle.txt").exists())

        await self._request(self.bridge_base, "POST", "/debug/master/1", {})
        master_one = await self._wait_state(
            lambda state: (state.get("track") or {}).get("title") == "Deck One Song"
        )
        self.assertEqual(master_one["tempo_master_deck"], 1)
        self.assertEqual(
            (output_dir / "ArtistTitle.txt").read_text(encoding="utf-8"),
            "Artist One - Deck One Song",
        )

        # Deck 2 was already preloaded, but remains off-air until MASTER moves.
        self.assertEqual(master_one["decks"]["2"]["title"], "Deck Two Song")
        self.assertEqual(master_one["track"]["title"], "Deck One Song")
        await self._request(self.bridge_base, "POST", "/debug/master/2", {})
        master_two = await self._wait_state(
            lambda state: (state.get("track") or {}).get("title") == "Deck Two Song"
        )
        self.assertEqual(master_two["tempo_master_deck"], 2)
        self.assertEqual(
            (output_dir / "ArtistTitle.txt").read_text(encoding="utf-8"),
            "Artist Two - Deck Two Song",
        )

    async def test_unattributed_load_prepares_video_before_master_switch(self):
        await self._wait_state(lambda state: state["link_connected"])
        artist, title = "Incoming Artist", "Incoming Song"
        key = track_key(artist, title)

        # FileAccess identity can precede any visible transport/deck. It must
        # prepare silently rather than switch or wait for MASTER to resolve.
        await self.bridge_app.state.ctx.bus.publish(
            {
                "type": "history_track_detected",
                "provider": "direct_memory",
                "connection_state": "DEGRADED",
                "track": {"artist": artist, "title": title},
            }
        )
        deadline = asyncio.get_running_loop().time() + 2.0
        manager = self.blitzpulse_app.state.ctx.deck_manager
        while key not in manager._identity_prepared:
            if asyncio.get_running_loop().time() >= deadline:
                self.fail("unattributed track was not prepared")
            await asyncio.sleep(0.02)
        silent = await self._request(self.blitzpulse_base, "GET", "/api/state")
        self.assertIsNone(silent["track"])
        self.assertIsNone(silent["source"])
        hint = silent["unassigned_tracks"][0]
        self.assertEqual(hint["key"], key)
        self.assertTrue(hint["ready"])
        await self._request(self.blitzpulse_base, "POST", "/api/decks/place_named/2", {"key": key})
        loaded = await self._wait_state(
            lambda state: state.get("decks", {}).get("2", {}).get("ready") is True
        )
        self.assertIsNone(loaded["track"])
        self.assertEqual(loaded["unassigned_tracks"], [])
        await self._request(self.bridge_base, "POST", "/debug/master/2", {})
        switched = await self._wait_state(
            lambda state: (state.get("track") or {}).get("title") == title
        )
        self.assertEqual(switched["tempo_master_deck"], 2)


class OutputLoopRegressionTests(unittest.TestCase):
    def test_output_restarts_youtube_and_local_video_at_end(self):
        script = (
            Path(__file__).parents[1] / "server" / "web" / "static" / "output.js"
        ).read_text(encoding="utf-8")
        self.assertIn("YT.PlayerState.ENDED", script)
        self.assertIn('video.addEventListener("ended"', script)
        self.assertIn("prepared.get(activeKey) === entry", script)
        self.assertIn("YT.PlayerState.ENDED && onAir()", script)


if __name__ == "__main__":
    unittest.main()
