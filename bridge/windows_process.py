from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
from dataclasses import dataclass
from pathlib import Path


PROCESS_VM_READ = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002
MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000
MEM_MAPPED = 0x40000
MEM_IMAGE = 0x1000000
PAGE_NOACCESS = 0x01
PAGE_READONLY = 0x02
PAGE_READWRITE = 0x04
PAGE_WRITECOPY = 0x08
PAGE_EXECUTE_READ = 0x20
PAGE_EXECUTE_READWRITE = 0x40
PAGE_EXECUTE_WRITECOPY = 0x80
PAGE_GUARD = 0x100

_WRITABLE_PROTECT = (
    PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY
)

# x64 user-mode address ceiling; nothing above this is ever queried.
USER_ADDRESS_LIMIT = 0x7FFFFFFFFFFF

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD),
        ("PartitionId", wt.WORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
    ]


@dataclass(frozen=True)
class MemoryRegion:
    base: int
    size: int
    protect: int
    kind: int

    @property
    def end(self) -> int:
        return self.base + self.size

    @property
    def is_private(self) -> bool:
        return self.kind == MEM_PRIVATE

    @property
    def is_writable(self) -> bool:
        return bool(self.protect & _WRITABLE_PROTECT)

    @property
    def is_heap_candidate(self) -> bool:
        """Private, writable committed memory: where an application keeps live state."""
        return self.is_private and self.is_writable

    def kind_name(self) -> str:
        return {
            MEM_PRIVATE: "private",
            MEM_MAPPED: "mapped",
            MEM_IMAGE: "image",
        }.get(self.kind, f"0x{self.kind:X}")

    def as_dict(self) -> dict:
        """Region attributes only. Never carries memory content."""
        return {
            "base": f"0x{self.base:X}",
            "size": self.size,
            "protect": f"0x{self.protect:X}",
            "type": self.kind_name(),
            "heap_candidate": self.is_heap_candidate,
        }


_kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.OpenProcess.restype = wt.HANDLE
_kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel32.ReadProcessMemory.restype = wt.BOOL
_kernel32.ReadProcessMemory.argtypes = [
    wt.HANDLE,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
_kernel32.VirtualQueryEx.restype = ctypes.c_size_t
_kernel32.VirtualQueryEx.argtypes = [
    wt.HANDLE,
    ctypes.c_void_p,
    ctypes.POINTER(MEMORY_BASIC_INFORMATION),
    ctypes.c_size_t,
]
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wt.HANDLE,
    wt.DWORD,
    wt.LPWSTR,
    ctypes.POINTER(wt.DWORD),
]


def _win_error(action: str) -> OSError:
    return OSError(ctypes.get_last_error(), action)


def product_version(path: Path) -> str | None:
    """Read the numeric product version from the EXE's VS_FIXEDFILEINFO on disk."""
    api = ctypes.WinDLL("version")
    size = api.GetFileVersionInfoSizeW(str(path), None)
    if size <= 0:
        return None
    data = ctypes.create_string_buffer(size)
    if not api.GetFileVersionInfoW(str(path), 0, size, data):
        return None
    info = ctypes.POINTER(wt.DWORD)()
    length = wt.UINT()
    if not api.VerQueryValueW(data, "\\", ctypes.byref(info), ctypes.byref(length)):
        return None
    if length.value < 24 or info[0] != 0xFEEF04BD:
        return None
    return f"{info[4] >> 16}.{info[4] & 0xffff}.{info[5] >> 16}"


def running_version() -> str | None:
    try:
        with ReadOnlyWindowsProcess("rekordbox.exe", query_only=True) as process:
            return product_version(process.image_path())
    except OSError:
        return None


def find_process_id(executable_name: str) -> int:
    snapshot = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == wt.HANDLE(-1).value:
        raise _win_error("CreateToolhelp32Snapshot failed")
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.casefold() == executable_name.casefold():
                return int(entry.th32ProcessID)
            ok = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snapshot)
    raise OSError(f"{executable_name} is not running")


class ReadOnlyWindowsProcess:
    """Generic Windows READ ONLY process access; it never requests write/operation rights."""

    def __init__(self, executable_name: str, *, query_only: bool = False):
        self.executable_name = executable_name
        self.pid = find_process_id(executable_name)
        self._handle = _kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION | (0 if query_only else PROCESS_VM_READ),
            False,
            self.pid,
        )
        if not self._handle:
            raise _win_error("OpenProcess READ ONLY failed")

    def close(self) -> None:
        if self._handle:
            _kernel32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self) -> "ReadOnlyWindowsProcess":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def image_path(self) -> Path:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wt.DWORD(len(buffer))
        if not _kernel32.QueryFullProcessImageNameW(
            self._handle, 0, buffer, ctypes.byref(size)
        ):
            raise _win_error("QueryFullProcessImageNameW failed")
        return Path(buffer.value)

    def readable_regions(self, *, start_address: int = 0, max_address: int = USER_ADDRESS_LIMIT):
        address = max(0, start_address)
        ceiling = min(max_address, USER_ADDRESS_LIMIT)
        info = MEMORY_BASIC_INFORMATION()
        while address < ceiling and _kernel32.VirtualQueryEx(
            self._handle,
            ctypes.c_void_p(address),
            ctypes.byref(info),
            ctypes.sizeof(info),
        ):
            base = int(info.BaseAddress or 0)
            size = int(info.RegionSize)
            if (
                info.State == MEM_COMMIT
                and not (info.Protect & PAGE_GUARD)
                and not (info.Protect & PAGE_NOACCESS)
            ):
                yield MemoryRegion(base, size, int(info.Protect), int(info.Type))
            next_address = base + size
            if next_address <= address:
                break
            address = next_address

    def read(self, address: int, size: int) -> bytes:
        buffer = ctypes.create_string_buffer(size)
        bytes_read = ctypes.c_size_t()
        ok = _kernel32.ReadProcessMemory(
            self._handle,
            ctypes.c_void_p(address),
            buffer,
            size,
            ctypes.byref(bytes_read),
        )
        if not ok and not bytes_read.value:
            raise _win_error(f"ReadProcessMemory failed at 0x{address:X}")
        return buffer.raw[: bytes_read.value]
