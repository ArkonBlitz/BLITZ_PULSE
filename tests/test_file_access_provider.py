from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bridge.core import event_engine as module_engine
from bridge.core.event_bus import EventBus
from bridge.core.event_engine import EventEngine
from bridge.providers import file_access as module
from bridge.providers.file_access import FileAccessProvider, path_key

# The provider indexes paths the way the running platform writes them, so the
# fixtures have to follow suit rather than hard-coding one platform's shape.
if sys.platform == "win32":
    LIBRARY = r"D:\Library\Music"
    SEPARATOR = "\\"
else:
    LIBRARY = "/Users/dj/Music"
    SEPARATOR = "/"

EXPECTED_ROOT = str(Path(LIBRARY.casefold()))


def under(*parts: str) -> str:
    return SEPARATOR.join((LIBRARY, *parts))


TRACK = under("Artist", "Album", "1-01 Song.m4a")


class RecordingSink:
    def __init__(self):
        self.tracks: list[tuple[str, str]] = []
        self.sources: list[str] = []
        self.connected: list[tuple[str, bool]] = []
        self.packets = 0

    async def observe_provider_packet(self, provider, *, received_timestamp=None):
        self.packets += 1

    async def observe_history_track(
        self, artist, title, *, source="history", source_timestamp=None, received_timestamp=None
    ):
        self.tracks.append((artist, title))
        self.sources.append(source)

    async def set_provider_connected(self, provider, connected, *, degraded=False, received_timestamp=None, version=None):
        self.connected.append((provider, connected))


class PathKeyTests(unittest.TestCase):
    """One key per file, however the database happens to spell the path."""

    def test_case_does_not_change_the_key(self):
        # Both Windows and macOS volumes are case-insensitive by default.
        self.assertEqual(path_key(TRACK.upper()), path_key(TRACK.lower()))

    def test_a_file_url_matches_the_plain_path(self):
        # Some rekordbox builds store FolderPath as a URL; the watcher always
        # reports a plain path, so the two have to land on the same key.
        self.assertEqual(
            path_key("file://localhost/Users/dj/Music/a.mp3"),
            path_key("/Users/dj/Music/a.mp3"),
        )

    def test_percent_escapes_are_decoded(self):
        self.assertEqual(
            path_key("file://localhost/Users/dj/Music/a%20b.mp3"),
            path_key("/Users/dj/Music/a b.mp3"),
        )


