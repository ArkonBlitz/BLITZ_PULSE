"""Pick the way this operating system can see a track being loaded.

Both platforms answer the same question — *which audio file did rekordbox just
open?* — but neither answer ports. Windows is told by the kernel through
``ReadDirectoryChangesW``; macOS has no access notification at all, so it polls
the process's open-file table with ``lsof`` instead.

The difference leaks into the arguments, too. The Windows watcher is per
directory, so it needs to know where the library lives. The macOS watcher
follows the *process*, so it does not — the roots are accepted and ignored
there rather than being made into a second concept.

Neither route opens rekordbox as a process or reads its memory, so on both
platforms this sits entirely outside the clean-room rules.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol


class LoadWatcher(Protocol):
    """What a platform watcher has to offer the provider."""

    description: str

    def start(self) -> None: ...

    def stop(self) -> None: ...


def platform_supported() -> bool:
    return sys.platform in ("win32", "darwin")


def needs_roots() -> bool:
    """Whether this platform's watcher has to be told where the library lives."""
    return sys.platform == "win32"


def create_load_watchers(
    roots: Sequence[Path],
    on_access: Callable[[Path], None],
    paths: Sequence[str] = (),
) -> list[LoadWatcher]:
    """Unstarted watchers that will report every file rekordbox opens."""
    if sys.platform == "win32":
        from bridge.access_poll import AccessTimePoller
        from bridge.file_watch import FileAccessWatcher

        # Both, because neither is enough on its own. The notifier reports a
        # cold file within milliseconds but goes silent for one opened in the
        # last hour, since NTFS defers the disk write its notification follows —
        # and a track played earlier in the set is exactly the case that
        # matters. The poller sees every open within a second because stat reads
        # the in-memory timestamp, but costs a pass over the library to do it.
        # The provider ignores a repeat of the same file, so the overlap is free.
        watchers: list[LoadWatcher] = [
            FileAccessWatcher(Path(root), on_access) for root in roots
        ]
        if paths:
            watchers.append(AccessTimePoller(paths, on_access))
        return watchers
    if sys.platform == "darwin":
        from bridge.mac_open_files import OpenFileWatcher

        # One watcher regardless of the library layout: it asks rekordbox what
        # it has open, so there is nothing to point at a directory.
        return [OpenFileWatcher(on_access)]
    return []
