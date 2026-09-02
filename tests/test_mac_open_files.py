"""The macOS load watcher, tested by feeding it lsof output.

Everything platform-specific here is the *shape* of what lsof prints and the
baseline/delta rule applied to it, both of which are pure text handling. Running
these on Windows is the point: the logic is verified where it is written, and
the Mac tester only has to confirm the one thing tests cannot — that rekordbox
really does keep the audio file open when a deck loads it.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from bridge import mac_open_files as module

# lsof -F n prints one tagged record per line: p=pid, f=descriptor, n=name.
LSOF_OUTPUT = """p840
f0
n/dev/null
f7
n/Applications/rekordbox 7/rekordbox.app/Contents/MacOS/rekordbox
f9
n/Users/dj/Music/Artist/Song.m4a
f11
n->0x0123456789
f12
npipe
"""


class OpenFilesTests(unittest.TestCase):
    def test_only_absolute_paths_are_returned(self):
        # Sockets and pipes are named records too; neither is a file on disk.
        with mock.patch.object(module, "_run", return_value=LSOF_OUTPUT):
            paths = module.open_files([840])
        self.assertEqual(
            paths,
            {
                "/dev/null",
                "/Applications/rekordbox 7/rekordbox.app/Contents/MacOS/rekordbox",
                "/Users/dj/Music/Artist/Song.m4a",
            },
        )

    def test_several_pids_are_asked_for_in_one_call(self):
        # rekordbox runs helper processes; one lsof beats one per process.
        with mock.patch.object(module, "_run", return_value="") as run:
            module.open_files([840, 841])
        self.assertIn("840,841", run.call_args[0][0])

    def test_no_pids_means_no_call(self):
        with mock.patch.object(module, "_run") as run:
            self.assertEqual(module.open_files([]), set())
        run.assert_not_called()

    def test_lsof_failing_is_not_an_error(self):
        with mock.patch.object(module, "_run", return_value=None):
            self.assertEqual(module.open_files([840]), set())


class WatcherPollingTests(unittest.TestCase):
    def _watcher(self):
        seen: list[Path] = []
        watcher = module.OpenFileWatcher(seen.append)
        return watcher, seen

    def test_the_first_reading_is_a_baseline_and_reports_nothing(self):
        # What rekordbox already had open is not a load that just happened.
        watcher, seen = self._watcher()
        watcher._pids = [840]
        with mock.patch.object(module, "open_files", return_value={"/a.m4a"}):
            watcher._poll()
        self.assertEqual(seen, [])

    def test_a_newly_opened_file_is_reported_once(self):
        watcher, seen = self._watcher()
        watcher._pids = [840]
        with mock.patch.object(module, "open_files", side_effect=[{"/a.m4a"}, {"/a.m4a", "/b.m4a"}, {"/a.m4a", "/b.m4a"}]):
            watcher._poll()
            watcher._poll()
            watcher._poll()
        self.assertEqual(seen, [Path("/b.m4a")])

    def test_a_closed_file_reopening_is_reported_again(self):
        # Ejecting a track and loading it back has to trigger the video twice,
        # so the delta must be against the previous reading, not against ever.
        watcher, seen = self._watcher()
        watcher._pids = [840]
        readings = [{"/lib"}, {"/lib", "/b.m4a"}, {"/lib"}, {"/lib", "/b.m4a"}]
        with mock.patch.object(module, "open_files", side_effect=readings):
            for _ in readings:
                watcher._poll()
        self.assertEqual(seen, [Path("/b.m4a"), Path("/b.m4a")])

    def test_rekordbox_restarting_rebaselines_instead_of_reporting_everything(self):
        watcher, seen = self._watcher()
        watcher._pids = [840]
        with mock.patch.object(module, "open_files", side_effect=[set(), {"/x.m4a", "/y.m4a"}]):
            with mock.patch.object(module, "find_rekordbox_pids", return_value=[999]):
                watcher._poll()
            self.assertEqual(watcher._pids, [999])
            watcher._poll()
        self.assertEqual(seen, [])

    def test_a_raising_callback_does_not_stop_the_watch(self):
        def explode(_path):
            raise RuntimeError("boom")

        watcher = module.OpenFileWatcher(explode)
        watcher._pids = [840]
        with mock.patch.object(module, "open_files", side_effect=[{"/a.m4a"}, {"/a.m4a", "/b.m4a"}]):
            watcher._poll()
            watcher._poll()
        self.assertEqual(watcher._known, {"/a.m4a", "/b.m4a"})


class ProcessLookupTests(unittest.TestCase):
    def test_the_exact_process_name_is_tried_first(self):
        # Matching the command line instead would also match this test run.
        with mock.patch.object(module, "_run", return_value="840\n") as run:
            self.assertEqual(module.find_rekordbox_pids(), [840])
        self.assertEqual(run.call_args[0][0], ["pgrep", "-x", "rekordbox"])

    def test_the_bundle_path_is_the_fallback(self):
        with mock.patch.object(module, "_run", side_effect=["", "841\n842\n"]):
            self.assertEqual(module.find_rekordbox_pids(), [841, 842])

    def test_rekordbox_not_running_is_an_empty_list(self):
        with mock.patch.object(module, "_run", return_value=""):
            self.assertEqual(module.find_rekordbox_pids(), [])


if __name__ == "__main__":
    unittest.main()
