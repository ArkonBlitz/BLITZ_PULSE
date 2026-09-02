"""YouTube's play button must never reach the screen.

Reported 2026-09-02: "映像切り替わった時にYouTubeの再生ボタンが出る".

A cued YouTube player draws the poster frame with the large play overlay, and no
player parameter removes it — ``controls: 0`` only takes away the control bar,
and the overlay is not a control. It is simply what that layer looks like until
playback starts.

The switch used to fade the layer in and call ``playVideo()`` in the same tick,
so the poster was on screen for however long starting took. Waiting for the
player to report PLAYING before raising the opacity keeps it out of sight, and
costs nothing visible: the layer is already cued and buffered by then, and the
outgoing video carries the picture in the meantime — which is what a crossfade
is for.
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


class WaitingForPlaybackTests(unittest.TestCase):
    def test_the_player_reports_when_it_starts(self):
        script = _script()
        self.assertIn("e.data === YT.PlayerState.PLAYING", script)
        self.assertIn("entry.isPlaying = true;", script)

    def test_the_switch_waits_before_raising_the_opacity(self):
        body = _activate()
        wait = body.index("await untilPlaying(entry);")
        show = body.index('classList.add("active")')
        self.assertLess(wait, show, "the layer must not be visible while cued")

    def test_playback_is_asked_for_before_the_wait(self):
        # Waiting without calling playVideo() would simply hang until the cap.
        body = _activate()
        self.assertLess(
            body.index("entry.player.playVideo()"), body.index("await untilPlaying(entry);")
        )

    def test_a_broken_embed_still_gives_up_and_shows_something(self):
        script = _script()
        self.assertIn("const PLAY_START_TIMEOUT_MS", script)
        wait = script[script.index("function untilPlaying(") : script.index("async function activate(")]
        self.assertIn("setTimeout(finish, PLAY_START_TIMEOUT_MS);", wait)

    def test_a_local_video_does_not_wait(self):
        # It draws no controls of its own, so there is nothing to hide, and a
        # local file should switch as fast as it always did.
        script = _script()
        wait = script[script.index("function untilPlaying(") : script.index("async function activate(")]
        self.assertIn("if (!entry.player) return Promise.resolve();", wait)

    def test_a_player_that_is_already_running_is_not_waited_on(self):
        script = _script()
        wait = script[script.index("function untilPlaying(") : script.index("async function activate(")]
        self.assertIn("entry.isPlaying", wait)

    def test_the_layer_settles_before_it_is_shown(self):
        """PLAYING fires as playback begins, not once YouTube has finished
        drawing over it. Reported still visible after the first fix."""
        script = _script()
        self.assertIn("const PLAY_SETTLE_MS", script)
        wait = script[script.index("function untilPlaying(") : script.index("async function activate(")]
        self.assertIn("setTimeout(resolve, PLAY_SETTLE_MS)", wait)
        self.assertIn("sleep(PLAY_SETTLE_MS)", wait)


class NothingMayReachThePlayerTests(unittest.TestCase):
    """The overlay YouTube draws on pointer movement — pause, scrubber, title.

    ``controls: 0`` takes away the bar, not the player's response to being
    pointed at, and no player parameter covers this. Reported 2026-09-02 as the
    UI still appearing on a switch: an OBS browser source with Interact open, a
    preview window in Chrome, or a stray touch all put it on air. This page is
    never operated by hand, so nothing needs to reach the player at all.
    """

    def _html(self) -> str:
        return (ROOT / "server" / "web" / "static" / "output.html").read_text(encoding="utf-8")

    def test_the_layer_takes_no_pointer_events(self):
        layer = self._html()
        block = layer[layer.index(".layer {") : layer.index(".layer.active")]
        self.assertIn("pointer-events: none;", block)

    def test_the_embed_asks_for_no_chrome_of_its_own(self):
        script = _script()
        vars_block = script[script.index("playerVars: {") : script.index("events: {")]
        for wanted in ("controls: 0", "disablekb: 1", "fs: 0", "iv_load_policy: 3", "rel: 0"):
            self.assertIn(wanted, vars_block)

    def test_the_layer_is_still_protected_from_eviction_during_the_wait(self):
        """The wait is another window for the race the `activating` set exists for.

        Deleting the key from it before waiting would let a preload arriving in
        that window destroy the very layer about to be faded in.
        """
        body = _activate()
        self.assertLess(
            body.index("await untilPlaying(entry);"), body.index("activating.delete(key);")
        )

    def test_a_layer_lost_during_the_wait_is_not_faded_in(self):
        body = _activate()
        self.assertIn("if (prepared.get(key) !== entry) {", body)


if __name__ == "__main__":
    unittest.main()
