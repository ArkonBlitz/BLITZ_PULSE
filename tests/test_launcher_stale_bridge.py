"""A bridge left over from an earlier run must not be adopted.

Observed 2026-08-30: the fixes were in place, the app was restarted, and the
behaviour did not change. Both ports were still held by processes started before
the edits — closing the console window leaves the bridge subprocess alive, and
the launcher's "is the port open?" check then treats it as a bridge to use. The
session ran the previous build with no sign of it anywhere.
"""

from __future__ import annotations

import unittest
from unittest import mock

from server import launcher


class StaleBridgeTests(unittest.TestCase):
    def _patch(self, *, info, source_mtime, port_open=True):
        return (
            mock.patch.object(launcher, "_running_bridge", return_value=info),
            mock.patch.object(launcher, "newest_source_change", return_value=source_mtime),
            mock.patch.object(launcher, "_port_open", return_value=port_open),
        )

    def test_a_bridge_older_than_the_code_is_stopped(self):
        patches = self._patch(
            info={"pid": 4242, "started_at": 1000.0}, source_mtime=2000.0, port_open=False
        )
        with patches[0], patches[1], patches[2], mock.patch.object(launcher.os, "kill") as kill:
            replaced = launcher.replace_stale_bridge("127.0.0.1", 8766)
        kill.assert_called_once()
        self.assertEqual(kill.call_args[0][0], 4242)
        self.assertTrue(replaced)

    def test_a_bridge_running_the_current_code_is_left_alone(self):
        # Starting the bridge by hand during development must keep working.
        patches = self._patch(info={"pid": 4242, "started_at": 3000.0}, source_mtime=2000.0)
        with patches[0], patches[1], patches[2], mock.patch.object(launcher.os, "kill") as kill:
            replaced = launcher.replace_stale_bridge("127.0.0.1", 8766)
        kill.assert_not_called()
        self.assertFalse(replaced)

    def test_something_that_is_not_our_bridge_is_never_killed(self):
        patches = self._patch(info=None, source_mtime=2000.0)
        with patches[0], patches[1], patches[2], mock.patch.object(launcher.os, "kill") as kill:
            replaced = launcher.replace_stale_bridge("127.0.0.1", 8766)
        kill.assert_not_called()
        self.assertFalse(replaced)

    def test_a_bridge_on_another_machine_is_never_killed(self):
        # The pid would belong to a different computer entirely.
        with mock.patch.object(launcher, "_running_bridge") as running, mock.patch.object(
            launcher.os, "kill"
        ) as kill:
            replaced = launcher.replace_stale_bridge("192.168.0.5", 8766)
        running.assert_not_called()
        kill.assert_not_called()
        self.assertFalse(replaced)

    def test_a_bridge_that_refuses_to_die_does_not_block_startup(self):
        patches = self._patch(
            info={"pid": 4242, "started_at": 1000.0}, source_mtime=2000.0, port_open=True
        )
        with patches[0], patches[1], patches[2], mock.patch.object(
            launcher.os, "kill"
        ), mock.patch.object(launcher, "PORT_RELEASE_SECONDS", 0.05):
            replaced = launcher.replace_stale_bridge("127.0.0.1", 8766)
        self.assertFalse(replaced)

    def test_the_newest_source_change_sees_this_very_file_tree(self):
        # Guards against the path drifting and every bridge looking current.
        self.assertGreater(launcher.newest_source_change(), 0.0)


if __name__ == "__main__":
    unittest.main()
