"""Watch a directory tree for file *access*, using the Windows change notifier.

Why this exists: rekordbox opens an audio file when a track is loaded, and NTFS
stamps that as the file's last access time. That is identity at load time, which
seven routes through the process's own memory and database could not provide —
the library cache knows names, the audio engine knows decks, and nothing joins
them. The file system sits outside that split.

It also stays outside the clean-room constraints entirely. No process is opened,
so none of the READ ONLY rules apply, and a rekordbox update cannot move an
offset that is not being used.

``ReadDirectoryChangesW`` is used rather than polling: the library here is 8,656
files, and stat-ing all of them on a timer would be both slow and pointless when
the kernel will push the change instead.

Windows only — ``ctypes.wintypes`` cannot even be imported elsewhere. Import it
through :mod:`bridge.load_watch`, which picks the right watcher per platform;
the macOS one lives in :mod:`bridge.mac_open_files`.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
from collections.abc import Callable
from pathlib import Path

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

FILE_LIST_DIRECTORY = 0x0001
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
FILE_SHARE_DELETE = 0x00000004
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_NOTIFY_CHANGE_LAST_ACCESS = 0x00000020
INVALID_HANDLE_VALUE = wt.HANDLE(-1).value
BUFFER_BYTES = 64 * 1024

_kernel32.CreateFileW.restype = wt.HANDLE
_kernel32.CreateFileW.argtypes = [
    wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE
]
_kernel32.ReadDirectoryChangesW.restype = wt.BOOL
_kernel32.ReadDirectoryChangesW.argtypes = [
    wt.HANDLE, ctypes.c_void_p, wt.DWORD, wt.BOOL, wt.DWORD,
    ctypes.POINTER(wt.DWORD), ctypes.c_void_p, ctypes.c_void_p,
]
_kernel32.CancelIoEx.restype = wt.BOOL
_kernel32.CancelIoEx.argtypes = [wt.HANDLE, ctypes.c_void_p]


def _parse(buffer: ctypes.Array, length: int) -> list[str]:
    """Pull the relative paths out of a FILE_NOTIFY_INFORMATION chain."""
    names: list[str] = []
    offset = 0
    while offset < length:
        base = offset
        next_offset = int.from_bytes(buffer[base : base + 4], "little")
        name_length = int.from_bytes(buffer[base + 8 : base + 12], "little")
        raw = bytes(buffer[base + 12 : base + 12 + name_length])
        try:
            names.append(raw.decode("utf-16-le"))
        except UnicodeDecodeError:
            pass
        if not next_offset:
            break
        offset = base + next_offset
    return names


class FileAccessWatcher:
    """Calls ``on_access(full_path)`` for every file touched under ``root``."""

    def __init__(self, root: Path, on_access: Callable[[Path], None]):
        self._root = Path(root)
        self.description = str(self._root)
        self._on_access = on_access
        self._handle: int | None = None
        self._thread: threading.Thread | None = None
        self._running = False

    def start(self) -> None:
        handle = _kernel32.CreateFileW(
            str(self._root),
            FILE_LIST_DIRECTORY,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS,
            None,
        )
        if not handle or handle == INVALID_HANDLE_VALUE:
            raise OSError(ctypes.get_last_error(), f"cannot watch {self._root}")
        self._handle = handle
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._handle:
            # Unblocks the pending ReadDirectoryChangesW so the thread can exit.
            _kernel32.CancelIoEx(self._handle, None)
            _kernel32.CloseHandle(self._handle)
            self._handle = None
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _run(self) -> None:
        buffer = ctypes.create_string_buffer(BUFFER_BYTES)
        returned = wt.DWORD(0)
        while self._running:
            ok = _kernel32.ReadDirectoryChangesW(
                self._handle,
                buffer,
                BUFFER_BYTES,
                True,
                FILE_NOTIFY_CHANGE_LAST_ACCESS,
                ctypes.byref(returned),
                None,
                None,
            )
            if not ok or not self._running:
                return
            for name in _parse(buffer, returned.value):
                try:
                    self._on_access(self._root / name)
                except Exception:  # noqa: BLE001 - a bad callback must not kill the watch
                    pass
