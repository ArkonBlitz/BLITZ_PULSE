"""DDJ-FLX4 channel faders, MIDI input only, shared by local viewers."""
from __future__ import annotations

import ctypes as c
import sys
import time


class FaderInput:
    def __init__(self):
        self.levels = [None, None]
        self._handle = c.c_void_p()
        self._callback = None
        self._next_check = 0.0
        self._device = None
        self.users = 0
        self.status = "offline"
        self._api = c.WinDLL("winmm") if sys.platform == "win32" else None

    def _message(self, handle, message, user, data, stamp):
        # FLX4 sends coarse CC19 followed by fine CC51. Coarse resolution
        # suffices for compositing and avoids combining unrelated samples.
        if message == 0x3C3 and data & 255 in (0xB0, 0xB1) and (data >> 8) & 255 == 19:
            self.levels[data & 1] = (data >> 16) & 127

    def _find(self):
        # MIDIINCAPSW: two WORDs, a DWORD, WCHAR[32], a DWORD.
        caps = c.create_string_buffer(76)
        for index in range(self._api.midiInGetNumDevs()):
            if self._api.midiInGetDevCapsW(c.c_size_t(index), caps, len(caps)) == 0:
                name = c.wstring_at(c.addressof(caps) + 8, 32).split("\0")[0]
                if "DDJ-FLX4" in name.upper():
                    return index
        return None

    def poll(self):
        now = time.monotonic()
        if self._api is None or now < self._next_check:
            return
        self._next_check = now + 1
        index = self._find()
        if index == self._device and self._handle.value:
            return
        self.close()
        if index is None:
            return
        callback = c.WINFUNCTYPE(None, c.c_void_p, c.c_uint, c.c_size_t, c.c_size_t, c.c_size_t)
        self._callback = callback(self._message)
        if self._api.midiInOpen(c.byref(self._handle), index, self._callback, 0, 0x30000):
            self._handle = c.c_void_p()
            self.status = "busy"
            return
        if self._api.midiInStart(self._handle):
            self.close()
            self.status = "busy"
            return
        self._device = index
        self.status = "connected"

    def close(self):
        if self._handle.value:
            self._api.midiInStop(self._handle)
            self._api.midiInClose(self._handle)
        self._handle = c.c_void_p()
        self._callback = None
        self._device = None
        self.levels = [None, None]
        self.status = "offline"
