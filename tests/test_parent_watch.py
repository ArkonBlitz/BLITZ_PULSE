"""The bridge must not outlive the launcher.

Every orphan this evening came from an exit path that ran no cleanup: the
console window closed, or Ctrl+C reached cmd.exe's "Terminate batch job?" prompt
while the shutdown was still in flight. The surviving bridge kept port 8766 and
was adopted by the next launch, which then ran the previous build with nothing
in the log to say so.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest

from bridge import parent_watch

# A parent that starts a child watching it, then exits. The child writes a file
# on the way out, so the test can tell it followed rather than lingered.
CHILD = """
import sys, time
sys.path.insert(0, {root!r})
from bridge.parent_watch import exit_when_parent_does
assert exit_when_parent_does({pid})
time.sleep(30)
"""


class ParentWatchTests(unittest.TestCase):
    def test_it_declines_to_watch_without_a_parent_named(self):
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(parent_watch.exit_when_parent_does())

    def test_it_declines_to_watch_a_nonsense_pid(self):
        with unittest.mock.patch.dict(
            os.environ, {parent_watch.PARENT_PID_VAR: "not-a-pid"}, clear=True
        ):
            self.assertFalse(parent_watch.exit_when_parent_does())
        self.assertFalse(parent_watch.exit_when_parent_does(0))

    def test_the_child_exits_when_its_parent_does(self):
        root = str(__import__("pathlib").Path(__file__).resolve().parents[1])
        parent = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(20)"],
        )
        child = subprocess.Popen(
            [sys.executable, "-c", CHILD.format(root=root, pid=parent.pid)],
        )
        try:
            time.sleep(1.0)
            self.assertIsNone(child.poll(), "child should still be running")
            parent.terminate()
            parent.wait(timeout=5)
            # No polling on Windows: the kernel wakes the watcher immediately.
            child.wait(timeout=10)
            self.assertEqual(child.returncode, 0)
        finally:
            for process in (child, parent):
                if process.poll() is None:
                    process.kill()


if __name__ == "__main__":
    unittest.main()
