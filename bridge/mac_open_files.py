"""Watch rekordbox's open files on macOS, so a track load is seen as it happens.

Windows pushes the open at us: ``ReadDirectoryChangesW`` with
``FILE_NOTIFY_CHANGE_LAST_ACCESS`` reports the access the moment it happens.
macOS has no equivalent for *access*. FSEvents and kqueue report writes, and
loading a track writes nothing — the file is only read.

What macOS does have is a cheap way to ask which files a process currently holds
open. rekordbox opens the audio file when a deck loads it and keeps it open, so
polling that list and reporting what is new gives the same signal by a different
route. ``lsof`` ships with macOS: nothing to install, and no elevation, because
the process belongs to the same user.

This is deliberately the *file table*, not memory. Reading another process's
memory on macOS needs ``task_for_pid``, which needs SIP disabled or a signed
entitlement — neither is something a tester should be asked for. Nothing here
opens rekordbox as a process at all, so the clean-room rules do not apply.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

# rekordbox holds the file open for as long as the track is loaded, so the poll
# only has to be faster than a human noticing. A quarter second is well inside
# the time between loading a track and making its deck master.
POLL_SECONDS = 0.25
LSOF_TIMEOUT_SECONDS = 5.0
PROCESS_NAME = "rekordbox"


def _run(args: list[str]) -> str | None:
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=LSOF_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    # lsof exits non-zero when any single search fails, while still printing
    # everything it did find, so the output matters and the status does not.
    return result.stdout or None


def find_rekordbox_pids() -> list[int]:
    """Every process id rekordbox is running under, newest listing first."""
    # -x matches the process *name* exactly. Matching the command line instead
    # would also catch this script, or a Finder window, and report their files.
    for args in (
        ["pgrep", "-x", PROCESS_NAME],
        ["pgrep", "-f", f"{PROCESS_NAME}.app/Contents/MacOS/"],
    ):
        output = _run(args)
        if not output:
            continue
        pids = [int(line) for line in output.split() if line.isdigit()]
        if pids:
            return pids
    return []


def open_files(pids: Iterable[int]) -> set[str]:
    """The absolute paths those processes currently hold open."""
    joined = ",".join(str(pid) for pid in pids)
    if not joined:
        return set()
    # -F n asks for machine-readable output, one record per line; -n and -P stop
    # lsof resolving host names and port names it will never be asked about.
    output = _run(["lsof", "-p", joined, "-F", "n", "-w", "-n", "-P"])
    if not output:
        return set()
    paths: set[str] = set()
    for line in output.splitlines():
        # Records are tagged by their first character: 'n' is a name, and only
        # absolute ones are files on disk (sockets and pipes appear here too).
        if line.startswith("n/"):
            paths.add(line[1:])
    return paths


class OpenFileWatcher:
    """Calls ``on_access(path)`` for every file rekordbox newly opens.

    The files already open when the watch starts are the baseline and are never
    reported: they are the application's own libraries and databases, plus any
    track that was loaded before BLITZ PULSE was. That matches the Windows watcher,
    which likewise only ever sees opens that happen after it starts.
    """

    description = "rekordbox が開いているファイル (lsof)"

    def __init__(self, on_access: Callable[[Path], None], *, interval: float = POLL_SECONDS):
        self._on_access = on_access
        self._interval = max(0.05, interval)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._known: set[str] = set()
        self._pids: list[int] = []

    def start(self) -> None:
        if shutil.which("lsof") is None:
            raise OSError("lsof was not found; it is normally part of macOS")
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=LSOF_TIMEOUT_SECONDS + 1.0)
            self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            self._poll()
            self._stop.wait(self._interval)

    def _poll(self) -> None:
        pids = self._pids
        current = open_files(pids) if pids else set()
        if not current:
            # rekordbox is not running yet, or has been restarted under new pids.
            # Rediscover, and take the next reading as a fresh baseline so the
            # files it opens while starting up are not mistaken for loads.
            self._pids = find_rekordbox_pids()
            self._known = set()
            return
        if not self._known:
            self._known = current
            return
        for path in current - self._known:
            try:
                self._on_access(Path(path))
            except Exception:  # noqa: BLE001 - a bad callback must not kill the watch
                pass
        self._known = current
