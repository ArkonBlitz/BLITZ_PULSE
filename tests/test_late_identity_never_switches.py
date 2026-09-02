"""A late name must not put its video back on screen.

Reported after a long set on 2026-09-02: the video of a track nobody had loaded
kept appearing. The log shows exactly what happened.

    07:09:41.398  [MASTER] 1 -> 2
    07:09:41.401  Master Changed: 藍月なくる - クオリアの輪郭
    07:09:41.403  [Chrome] switched to local "…クオリアの輪郭.mp4"
    07:09:46.401  Track Confirmed: fripSide - Hesitation Snow      ← History, 20s late
    07:09:46.404  Player B Loading (auto): fripSide - Hesitation Snow
    07:09:46.886  [Chrome] switched to youtube "…Hesitation Snow"  ← the old song, back

History records a *play*, about six seconds after it starts, and confirmation
adds a couple more. Under deck link one of those frequently names a track the DJ
has already mixed out of. Every bridge event path was guarded against acting on
identity alone; the detection manager was not, because it calls its callback
directly.
"""

from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _main_source() -> str:
    return (ROOT / "server" / "main.py").read_text(encoding="utf-8")


class DetectionManagerIsGuarded(unittest.TestCase):
    def test_the_detector_no_longer_calls_on_track_change_directly(self):
        source = _main_source()
        start = source.index("detection_manager = DetectionManager(")
        wiring = source[start : start + 400]
        self.assertIn("on_detected_track", wiring)
        self.assertNotIn("        on_track_change,\n", wiring)

    def test_the_guard_uses_the_same_condition_as_the_bridge_paths(self):
        source = _main_source()
        start = source.index("async def on_detected_track")
        body = source[start : source.index("# --- Fallback pipeline", start)]
        self.assertIn("bridge_client.master_control_expected", body)

    def test_a_late_name_prepares_a_deck_instead_of_switching(self):
        source = _main_source()
        start = source.index("async def on_detected_track")
        body = source[start : source.index("# --- Fallback pipeline", start)]
        self.assertIn("deck_manager.on_identity_track", body)
        # And it must stop there: falling through would switch anyway.
        self.assertIn("return", body[: body.index("await on_track_change(track)")])

    def test_without_deck_link_it_still_drives_the_video(self):
        # macOS, no admin rights, an unvalidated rekordbox version: there is no
        # other signal, and this path has to keep working as it always did.
        source = _main_source()
        start = source.index("async def on_detected_track")
        body = source[start : source.index("# --- Fallback pipeline", start)]
        self.assertIn("await on_track_change(track)", body)

    def test_the_manual_override_still_reaches_on_track_change(self):
        # The admin "曲の誤検出を修正" control is a deliberate human decision and
        # must not be filtered by the deck-link guard.
        source = _main_source()
        self.assertIn("on_track_change=on_track_change", source)


if __name__ == "__main__":
    unittest.main()
