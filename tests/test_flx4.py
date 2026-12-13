import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from server.realtime.flx4 import FaderInput
from server.web.routes_output import fader_socket


class FaderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = FaderInput()

    def cc(self, channel, number, value, message=0x3C3):
        self.f._message(None, message, 0, (0xB0 + channel) | (number << 8) | (value << 16), 0)

    def test_flx4_only_the_vertical_faders(self):
        self.cc(6, 31, 127)
        self.cc(1, 51, 99)
        self.cc(0, 19, 127, message=0)
        self.cc(2, 19, 77)
        self.assertEqual(self.f.levels, [None, None])
        self.cc(1, 19, 0)
        self.assertEqual(self.f.levels, [None, 0])
        self.cc(0, 19, 127)
        self.cc(1, 19, 65)
        self.cc(1, 51, 1)
        self.assertEqual(self.f.levels, [127, 65])
        self.f.close()
        self.assertEqual(self.f.levels, [None, None])

    def test_busy_does_not_publish_stale_positions(self):
        self.f._api = Mock()
        self.f._api.midiInOpen.return_value = 4
        self.f.levels = [10, 20]
        with patch.object(self.f, "_find", return_value=0), patch(
            "server.realtime.flx4.c.WINFUNCTYPE", create=True, return_value=lambda fn: fn
        ):
            self.f.poll()
        self.assertEqual(self.f.status, "busy")
        self.assertEqual(self.f.levels, [None, None])
        self.f._api.midiInStart.assert_not_called()

    async def test_viewer_gets_standby_and_channels_and_releases_device(self):
        self.f._api = None
        self.f.status = "connected"
        self.f.levels = [112, 54]
        ctx = SimpleNamespace(faders=self.f, resolver=Mock())
        ctx.resolver.fallback_source.return_value = SimpleNamespace(kind="fallback", play_url="/idle", label="idle")
        ws = Mock()
        ws.query_params = {"output": "1"}
        ws.app.state.ctx = ctx
        ws.accept = AsyncMock()
        ws.send_json = AsyncMock(side_effect=[None, OSError()])
        await fader_socket(ws)
        msgs = [args.args[0] for args in ws.send_json.call_args_list]
        self.assertEqual(msgs[0]["source"]["play_url"], "/idle")
        self.assertEqual(msgs[1]["levels"], (112, 54))
        self.assertEqual(self.f.users, 0)
        self.assertEqual(self.f.status, "offline")
