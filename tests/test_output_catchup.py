"""A page opened mid-set has to be shown what is already playing.

Reported: the same URL showed video in Chrome and nothing in OBS. Chrome had
been open since the last track change and had received its "play"; OBS was added
afterwards and got only the snapshot, which the output page reads for its own
bookkeeping and never starts playback from. It would have stayed black until the
next track change.
"""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest import mock

from server.web import routes_output


class Sent:
    def __init__(self):
        self.messages: list[dict] = []

    async def accept(self):
        pass

    async def send_text(self, payload):
        self.messages.append(json.loads(payload))

    async def receive_text(self):
        raise RuntimeCancelled

    headers: dict = {"user-agent": "Mozilla/5.0 OBS/30.0 Chrome/103"}


class RuntimeCancelled(Exception):
    """Ends the keep-alive loop in the test."""


class _State:
    def __init__(self, source):
        self._source = source
        self.client_count = 1

    def snapshot(self):
        return {"type": "state", "track": {"artist": "a", "title": "t"}, "source": self._source}

    async def register(self, ws):
        pass

    async def unregister(self, ws):
        pass


async def _connect(source):
    ws = Sent()
    ws.app = SimpleNamespace(state=SimpleNamespace(ctx=SimpleNamespace(state=_State(source))))
    with mock.patch.object(routes_output, "WebSocketDisconnect", RuntimeCancelled):
        await routes_output.websocket_endpoint(ws)
    return ws.messages


class OutputCatchUpTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_new_client_is_told_what_is_playing(self):
        source = {"kind": "youtube", "play_url": "u", "label": "l", "video_id": "v", "channel_name": "c"}
        messages = await _connect(source)
        kinds = [message["type"] for message in messages]
        self.assertEqual(kinds, ["state", "play"])
        self.assertEqual(messages[1]["source"], source)
        # Nothing to fade from on a page that has just opened.
        self.assertEqual(messages[1]["crossfade_ms"], 0)

    async def test_nothing_extra_is_sent_when_nothing_is_playing(self):
        messages = await _connect(None)
        self.assertEqual([message["type"] for message in messages], ["state"])

    async def test_obs_is_named_in_the_log(self):
        # "It works in Chrome but not in OBS" is unactionable without knowing
        # whether OBS reached the page at all; both are Chromium.
        self.assertEqual(routes_output._viewer("Mozilla/5.0 OBS/30.0 Chrome/103"), "OBS")
        self.assertEqual(routes_output._viewer("Mozilla/5.0 Chrome/120 Safari"), "Chrome")


if __name__ == "__main__":
    unittest.main()
