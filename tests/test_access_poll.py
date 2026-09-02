"""The access-time poller, which exists because the notifier is not enough.

Measured on 2026-08-31: a file was opened, reported within 60ms, then opened
again 337 seconds later and never reported at all — while stat already showed
the newer timestamp. NTFS defers writing the last access time to disk for up to
an hour and the change notification follows that write, so a track played
earlier in the set produces no notification when it is loaded again. That is the
case a DJ hits most.
"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

from bridge.access_poll import AccessTimePoller


class AccessTimePollerTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.track = Path(self._dir.name) / "track.m4a"
        self.track.write_bytes(b"audio")
        self.seen: list[Path] = []

    def _poller(self):
        return AccessTimePoller([str(self.track)], self.seen.append, interval=0.05)

    def _touch(self, when: float) -> None:
        os.utime(self.track, ns=(int(when * 1e9), self.track.stat().st_mtime_ns))

    def test_the_first_pass_is_a_baseline(self):
        poller = self._poller()
        poller._scan(report=False)
        self.assertEqual(self.seen, [])

    def test_a_moved_access_time_is_reported(self):
        poller = self._poller()
        poller._scan(report=False)
        self._touch(time.time() + 10)
        poller._scan(report=True)
        self.assertEqual(self.seen, [self.track])

    def test_an_unchanged_access_time_is_not_reported(self):
        poller = self._poller()
        poller._scan(report=False)
        poller._scan(report=True)
        poller._scan(report=True)
        self.assertEqual(self.seen, [])

    def test_reopening_after_a_quiet_pass_reports_again(self):
        # The whole point: the notifier reports the first open and then goes
        # quiet for an hour. A genuine second load has to count.
        poller = self._poller()
        poller._scan(report=False)
        for offset in (10, 20, 30):
            self._touch(time.time() + offset)
            poller._scan(report=True)
            poller._scan(report=True)  # a quiet pass: reading has stopped
        self.assertEqual(self.seen, [self.track] * 3)

    def test_a_track_being_played_is_not_a_load_every_second(self):
        """Observed 03:21: one playing deck reported a load every few seconds.

        rekordbox reads the file continuously while it plays, so the access time
        moves on every pass. Treating each move as an open churned the decks and
        put the playing track onto the other deck as well. A load is the pass
        where reading *starts*.
        """
        poller = self._poller()
        poller._scan(report=False)
        for offset in range(1, 8):  # read, and read, and read
            self._touch(time.time() + offset)
            poller._scan(report=True)
        self.assertEqual(self.seen, [self.track], "the start only")

    def test_a_file_seen_for_the_first_time_mid_run_is_not_a_load(self):
        # New to the library, not newly opened.
        poller = self._poller()
        poller._scan(report=False)
        added = Path(self._dir.name) / "added.m4a"
        added.write_bytes(b"audio")
        poller._paths.append(str(added))
        poller._scan(report=True)
        self.assertEqual(self.seen, [])

    def test_a_file_that_disappears_does_not_stop_the_pass(self):
        missing = Path(self._dir.name) / "gone.m4a"
        poller = AccessTimePoller(
            [str(missing), str(self.track)], self.seen.append, interval=0.05
        )
        poller._scan(report=False)
        self._touch(time.time() + 10)
        poller._scan(report=True)
        self.assertEqual(self.seen, [self.track])

    def test_a_raising_callback_does_not_kill_the_watch(self):
        def explode(_path):
            raise RuntimeError("boom")

        poller = AccessTimePoller([str(self.track)], explode, interval=0.05)
        poller._scan(report=False)
        self._touch(time.time() + 10)
        poller._scan(report=True)  # must not raise
        self._touch(time.time() + 20)
        poller._scan(report=True)

    def test_it_refuses_to_start_with_nothing_to_watch(self):
        with self.assertRaises(OSError):
            AccessTimePoller([], self.seen.append).start()


if __name__ == "__main__":
    unittest.main()
