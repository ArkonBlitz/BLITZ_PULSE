"""Notice a track being loaded by watching its last-access time directly.

``ReadDirectoryChangesW`` cannot be trusted for this. NTFS keeps the last access
time in memory and defers writing it to disk for up to an hour, and the change
notification follows the disk write — so opening a file that was touched
recently produces no notification at all.

Measured on 2026-08-31: a file opened, then opened again 337 seconds later. The
first open was reported within 60ms. The second was never reported, while
``stat`` already showed the newer timestamp. In a DJ set the tracks most likely
to be loaded again are precisely the ones played in the last hour, so the
notifier went quiet exactly where it mattered — which is what made track
detection look intermittent all evening.

``stat`` reads the in-memory value and is therefore current. A full pass over
this library's 8,713 files costs 134ms once the directory cache is warm, so the
question can simply be asked once a second rather than waited on.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

# One pass costs about 134ms for 8,700 files, so a second between passes leaves
# the thread idle most of the time while keeping detection within one second.
POLL_SECONDS = 1.0


class AccessTimePoller:
    """Calls ``on_access(path)`` when a watched file's access time moves."""

    description = "ライブラリの最終アクセス時刻 (1秒間隔)"

    def __init__(
        self,
        paths: Iterable[str],
        on_access: Callable[[Path], None],
        *,
        interval: float = POLL_SECONDS,
    ):
        self._paths = list(paths)
        self._on_access = on_access
        self._interval = max(0.2, interval)
        self._seen: dict[str, int] = {}
        # Whether each file's access time moved on the previous pass. Sustained
        # movement is playback; a load is the pass where it starts.
        self._moving: dict[str, bool] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if not self._paths:
            raise OSError("no library paths to watch")
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=self._interval + 2.0)
            self._thread = None

    def _run(self) -> None:
        # The first pass is the baseline: what is already open is not a load
        # that just happened, and reporting it would fill the decks with
        # whatever the DJ last touched.
        self._scan(report=False)
        while not self._stop.is_set():
            self._stop.wait(self._interval)
            if self._stop.is_set():
                return
            self._scan(report=True)

    def _scan(self, *, report: bool) -> None:
        for path in self._paths:
            try:
                accessed = os.stat(path).st_atime_ns
            except OSError:
                continue
            known = path in self._seen
            moved = known and self._seen[path] != accessed
            was_moving = self._moving.get(path, False)
            self._seen[path] = accessed
            self._moving[path] = moved
            # The rising edge only. A track being *played* is read continuously,
            # so its access time moves on every pass — reporting each one turned
            # one playing deck into a load every few seconds, which churned the
            # decks and even put the playing track onto the other deck as well.
            # A load is the moment reading starts, after a pass of quiet.
            #
            # A path seen for the first time mid-run is new to the library, not
            # newly opened, so it needs a baseline before it can have an edge.
            if report and moved and not was_moving:
                try:
                    self._on_access(Path(path))
                except Exception:  # noqa: BLE001 - a bad callback must not kill the watch
                    pass