class LoadDetectionTests(unittest.IsolatedAsyncioTestCase):
    def _provider(self, sink):
        provider = FileAccessProvider(sink, SimpleNamespace())
        provider._loop = asyncio.get_running_loop()
        provider._by_path = {path_key(TRACK): ("Artist", "Song")}
        return provider

    async def test_opening_a_library_file_publishes_its_track(self):
        sink = RecordingSink()
        provider = self._provider(sink)
        provider._on_access(Path(TRACK))
        await asyncio.sleep(0.02)
        self.assertEqual(sink.tracks, [("Artist", "Song")])
        # Marked as a load, so the engine gives it to the deck that reset rather
        # than to whichever deck happens to be playing.
        self.assertEqual(sink.sources, ["load"])

    async def test_one_open_reported_twice_publishes_once(self):
        sink = RecordingSink()
        provider = self._provider(sink)
        provider._on_access(Path(TRACK))
        provider._on_access(Path(TRACK))
        await asyncio.sleep(0.02)
        self.assertEqual(len(sink.tracks), 1)

    async def test_a_file_outside_the_library_is_ignored(self):
        sink = RecordingSink()
        provider = self._provider(sink)
        provider._on_access(Path(under("Other", "unknown.m4a")))
        await asyncio.sleep(0.02)
        self.assertEqual(sink.tracks, [])

    async def test_artwork_and_databases_are_ignored(self):
        # macOS reports every file rekordbox holds open, its own databases and
        # artwork included, so rejecting those carries real weight there.
        sink = RecordingSink()
        provider = self._provider(sink)
        for name in ("cover.jpg", "master.db", "analysis.xml"):
            path = under("a", name)
            provider._by_path[path_key(path)] = ("a", "b")
            provider._on_access(Path(path))
        await asyncio.sleep(0.02)
        self.assertEqual(sink.tracks, [])

    async def test_a_video_track_is_a_track(self):
        """Reported 2026-09-02: 再生中 showed it, the Deck card stayed empty.

        rekordbox plays video, and ``E:/AutoVJ/assets/fallback.mp4`` was in this
        DJ's library. History named it, so it reached 再生中; the load that would
        have attributed it to a deck was dropped for its extension, so no Deck
        ever claimed it. The old rule was an allow list of audio extensions —
        the failure was not the missing artist it first looked like.
        """
        sink = RecordingSink()
        provider = self._provider(sink)
        for name in ("clip.mp4", "clip.m4v", "clip.mov", "clip.avi", "clip.wmv"):
            path = under("v", name)
            provider._by_path[path_key(path)] = ("Unknown Artist", name)
            provider._on_access(Path(path))
        await asyncio.sleep(0.02)
        self.assertEqual(len(sink.tracks), 5)
        self.assertEqual(sink.sources, ["load"] * 5)

    async def test_an_unfamiliar_audio_format_is_a_track_too(self):
        # The point of a deny list: nobody has to remember to add these.
        sink = RecordingSink()
        provider = self._provider(sink)
        for name in ("song.opus", "song.aac", "song.wv", "song.alac"):
            path = under("u", name)
            provider._by_path[path_key(path)] = ("a", name)
            provider._on_access(Path(path))
        await asyncio.sleep(0.02)
        self.assertEqual(len(sink.tracks), 4)

    async def test_a_file_outside_the_library_is_still_ignored(self):
        # The index remains the gate; loosening the extension rule must not
        # turn every touched file into a track.
        sink = RecordingSink()
        provider = self._provider(sink)
        provider._on_access(Path(under("Other", "not-in-the-library.mp4")))
        await asyncio.sleep(0.02)
        self.assertEqual(sink.tracks, [])

    async def test_roots_are_derived_from_where_the_library_lives(self):
        sink = RecordingSink()
        provider = FileAccessProvider(sink, SimpleNamespace())
        provider._by_path = {
            path_key(under(f"a{n}", "t.m4a")): ("a", str(n))
            for n in range(module.ROOT_MIN_TRACKS + 5)
        }
        with mock.patch.object(module.Path, "is_dir", lambda self: True):
            roots = provider._derive_roots()
        self.assertEqual([str(root) for root in roots], [EXPECTED_ROOT])


