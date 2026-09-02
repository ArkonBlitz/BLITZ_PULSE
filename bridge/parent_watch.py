"""Make the bridge follow its parent out, whatever ends the parent.

The bridge runs as a subprocess of the launcher, and the launcher's own cleanup
only runs when it exits normally. Closing the console window runs no cleanup at
all, and Ctrl+C races cmd.exe's "Terminate batch job?" prompt — either way the
bridge could survive, keep holding port 8766, and be adopted by the next launch.
That is how a session ends up quietly running the previous build, which cost a
long evening of confusion.

Rather than trying to make every exit path tidy, the child watches the parent:
when the parent goes, so does the child.
"""

from __future__ import annotations

import os
import sys
import threading
import time

PARENT_PID_VAR = "BLITZPULSE_PARENT_PID"
POLL_SECONDS = 2.0


def _wait_for_windows_exit(pid: int) -> None:
    import ctypes

    SYNCHRONIZE = 0x00100000
    INFINITE = 0xFFFFFFFF
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        # Already gone, or not ours to wait on. Either way there is nothing to
        # follow, so do not take the process down on a guess.
        return
    try:
        # No polling: the kernel wakes us the moment the parent ends.
        kernel32.WaitForSingleObject(ctypes.c_void_p(handle), INFINITE)
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def _wait_for_posix_exit(pid: int) -> None:
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            # Alive, just not ours to signal.
            pass
        time.sleep(POLL_SECONDS)


def _follow(pid: int) -> None:
    if sys.platform == "win32":
        _wait_for_windows_exit(pid)
    else:
        _wait_for_posix_exit(pid)
    # The parent is gone and took the reason for this process with it. Exit
    # without unwinding: there is nobody left to report a clean shutdown to,
    # and the port has to be free before the next launch asks for it.
    os._exit(0)


def exit_when_parent_does(pid: int | None = None) -> bool:
    """Watch the launcher; end this process when it ends. True if watching."""
    if pid is None:
        raw = os.environ.get(PARENT_PID_VAR, "")
        if not raw.isdigit():
            return False
        pid = int(raw)
    if pid <= 0:
        return False
    threading.Thread(target=_follow, args=(pid,), daemon=True).start()
    return True
