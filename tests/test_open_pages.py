"""Opening the pages the DJ needs, without opening them as administrator.

The two addresses that matter — the admin page and the Bridge diagnostic page —
were only ever printed to a console that is behind the OBS window by the time
anyone looks for them.
"""

from __future__ import annotations

import socket
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from server import open_pages


def _config(open_browser: bool = True, server_port: int = 8765, bridge_port: int = 8766):
    return SimpleNamespace(
        server=SimpleNamespace(host="127.0.0.1", port=server_port, open_browser=open_browser),
        bridge=SimpleNamespace(host="127.0.0.1", port=bridge_port),
    )


class ElevationTests(unittest.TestCase):
    """BLITZ PULSE runs elevated so it can read rekordbox's memory.

    A browser started straight from here inherits that: a second Chrome running
    as administrator, with its own profile, separate from the one the DJ already
    has open — and on many machines Chrome simply declines to start that way.
    """

    @unittest.skipUnless(sys.platform == "win32", "Windows elevation only")
    def test_the_url_goes_through_explorer_so_it_lands_at_user_level(self):
        with mock.patch.object(open_pages.subprocess, "Popen") as popen:
            open_pages.open_url("http://127.0.0.1:8765/admin")
        popen.assert_called_once()
        command = popen.call_args[0][0]
        self.assertEqual(command[0], "explorer.exe")
        self.assertEqual(command[1], "http://127.0.0.1:8765/admin")

    @unittest.skipUnless(sys.platform == "win32", "Windows elevation only")
    def test_a_failure_to_reach_explorer_falls_back_rather_than_raising(self):
        with mock.patch.object(
            open_pages.subprocess, "Popen", side_effect=OSError("no shell")
        ), mock.patch.object(open_pages.webbrowser, "open") as fallback:
            open_pages.open_url("http://127.0.0.1:8765/admin")
        fallback.assert_called_once_with("http://127.0.0.1:8765/admin")

    def test_a_browser_that_cannot_open_never_takes_the_app_down(self):
        with mock.patch.object(
            open_pages.subprocess, "Popen", side_effect=OSError("no shell")
        ), mock.patch.object(
            open_pages.webbrowser, "open", side_effect=RuntimeError("no browser")
        ):
            open_pages.open_url("http://127.0.0.1:8765/admin")  # must not raise


class WaitingTests(unittest.TestCase):
    """Opened when the port answers, not on a timer.

    The bridge is a separate process that binds a moment after this one, so a
    timer lands on "接続できません" often enough to be worse than not opening.
    """

    def _listener(self) -> int:
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(16)
        self.addCleanup(server.close)
        return server.getsockname()[1]

    def test_both_pages_that_answer_are_opened(self):
        admin, bridge = self._listener(), self._listener()
        opened = []
        with mock.patch.object(open_pages, "open_url", opened.append):
            open_pages.open_pages(_config(server_port=admin, bridge_port=bridge))
        self.assertEqual(
            opened,
            [f"http://127.0.0.1:{admin}/admin", f"http://127.0.0.1:{bridge}/"],
        )

    def test_a_slow_bridge_does_not_cost_the_admin_page_its_chance(self):
        # One budget shared between the two meant a bridge that never bound
        # could use it all up before the admin page was even tried.
        closed = 1  # nothing listens on port 1
        bridge = self._listener()
        opened = []
        with mock.patch.object(open_pages, "open_url", opened.append), mock.patch.object(
            open_pages, "WAIT_SECONDS", 0.3
        ), mock.patch.object(open_pages, "POLL_SECONDS", 0.05):
            open_pages.open_pages(_config(server_port=closed, bridge_port=bridge))
        self.assertEqual(opened, [f"http://127.0.0.1:{bridge}/"])

    def test_a_page_that_never_answers_is_skipped_without_hanging(self):
        port = self._listener()
        closed = 1  # nothing listens on port 1
        opened = []
        with mock.patch.object(open_pages, "open_url", opened.append), mock.patch.object(
            open_pages, "WAIT_SECONDS", 0.3
        ), mock.patch.object(open_pages, "POLL_SECONDS", 0.05):
            open_pages.open_pages(_config(server_port=port, bridge_port=closed))
        self.assertEqual(opened, [f"http://127.0.0.1:{port}/admin"])

    def test_turning_it_off_opens_nothing(self):
        with mock.patch.object(open_pages, "open_pages") as work:
            thread = open_pages.open_pages_in_background(_config(open_browser=False))
        self.assertIsNone(thread)
        work.assert_not_called()

    def test_it_never_blocks_the_server_thread(self):
        with mock.patch.object(open_pages, "open_pages", lambda config: None):
            thread = open_pages.open_pages_in_background(_config())
        self.assertIsInstance(thread, threading.Thread)
        self.assertTrue(thread.daemon, "must not keep the process alive on exit")
        thread.join(timeout=2.0)


class WiringTests(unittest.TestCase):
    def test_the_self_test_does_not_open_two_tabs(self):
        """``build_app`` runs during packaging. Only ``main`` may open pages."""
        source = (
            __import__("pathlib").Path(__file__).resolve().parents[1]
            / "server"
            / "main.py"
        ).read_text(encoding="utf-8")
        build = source[source.index("def build_app("): source.index("def main(")]
        self.assertNotIn("open_pages_in_background", build)
        self.assertIn("open_pages_in_background(config)", source[source.index("def main("):])


if __name__ == "__main__":
    unittest.main()
