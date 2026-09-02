from __future__ import annotations

import asyncio
import json
import socket
import unittest
import urllib.request

import uvicorn
import websockets

from bridge.app import build_bridge_app
from server.config import AppConfig


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class BridgeApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        config = AppConfig()
        config.bridge.metadata_settle_ms = 5
        config.bridge.play_stop_seconds = 0.05
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        uvicorn_config = uvicorn.Config(
            build_bridge_app(config, mock=True),
            host="127.0.0.1",
            port=self.port,
            log_config=None,
            access_log=False,
        )
        self.server = uvicorn.Server(uvicorn_config)
        self.server.install_signal_handlers = lambda: None
        self.server_task = asyncio.create_task(self.server.serve())
        for _ in range(100):
            if self.server.started:
                break
            await asyncio.sleep(0.01)
        self.assertTrue(self.server.started)

    async def asyncTearDown(self):
        self.server.should_exit = True
        await asyncio.wait_for(self.server_task, timeout=3)

    async def _request(self, method: str, path: str, body: dict | None = None):
        def run():
            data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
            request = urllib.request.Request(
                self.base + path,
                data=data,
                method=method,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=2) as response:
                return response.status, json.loads(response.read().decode("utf-8"))

        return await asyncio.to_thread(run)

    async def test_mock_debug_flow_and_status_apis(self):
        status, _ = await self._request(
            "POST",
            "/debug/deck/2/load",
            {"artist": "LiSA", "title": "crossing field", "album": "LOVER“S”MiLE"},
        )
        self.assertEqual(status, 200)
        _, decks = await self._request("GET", "/api/decks")
        self.assertEqual(decks["connection_state"], "CONNECTED")
        self.assertEqual(decks["decks"]["2"]["title"], "crossing field")
        self.assertFalse(decks["decks"]["2"]["playing"])

        # Pressing MASTER switches straight away, before the deck is started:
        # the DJ has already named the deck, so the video does not wait for the
        # play that follows (bridge.switch_on_master_before_play).
        await self._request("POST", "/debug/master/2", {})
        await asyncio.sleep(0.09)
        _, on_master = await self._request("GET", "/api/status")
        self.assertEqual(on_master["last_event"]["type"], "master_track_changed")
        self.assertFalse(on_master["last_event"]["playing"])
        self.assertIsNotNone(on_master["master_switch_latency_ms"])

        await self._request("POST", "/debug/deck/2/play", {})
        await asyncio.sleep(0.09)
        _, master = await self._request("GET", "/api/master")
        self.assertEqual(master["tempo_master_deck"], 2)
        self.assertTrue(master["master"]["playing"])
        self.assertEqual(master["master"]["title"], "crossing field")

    async def test_events_websocket_receives_json_events(self):
        async with websockets.connect(f"ws://127.0.0.1:{self.port}/events") as websocket:
            snapshot = json.loads(await websocket.recv())
            self.assertEqual(snapshot["type"], "bridge_snapshot")
            await self._request(
                "POST",
                "/debug/deck/1/load",
                {"artist": "ClariS", "title": "コネクト"},
            )
            event = json.loads(await websocket.recv())
            self.assertEqual(event["type"], "deck_track_loaded")
            self.assertEqual(event["deck"], 1)


if __name__ == "__main__":
    unittest.main()

