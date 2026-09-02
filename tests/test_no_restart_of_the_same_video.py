"""A video already on screen must not be restarted from the beginning.

Reported 2026-09-02: "一回再生されたYouTube動画が最初から数秒たつと頭出しされる" —
a YouTube video that has played once jumps back to the start a few seconds in.

The output page's own reports name the moment exactly. The same film, switched
to twice, fifteen seconds apart:

    22:25:01.779  Master Changed: fripSide - only my railgun
    22:25:01.782  [OBS] switched to youtube "…only my railgun" in 0ms
    22:25:12.818  Candidate Track: fripSide - only my railgun     ← History, late
    22:25:15.882  Track Confirmed: fripSide - only my railgun
    22:25:15.885  Player B Loading (auto): fripSide - only my railgun
    22:25:16.319  [OBS] switched to youtube "…only my railgun" in 433ms

The first is 0ms because the layer was prepared; the second takes 433ms because
it built a new YouTube player — which starts at zero. That happened on every
song: 22:26:32/22:26:51 and 22:28:05/22:28:22 are the same pattern.

Two independent faults, one on each side of the WebSocket.

**Server.** ``on_detected_track`` is supposed to stop identity moving the
picture while deck link drives, but it tested only ``master_control_expected``
— set from the compatibility flag on a bridge snapshot, and observed False while
MASTER was plainly working. ``deck_link_is_driving``, which guards the bridge's
own events, also accepts ``provider == "direct_memory"``; this needed the same.

**Client.** Even with that shut, the layer was compared by the key the switch
arrived under. The deck pipeline keys a track ``artist|title``; ``apply_source``
sends no key at all, so ``keyOf`` falls back to the video id. Same film, two
names, and "already showing" never matched — so the layer was rebuilt and the
video restarted. Two tracks mapped to one video reproduce it without any of the
above.
"""

from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _script() -> str:
    return (ROOT / "server" / "web" / "static" / "output.js").read_text(encoding="utf-8")


def _activate() -> str:
    script = _script()
    return script[script.index("async function activate(") : script.index("function stopAll(")]


def _main() -> str:
    return (ROOT / "server" / "main.py").read_text(encoding="utf-8")


class TheClientComparesTheFilmNotTheName(unittest.TestCase):
    def test_the_layer_on_screen_is_what_gets_compared(self):
        body = _activate()
        # Read from activeKey, not from the incoming key: the whole failure is
        # that the incoming key is a different name for the same film.
        self.assertIn("const showing = activeKey ? prepared.get(activeKey) : null;", body)
        self.assertIn("showing.srcId === sourceId(source)", body)

    def test_the_match_is_tested_before_anything_is_rebuilt(self):
        body = _activate()
        match = body.index("showing.srcId === sourceId(source)")
        build = body.index("entry = await prepare(key, source);")
        self.assertLess(match, build, "the rebuild must be unreachable for the same film")

    def test_the_same_film_under_a_new_name_is_not_compared_by_key_first(self):
        # The old code only looked at srcId inside `if (key === activeKey)`, so
        # a switch under a different key skipped the check entirely.
        body = _activate()
        match = body.index("showing.srcId === sourceId(source)")
        key_test = body.index("if (key === activeKey) {")
        self.assertLess(match, key_test)

    def test_the_running_layer_adopts_the_new_name(self):
        # Otherwise the next switch away from it cannot find it, and the layer
        # is orphaned on screen under a key nobody refers to.
        body = _activate()
        self.assertIn("prepared.set(key, showing);", body)
        self.assertIn("activeKey = key;", body)

    def test_adopting_a_name_does_not_leak_a_layer_already_under_it(self):
        # A deck may have preloaded this very track under the incoming key.
        body = _activate()
        adopt = body[body.index("if (key !== activeKey) {") :]
        self.assertIn("if (prepared.has(key)) destroyEntry(key);", adopt)

    def test_a_genuinely_different_video_still_replaces_the_picture(self):
        # Registering a mapping for the song on screen must still take effect.
        body = _activate()
        self.assertIn("retireActive();", body)
        self.assertIn("entry = await prepare(key, source);", body)

    def test_the_script_url_carries_a_fresh_version(self):
        html = (ROOT / "server" / "web" / "static" / "output.html").read_text(encoding="utf-8")
        self.assertIn("output.js?v=20260902-6", html)


class TheServerStopsTheLatePathAtAll(unittest.TestCase):
    def test_the_guard_matches_the_one_the_bridge_events_use(self):
        source = _main()
        body = source[source.index("async def on_detected_track") : source.index("# --- Fallback pipeline")]
        self.assertIn('bridge_client.provider == "direct_memory"', body)
        self.assertIn("bridge_client.master_control_expected", body)

    def test_the_compatibility_flag_alone_is_no_longer_the_test(self):
        # It was False at 22:25:15 while MASTER was working, which is what let
        # History republish the song already on screen.
        source = _main()
        body = source[source.index("async def on_detected_track") : source.index("# --- Fallback pipeline")]
        guard = body[body.index("if bridge_client is not None") : body.index("await deck_manager.on_identity_track")]
        self.assertIn("or", guard, "one condition is not enough")

    def test_without_any_deck_link_identity_still_drives_the_video(self):
        source = _main()
        body = source[source.index("async def on_detected_track") : source.index("# --- Fallback pipeline")]
        self.assertIn("await on_track_change(track)", body)

    def test_the_bridge_event_path_keeps_its_own_test(self):
        source = _main()
        body = source[source.index("def deck_link_is_driving") : source.index("async def on_invalidated")]
        self.assertIn('event.get("provider") == "direct_memory"', body)


if __name__ == "__main__":
    unittest.main()
