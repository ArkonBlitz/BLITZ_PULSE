"""Mixing the video along with the music.

Asked for 2026-09-02: "曲のつなぎで映像切り替わる時に映像もミックスできるように".

The dissolve already existed and is adjustable live from the admin page; what it
could not do was last as long as a blend, because the API clamped it to four
seconds and the slider stopped there too. A DJ's transition runs longer than
that, so the video was always finished well before the music was.

What this cannot become is a fade that follows the actual crossfader. Reading
channel-fader state off an internally-mixed HID controller has no reliable free
route (ARCHITECTURE.md 1.1), and deck playback is not a substitute for it — a
deck advances its position while it is being beatmatched in headphones, minutes
before it is brought in. So the dissolve stays anchored to the MASTER change,
which is a deliberate action the DJ takes at a moment of their choosing.
"""

from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class CeilingTests(unittest.TestCase):
    def _routes(self) -> str:
        return (ROOT / "server" / "web" / "routes_admin.py").read_text(encoding="utf-8")

    def test_the_api_allows_a_blend_length_dissolve(self):
        self.assertIn("min(10000, body.ms)", self._routes())

    def test_the_api_still_refuses_a_negative_or_absurd_value(self):
        routes = self._routes()
        self.assertIn("max(0, min(10000, body.ms))", routes)

    def test_the_slider_reaches_the_same_ceiling(self):
        html = (ROOT / "server" / "web" / "static" / "admin.html").read_text(encoding="utf-8")
        self.assertIn('id="crossfade" min="0" max="10000"', html)

    def test_the_setting_still_persists_and_is_pushed_live(self):
        # A value the DJ has to set again after every restart is not a setting,
        # and one that needs an OBS reload cannot be tried against a real mix.
        routes = self._routes()
        block = routes[routes.index("@router.post(\"/api/crossfade\")") : routes.index("class SelectRequest")]
        self.assertIn('persist_scalar("video", "crossfade_ms", ms)', block)
        self.assertIn('{"type": "config", "crossfade_ms": ms}', block)

    def test_the_page_explains_what_the_number_does(self):
        # "映像の切替時間" alone does not say that a long value is how the video
        # gets mixed, nor that the dissolve starts at the MASTER press.
        html = (ROOT / "server" / "web" / "static" / "admin.html").read_text(encoding="utf-8")
        block = html[html.index('id="video-mix-card"') : html.index('id="crossfade"')]
        self.assertIn("ミックス", block)
        self.assertIn("MASTER", block)

    def test_the_output_page_applies_whatever_it_is_told(self):
        # No ceiling of its own, or the two would disagree.
        script = (ROOT / "server" / "web" / "static" / "output.js").read_text(encoding="utf-8")
        self.assertIn("const fade = fadeMs == null ? defaultFadeMs : fadeMs;", script)
        self.assertIn("entry.container.style.transitionDuration = `${fade}ms`;", script)

    def test_the_outgoing_layer_outlives_the_whole_dissolve(self):
        # Destroying it on a fixed timer would cut a long mix short.
        script = (ROOT / "server" / "web" / "static" / "output.js").read_text(encoding="utf-8")
        self.assertIn("setTimeout(() => destroyEntry(oldKey), fade + 300);", script)


if __name__ == "__main__":
    unittest.main()