class LoadAttributionTests(unittest.IsolatedAsyncioTestCase):
    """A load resets the deck position; identity arrives at the same instant."""

    async def asyncSetUp(self):
        self.bus = EventBus()
        self.engine = EventEngine(self.bus, decks=2, play_start_samples=2, settle_seconds=0.0)
        await self.engine.set_provider_connected("file_access", True, degraded=True)

    async def _name(self, title: str, source: str = module_engine.SOURCE_LOAD):
        await self.engine.observe_history_track("artist", title, source=source)
        await asyncio.sleep(0.02)

    async def test_the_deck_that_just_reset_gets_the_track(self):
        # Deck 2 was playing; deck 1 is loaded, so its position jumps back.
        for position in (30.0, 30.1, 30.2):
            await self.engine.observe_deck_position(2, position)
        for position in (55.0, 0.0):
            await self.engine.observe_deck_position(1, position)
        await self._name("loaded song")
        self.assertEqual(self.engine.decks[1].track.title, "loaded song")
        self.assertIsNone(self.engine.decks[2].track)

    async def test_identity_flows_when_only_file_access_is_connected(self):
        # History is absent entirely; direct memory would outrank it anyway.
        await self.engine.set_provider_connected("direct_memory", True, degraded=True)
        for position in (55.0, 0.0):
            await self.engine.observe_deck_position(1, position)
        await self._name("loaded song")
        self.assertEqual(self.engine.decks[1].track.title, "loaded song")

    async def _play(self, deck: int, *positions: float):
        for position in positions:
            await self.engine.observe_deck_position(deck, position)

    async def test_a_load_never_steals_the_track_off_the_playing_deck(self):
        # The observed misattribution: deck 1 is on air, the DJ loads the next
        # track onto deck 2, and the name went to deck 1 because deck 1 was the
        # only deck that had moved recently. That overwrites what is on screen.
        await self._play(1, 30.0, 30.1, 30.2)
        self.assertTrue(self.engine._deck_moving[1])
        await self._name("loaded on deck 2")
        self.assertIsNone(self.engine.decks[1].track)

    async def test_a_load_never_overwrites_a_deck_that_already_holds_a_track(self):
        # Reported: loading deck 2 overwrote deck 1. Deck 1 held a track and was
        # sitting still, deck 2 had not been seen yet, so deck 1 was the only
        # stopped deck and the "one idle deck" rule handed it the new track.
        await self._play(1, 55.0, 0.0)
        await self._name("already on deck one")
        self.assertEqual(self.engine.decks[1].track.title, "already on deck one")

        # Deck 1 stops. Deck 2 is loaded, and is still invisible.
        await self._name("loaded on deck two")
        self.assertEqual(self.engine.decks[1].track.title, "already on deck one")

        await self._play(2, 40.0, 0.0)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[2].track.title, "loaded on deck two")

    async def test_a_name_held_before_discovery_goes_to_the_deck_that_is_playing(self):
        """Observed: [ATTRIBUTE] held -> deck 1 while [MASTER] was deck 2.

        BLITZ PULSE started mid-set, so the track was named while no deck was
        visible. Discovery then made every deck appear in the same poll, in
        address order, and the held name went to whichever came first — deck 1,
        always, regardless of which deck was actually playing it.
        """
        await self._name("playing when we started")
        # Discovery completes: both decks appear at once, deck 1 first.
        await self.engine.observe_deck_position(1, 0.0)
        await self.engine.observe_deck_position(2, 61.0)
        await self.engine.observe_tempo_master(2)
        self.assertIsNone(self.engine.decks[1].track)

        # Deck 2 is the one moving, so it is the one being named.
        await self.engine.observe_deck_position(2, 61.1)
        await self.engine.observe_deck_position(2, 61.2)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[2].track.title, "playing when we started")
        self.assertIsNone(self.engine.decks[1].track)

    async def test_loading_an_empty_deck_that_jumps_forward_is_still_a_load(self):
        """Observed: both decks empty, two loads, both held and never placed.

        An empty deck rests at zero, so loading it moves the position *forward*
        to the cue point. Only backwards jumps counted as loads, so nothing was
        recorded and the tracks were attributed to no deck at all.
        """
        await self.engine.observe_deck_position(1, 0.0)
        await self.engine.observe_deck_position(1, 12.5)  # cued by the load
        await self._name("first")
        self.assertEqual(self.engine.decks[1].track.title, "first")

        await self.engine.observe_deck_position(2, 0.0)
        await self.engine.observe_deck_position(2, 31.0)
        await self._name("second")
        self.assertEqual(self.engine.decks[2].track.title, "second")
        self.assertEqual(self.engine.decks[1].track.title, "first")

    async def test_a_forward_jump_on_a_playing_deck_is_not_a_load(self):
        # Beat jump on a deck that is on air must not claim a held name.
        await self._play(1, 55.0, 0.0)
        await self._name("on air")
        await self._play(1, 0.1, 0.2, 0.3)  # it is playing
        await self._name("for somewhere else")
        await self.engine.observe_deck_position(1, 90.0)  # beat jump forward
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[1].track.title, "on air")

    async def test_loading_over_a_stopped_deck_that_jumps_forward_is_a_load(self):
        """Observed 03:31: a track loaded onto the right deck was left with no
        deck at all, while the previous one stayed on screen.

        The deck already held a track and was stopped, and the new track's cue
        point sat further in than where the old one had been left — a forward
        jump, which only counted as a load on an empty deck.
        """
        await self._play(2, 12.0, 0.0)
        await self._name("the old one")
        self.assertEqual(self.engine.decks[2].track.title, "the old one")
        self.assertFalse(self.engine._deck_moving.get(2))

        # Committing a track drops the position baseline, so the provider's next
        # poll re-establishes it before any jump can be measured. At 20Hz that
        # is 50ms; here it is the first of these two.
        await self.engine.observe_deck_position(2, 0.0)
        await self.engine.observe_deck_position(2, 48.0)  # loaded, cued further in
        await self._name("the new one")
        self.assertEqual(self.engine.decks[2].track.title, "the new one")

    async def test_history_cannot_displace_a_track_a_load_just_placed(self):
        """Observed 01:26-01:27: メグメル was loaded onto deck 1, and thirty
        seconds later an unrelated History row took the deck from it.

        Deck tracking was down for a rediscovery at the time, so History had
        only "which deck started moving about six seconds ago" to go on — a
        guess, against a load that had actually watched the file open.
        """
        await self._play(1, 55.0, 0.0)
        await self._name("loaded on one")
        self.assertEqual(self.engine.decks[1].track.title, "loaded on one")

        # Deck 1 is the only deck History would pick.
        self.engine._deck_started_at[1] = (
            time.monotonic() - module_engine.HISTORY_WRITE_DELAY_SECONDS
        )
        await self._name("something else", source=module_engine.SOURCE_HISTORY)
        self.assertEqual(self.engine.decks[1].track.title, "loaded on one")

    async def test_history_may_still_name_a_deck_no_load_has_claimed(self):
        await self._play(1, 55.0, 0.0)
        await self._name("loaded on one")
        self.engine._deck_started_at[2] = (
            time.monotonic() - module_engine.HISTORY_WRITE_DELAY_SECONDS
        )
        await self._name("played on two", source=module_engine.SOURCE_HISTORY)
        self.assertEqual(self.engine.decks[2].track.title, "played on two")
        self.assertEqual(self.engine.decks[1].track.title, "loaded on one")

    async def test_history_may_replace_a_track_history_itself_placed(self):
        # Otherwise a row from before the set would sit on a deck for ever:
        # the DJ saw a track they had already taken off still showing.
        await self._play(1, 55.0, 0.0)
        await self._name("placed by history", source=module_engine.SOURCE_HISTORY)
        self.assertEqual(self.engine.decks[1].track.title, "placed by history")
        self.engine._deck_started_at[1] = (
            time.monotonic() - module_engine.HISTORY_WRITE_DELAY_SECONDS
        )
        await self._name("the next one", source=module_engine.SOURCE_HISTORY)
        self.assertEqual(self.engine.decks[1].track.title, "the next one")

    async def test_history_still_owns_the_decks_without_load_detection(self):
        # Mac, unelevated Windows, an unsupported rekordbox: History is the only
        # source of identity there is, and must keep working as before.
        await self._play(1, 55.0, 0.0)
        await self._name("placed by history", source=module_engine.SOURCE_HISTORY)
        await self.engine.set_provider_connected("file_access", False)
        await self.engine.set_provider_connected("history", True, degraded=True)
        self.engine._deck_started_at[1] = (
            time.monotonic() - module_engine.HISTORY_WRITE_DELAY_SECONDS
        )
        await self._name("the next one", source=module_engine.SOURCE_HISTORY)
        self.assertEqual(self.engine.decks[1].track.title, "the next one")

    async def test_a_deck_playing_something_unnamed_says_so_once(self):
        # A track already on the deck when BLITZ PULSE starts had its file opened
        # before the watcher existed, so no load is ever seen and the deck stays
        # blank. Saying nothing about it reads as a fault.
        with self.assertLogs("blitzpulse.bridge.engine", level="INFO") as logs:
            await self._play(1, 10.0, 10.1, 10.2)
            await self._play(1, 10.3, 10.4)
        said = [line for line in logs.output if "never saw loaded" in line]
        self.assertEqual(len(said), 1, "said once, not on every play")

        # Naming it clears the warning, so a later start can report again.
        await self.engine.observe_deck_position(1, 0.0)
        await self._name("now we know")
        self.assertNotIn(1, self.engine._deck_unknown)

    async def test_the_same_load_reported_twice_is_not_held_a_second_time(self):
        """Observed 02:24: two watchers reported one open 2.2s apart.

        The second report found both decks occupied, so it was held — leaving a
        name in the air for twenty seconds, ready to be taken by whichever deck
        reset next. A track already sitting on a deck is not a new load.
        """
        await self._play(1, 55.0, 0.0)
        await self._name("on deck one")
        await self._play(2, 40.0, 0.0)
        await self._name("on deck two")

        await self._name("on deck two")  # the same open, reported again
        self.assertIsNone(self.engine._pending_identity, "nothing left in the air")
        self.assertEqual(self.engine.decks[1].track.title, "on deck one")
        self.assertEqual(self.engine.decks[2].track.title, "on deck two")

    async def test_master_claims_the_prepared_track_when_its_deck_is_unknown(self):
        """Load prepares the video; MASTER decides when it goes on screen.

        A load whose deck could not be worked out still had its video resolved.
        Pressing MASTER on a deck holding nothing is the DJ saying "this one",
        and the prepared track is the only candidate there is.
        """
        await self._name("prepared but homeless")
        self.assertIsNone(self.engine.decks[1].track)
        self.assertIsNotNone(self.engine._prepared_track)

        await self.engine.observe_tempo_master(2)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[2].track.title, "prepared but homeless")
        self.assertIsNone(self.engine._prepared_track, "consumed on use")

    async def test_a_prepared_track_goes_stale_rather_than_waiting_for_ever(self):
        """Observed: a track loaded, never brought in, and handed to a deck much
        later — the DJ saw a song they had passed over turn up mid-set.

        rekordbox opens audio files for reasons other than loading them, so a
        stray one can sit here indefinitely with nothing to claim it.
        """
        real_monotonic = time.monotonic
        await self._name("passed over")
        self.assertIsNotNone(self.engine._prepared_track)
        with mock.patch.object(
            module_engine.time,
            "monotonic",
            lambda: real_monotonic() + module_engine.PREPARED_TRACK_SECONDS + 1,
        ):
            await self.engine.observe_tempo_master(2)
            await asyncio.sleep(0.02)
        self.assertIsNone(self.engine.decks[2].track)
        self.assertIsNone(self.engine._prepared_track)

    async def test_a_prepared_track_is_used_once_only(self):
        # Returning MASTER to another deck must not put the same video back up.
        await self._name("used once")
        await self.engine.observe_tempo_master(2)
        await asyncio.sleep(0.02)
        await self.engine.observe_tempo_master(1)
        await asyncio.sleep(0.02)
        self.assertIsNone(self.engine.decks[1].track)
        self.assertEqual(self.engine.decks[2].track.title, "used once")

    async def test_master_does_not_overwrite_a_deck_that_knows_its_track(self):
        await self._play(1, 55.0, 0.0)
        await self._name("really on deck one")
        await self._name("prepared elsewhere")
        await self.engine.observe_tempo_master(1)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[1].track.title, "really on deck one")

    async def test_a_placed_track_is_no_longer_waiting(self):
        await self._play(1, 30.0, 30.1, 30.2)
        await self._name("held at first")
        self.assertIsNotNone(self.engine._prepared_track)
        await self._play(2, 40.0, 0.0)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[2].track.title, "held at first")
        self.assertIsNone(self.engine._prepared_track)

    async def test_a_track_playing_on_one_deck_is_never_put_on_another(self):
        """Observed 03:21: the playing track was reported over and over and
        ended up on the second deck as well.

        rekordbox reads the file continuously while it plays, so the file system
        keeps reporting it. Another report of a track that is already playing is
        not a load — and taking it as one also stole the deck from the track
        actually being cued.
        """
        await self._play(1, 55.0, 0.0)
        await self._name("now playing")
        await self._play(1, 0.1, 0.2, 0.3)  # it is moving
        self.assertTrue(self.engine._deck_moving[1])

        await self._name("now playing")  # the file system saying so again
        self.assertIsNone(self.engine.decks[2].track, "not copied onto deck 2")

        # And the deck stays free for the track really being cued.
        await self._play(2, 40.0, 0.0)
        await self._name("the next one")
        self.assertEqual(self.engine.decks[2].track.title, "the next one")

    async def _both_decks_visible(self):
        await self.engine.set_provider_connected("direct_memory", True, degraded=True)
        await self.engine.observe_deck_position(1, 10.0)
        await self.engine.observe_deck_position(2, 20.0)

    async def test_a_browser_preview_is_not_left_for_master_to_claim(self):
        """Confirmed with rekordbox: previewing a track from the browser opens
        the file and produces a [LOAD], exactly like loading it onto a deck.

        A load usually moves a deck and a preview never does — but not always,
        so the name is still held for a deck to claim, and shown so the DJ can
        place it. What it must not do is get there by itself: MASTER picking it
        up minutes later is how a track the DJ only listened to ended up on a
        deck.
        """
        await self._both_decks_visible()
        await self._name("only previewed")
        self.assertFalse(self.engine._prepared_claimable, "not for MASTER to claim")
        self.assertEqual(
            self.engine._waiting_track_payload()["claimable"],
            False,
            "the page has to know it must ask",
        )

        await self.engine.observe_tempo_master(1)
        await asyncio.sleep(0.02)
        self.assertIsNone(self.engine.decks[1].track, "MASTER must not pick it up")

    async def test_a_load_reported_after_unknown_play_started_names_that_deck(self):
        """Regression from the 2026-09-02 packaged-build run.

        Deck 2 began moving at 02:25:48, but the access-time watcher did not
        name its file until 02:25:53.  The old two-second pending window only
        handled name-then-play, so this equally real play-then-name ordering
        left the Deck empty forever.
        """
        await self._both_decks_visible()
        await self._play(2, 20.1, 20.2)
        self.engine._deck_started_at[2] -= 5.5

        await self._name("reported after play")

        self.assertEqual(self.engine.decks[2].track.title, "reported after play")
        self.assertIsNone(self.engine.decks[1].track)

    async def test_late_load_does_not_guess_when_two_unknown_decks_just_started(self):
        """A unique transport witness is required; recency alone is not one."""
        await self._both_decks_visible()
        await self._play(1, 10.1, 10.2)
        await self._play(2, 20.1, 20.2)

        await self._name("ambiguous file touch")

        self.assertIsNone(self.engine.decks[1].track)
        self.assertIsNone(self.engine.decks[2].track)

    async def test_old_unknown_play_does_not_claim_an_unrelated_file_touch(self):
        await self._both_decks_visible()
        await self._play(2, 20.1, 20.2)
        self.engine._deck_started_at[2] -= (
            module_engine.LATE_LOAD_AFTER_PLAY_SECONDS + 0.1
        )

        await self._name("unrelated later touch")

        self.assertIsNone(self.engine.decks[2].track)

    async def test_one_visible_empty_deck_does_not_turn_a_file_touch_into_a_load(self):
        """Regression: a repeatedly touched library file became a ghost track.

        Direct memory had found only one empty deck, so the old sole-idle-deck
        fallback assigned every filesystem event to it without any deck motion.
        """
        await self.engine.set_provider_connected("direct_memory", True, degraded=True)
        await self.engine.observe_deck_position(1, 0.0)
        await self._name("touched but not loaded")
        self.assertIsNone(self.engine.decks[1].track)

        await self.engine.observe_tempo_master(1)
        await asyncio.sleep(0.02)
        self.assertIsNone(self.engine.decks[1].track, "MASTER is not load evidence")

        # A real load that did not move the cue position is still recovered as
        # soon as the deck actually starts.
        await self._play(1, 0.1, 0.2)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[1].track.title, "touched but not loaded")

    async def test_old_deck_reset_cannot_be_reused_by_an_unrelated_file_touch(self):
        await self.engine.set_provider_connected("direct_memory", True, degraded=True)
        await self._play(1, 10.0, 0.0)
        self.engine._deck_reset_at[1] -= 3.0

        await self._name("unrelated file touch")
        self.assertIsNone(self.engine.decks[1].track)

    async def test_a_load_whose_deck_moves_late_is_not_lost(self):
        """Regression: dropping these outright lost real loads.

        A track loaded onto a deck resting exactly where the new one cues moves
        nothing, and looked identical to a preview. It is still held, so the
        deck claims it as soon as it does move.
        """
        await self._both_decks_visible()
        await self._name("looked like a preview")
        await self._play(2, 30.0, 0.0)  # the deck moves a moment later
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[2].track.title, "looked like a preview")

    async def test_a_real_load_is_unaffected(self):
        await self._both_decks_visible()
        await self.engine.observe_deck_position(2, 0.0)  # the deck moved
        await self._name("really loaded")
        self.assertEqual(self.engine.decks[2].track.title, "really loaded")

    async def test_without_deck_link_a_load_is_still_taken_at_face_value(self):
        # macOS, no administrator rights, an unsupported rekordbox: there is no
        # deck to corroborate anything, so the file access is all there is.
        await self._name("no decks here")
        self.assertIsNotNone(self.engine._prepared_track)
        await self.engine.observe_tempo_master(1)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[1].track.title, "no decks here")

    async def test_two_loads_in_a_row_land_on_the_deck_each_was_put_on(self):
        # The whole point: deck 1, then deck 2, without the second stealing the
        # first deck's reset.
        await self._play(1, 55.0, 0.0)
        await self._name("first")
        await self._play(2, 40.0, 0.0)
        await self._name("second")
        self.assertEqual(self.engine.decks[1].track.title, "first")
        self.assertEqual(self.engine.decks[2].track.title, "second")

    async def test_delayed_history_confirmation_does_not_overwrite_other_deck(self):
        # Real sequence: FileAccess correctly assigns the incoming song to
        # Deck 2, then the same song appears in History about 16 seconds later.
        # History's play-start heuristic must not treat that confirmation as a
        # second load and overwrite the outgoing Deck 1 identity.
        await self._play(1, 55.0, 0.0)
        await self._name("Qualia")
        await self._play(1, 0.1, 0.2, 0.3)

        await self._play(2, 40.0, 0.0)
        await self._name("Symphonic Love")
        self.assertEqual(self.engine.decks[1].track.title, "Qualia")
        self.assertEqual(self.engine.decks[2].track.title, "Symphonic Love")

    async def test_late_history_move_clears_the_old_duplicate_deck(self):
        await self._play(2, 40.0, 0.0)
        await self._name("Ex-Otogibanashi")
        self.assertEqual(self.engine.decks[2].track.title, "Ex-Otogibanashi")

        # Beyond the recent LOAD confirmation window, History can use the
        # corrected transport attribution. It must move rather than duplicate.
        self.engine._recent_load_identities.clear()
        self.engine._deck_started_at[1] = (
            time.monotonic() - module_engine.HISTORY_WRITE_DELAY_SECONDS
        )
        await self._name("Ex-Otogibanashi", source=module_engine.SOURCE_HISTORY)

        self.assertEqual(self.engine.decks[1].track.title, "Ex-Otogibanashi")
        self.assertIsNone(self.engine.decks[2].track)

        # A second History row for a different track goes to the same deck,
        # because deck 1 is still the only one that has started recently.
        self.engine._deck_started_at[1] = (
            time.monotonic() - module_engine.HISTORY_WRITE_DELAY_SECONDS
        )
        await self._name("Symphonic Love", source=module_engine.SOURCE_HISTORY)

        self.assertEqual(self.engine.decks[1].track.title, "Symphonic Love")
        self.assertIsNone(self.engine.decks[2].track)

    async def test_starting_a_deck_that_already_has_a_track_claims_nothing(self):
        # Movement is a weak signal: a deck resuming play is not a load.
        await self._play(1, 55.0, 0.0)
        await self._name("already on deck one")
        await self._name("loaded elsewhere")
        await self._play(1, 0.1, 0.2, 0.3)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[1].track.title, "already on deck one")

    async def test_a_track_loaded_onto_an_unseen_deck_is_held_then_claimed(self):
        # A deck that is not yet visible cannot be attributed to, and the load
        # names the track before the deck appears, so the name has to wait. It
        # waits for the deck's position to jump back — merely appearing is not
        # enough, because every deck appears at once when discovery finishes.
        await self._play(1, 30.0, 30.1, 30.2)
        await self._name("loaded on deck 2")
        self.assertIsNone(self.engine.decks[2].track)

        await self._play(2, 40.0, 0.0)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[2].track.title, "loaded on deck 2")
        self.assertIsNone(self.engine.decks[1].track)

    async def test_a_held_track_goes_to_the_deck_that_resets_next(self):
        # The other order: two decks are visible and neither is stopped alone,
        # so the name is held until one of them jumps back.
        await self._play(1, 30.0, 30.1, 30.2)
        await self._play(2, 90.0, 90.1, 90.2)
        await self._name("held one")
        self.assertIsNone(self.engine.decks[2].track)
        await self.engine.observe_deck_position(2, 0.0)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[2].track.title, "held one")

    async def test_reloading_a_deck_already_at_the_start_still_names_it(self):
        # Deck 2 is cued at 0.0 and gets another track: the position goes from
        # 0.0 to 0.0, so there is no jump to see. It is the only stopped deck.
        await self._play(1, 30.0, 30.1, 30.2)
        await self._play(2, 0.0, 0.0)
        await self._name("second track")
        self.assertEqual(self.engine.decks[2].track.title, "second track")

    async def test_a_stale_held_track_is_dropped_rather_than_misapplied(self):
        real_monotonic = time.monotonic
        await self._name("long ago")
        with mock.patch.object(
            module_engine.time, "monotonic", lambda: real_monotonic() + 600.0
        ):
            await self.engine.observe_deck_position(2, 0.0)
            await asyncio.sleep(0.02)
        self.assertIsNone(self.engine.decks[2].track)

    async def test_a_cue_on_the_master_deck_does_not_steal_a_held_track(self):
        # A hot cue jumps the position backwards, which is indistinguishable
        # from a load. The master deck is the one on air, so it must not take a
        # name that was held for the deck being prepared.
        await self._play(1, 55.0, 0.0)
        await self._name("on air")
        await self._play(1, 10.0, 10.1, 10.2)
        await self._play(2, 20.0, 20.1, 20.2)
        await self.engine.observe_tempo_master(1)
        await self._name("for the other deck")
        await self.engine.observe_deck_position(1, 0.0)  # hot cue on deck 1
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[1].track.title, "on air")
        await self.engine.observe_deck_position(2, 0.0)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[2].track.title, "for the other deck")

    async def test_pressing_play_claims_a_track_no_rule_could_place(self):
        # Start of a set: both decks stopped at zero, so a load moves nothing.
        await self._play(1, 0.0, 0.0)
        await self._play(2, 0.0, 0.0)
        await self._name("first of the night")
        self.assertIsNone(self.engine.decks[1].track)
        await self._play(2, 0.1, 0.2, 0.3)
        await asyncio.sleep(0.02)
        self.assertEqual(self.engine.decks[2].track.title, "first of the night")

    async def test_one_held_track_reaches_only_one_deck(self):
        await self._name("only once")
        # Both decks reset. The first to do so takes it; the second gets nothing.
        await self._play(1, 5.0, 0.0)
        await self._play(2, 5.0, 0.0)
        await asyncio.sleep(0.02)
        named = [n for n, deck in self.engine.decks.items() if deck.track is not None]
        self.assertEqual(named, [1])

    async def test_swapping_the_labels_moves_the_whole_deck(self):
        # Which block is Deck 1 is a guess, so the labels can be backwards. The
        # correction has to take the track and the transport with it, or
        # "assign this video to Deck 2" would point at the other deck.
        # Deck 1 is loaded: its position jumps back, and the name lands on it.
        await self._play(1, 55.0, 0.0)
        await self._name("on deck one")
        await self.engine.observe_tempo_master(1)
        self.assertEqual(self.engine.decks[1].track.title, "on deck one")

        await self.engine.swap_deck_labels()
        self.assertEqual(self.engine.decks[2].track.title, "on deck one")
        self.assertIsNone(self.engine.decks[1].track)
        self.assertEqual(self.engine.tempo_master_deck, 2)
        self.assertTrue(self.engine.decks[2].is_tempo_master)
        self.assertFalse(self.engine.decks[1].is_tempo_master)
        self.assertEqual(self.engine.decks[2].deck, 2)
        # The transport moves too, so the swapped deck is not mistaken for a
        # deck that has never been seen.
        self.assertIn(2, self.engine._deck_seen)
        self.assertNotIn(1, self.engine._deck_seen)

    async def test_swapping_twice_puts_everything_back(self):
        # Deck 1 is loaded: its position jumps back, and the name lands on it.
        await self._play(1, 55.0, 0.0)
        await self._name("on deck one")
        await self.engine.swap_deck_labels()
        await self.engine.swap_deck_labels()
        self.assertEqual(self.engine.decks[1].track.title, "on deck one")
        self.assertIsNone(self.engine.decks[2].track)

    async def test_identity_is_still_published_with_no_deck_positions_at_all(self):
        # This is macOS: there is no memory access, so no deck ever reports a
        # position. Nothing can be attributed to a deck, but the track must
        # still reach BLITZ PULSE — that event is what switches the video there.
        events: list[dict] = []
        queue = self.bus.subscribe()
        await self._name("loaded song")
        while not queue.empty():
            events.append(queue.get_nowait())
        self.assertIn("history_track_detected", [event["type"] for event in events])
        self.assertTrue(all(deck.track is None for deck in self.engine.decks.values()))


if __name__ == "__main__":
    unittest.main()
