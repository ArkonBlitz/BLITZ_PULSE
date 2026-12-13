from __future__ import annotations

import asyncio
import json
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

if sys.platform != "win32":
    # The provider reads rekordbox's memory through the Windows API;
    # ``ctypes.wintypes`` cannot even be imported elsewhere, so the skip has to
    # precede the import. macOS switches video on the load instead.
    raise unittest.SkipTest("Windows only: reads rekordbox process memory")

from bridge.providers import direct_memory
from bridge.providers.direct_memory import DirectMemoryProvider


DELTA = 0xA0
MASTER = 0x2D8F7CF6790
OTHER = 0x2D8F7CF70F0
DECOY = 0x2D8C98091C0
POINTER_SLOTS = [0x2D8F0000000 + (index << 16) for index in range(13)]
DECOY_SLOTS = [0x2D8E0000000 + index * 8 for index in range(61)]


class RecordingSink:
    def __init__(self):
        self.connected: list[tuple[str, bool, bool]] = []
        self.positions: list[float] = []
        self.deck_positions: list[tuple[int, float]] = []
        self.tempo_masters: list[int | None] = []
        self.swaps: list[tuple[int, int]] = []
        self.packets = 0
        self.invalidated = []
        self.identity_resets = []

    async def invalidate_deck(self, deck):
        self.invalidated.append(deck)

    async def observe_provider_packet(self, provider, *, received_timestamp=None):
        self.packets += 1

    async def swap_deck_labels(self, first=1, second=2):
        self.swaps.append((first, second))

    async def observe_master_position(self, position, *, source_timestamp=None, received_timestamp=None):
        self.positions.append(position)

    async def observe_deck_position(self, deck, position, *, source_timestamp=None, received_timestamp=None):
        self.deck_positions.append((deck, position))

    async def observe_tempo_master(
        self,
        deck,
        *,
        source_timestamp=None,
        received_timestamp=None,
        force=False,
        reset_identity=False,
    ):
        self.tempo_masters.append(deck)
        if reset_identity:
            self.identity_resets.append(deck)

    async def set_provider_connected(
        self, provider, connected, *, degraded=False, received_timestamp=None, version=None
    ):
        self.connected.append((provider, connected, degraded))


def _layout(validated: bool) -> dict:
    return {
        "format": "blitzpulse-rekordbox-layout-v1",
        "rekordbox_version": "7.2.18",
        "validated": validated,
        "discovery": {
            "step_1_enumerate_objects": {"self_pointer_delta": "0xA0"},
            "step_2_keep_transports": {"frames_offset": "0x10", "seconds_offset": "0x18"},
            "step_3_pick_the_master": {"min_referrers": 10, "granule_shift": 16},
        },
        "runtime": {"master_pointer_slots": {"quorum": 3}},
    }


class FakeProcess:
    """Serves the master pointer slots and the master block's seconds field."""

    def __init__(self, master: int, seconds: float, pid: int = 11120):
        self.pid = pid
        self.master = master
        self.seconds = seconds
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        # The provider keeps one handle across polls now, so it closes it
        # itself rather than leaving the context manager to.
        self.closed = True

    def image_path(self):
        return r"C:\Program Files\rekordbox\rekordbox.exe"

    def read(self, address: int, size: int) -> bytes:
        if address in POINTER_SLOTS:
            return struct.pack("<Q", self.master)
        if address == self.master + 0x18:
            return struct.pack("<d", self.seconds)
        raise OSError("unreadable")


def _observation_stubs():
    """Stand in for the four scans a discovery pass makes."""
    return {
        "find_self_referential_slots": lambda **kwargs: {
            "pid": 11120,
            "results_truncated": {"0xA0": False},
            "matches": {
                "0xA0": [f"0x{base + DELTA:X}" for base in (MASTER, OTHER, DECOY)]
            },
            "slots_found": {"0xA0": 3},
        },
        "probe_transport_candidates": lambda bases, **kwargs: {
            "candidates": [
                {"base": f"0x{base:X}", "sample_rate": 44100.0, "at_zero": False}
                for base in (MASTER, OTHER, DECOY)
            ],
            "candidates_at_zero": 0,
        },
        "count_pointer_references": lambda targets, **kwargs: {
            "scan": {"truncated": False},
            "counts": {
                f"0x{MASTER:X}": 23,
                f"0x{OTHER:X}": 2,
                f"0x{DECOY:X}": 61,
            },
        },
        "find_pointer_references": lambda targets, **kwargs: {
            "pid": 11120,
            "scan": {"truncated": False},
            "matches": {
                f"0x{MASTER:X}": [f"0x{value:X}" for value in POINTER_SLOTS],
                f"0x{DECOY:X}": [f"0x{value:X}" for value in DECOY_SLOTS],
            },
        },
    }


class LayoutGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_an_unvalidated_layout_keeps_the_provider_inert(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bridge" / "layouts"
            path.mkdir(parents=True)
            (path / "7.2.18.json").write_text(json.dumps(_layout(False)), encoding="utf-8")
            sink = RecordingSink()
            provider = DirectMemoryProvider(
                sink, rekordbox_version="7.2.18", root=Path(root)
            )
            with mock.patch.object(
                DirectMemoryProvider, "_probe_access", staticmethod(lambda: True)
            ):
                await provider.start()
                await asyncio.sleep(0.05)
                await provider.stop()
        self.assertEqual(sink.connected, [])
        self.assertEqual(sink.positions, [])

    async def test_a_missing_layout_keeps_the_provider_inert(self):
        with tempfile.TemporaryDirectory() as root:
            sink = RecordingSink()
            provider = DirectMemoryProvider(
                sink, rekordbox_version="7.2.18", root=Path(root)
            )
            with mock.patch.object(
                DirectMemoryProvider, "_probe_access", staticmethod(lambda: True)
            ):
                await provider.start()
                await asyncio.sleep(0.05)
                await provider.stop()
        self.assertEqual(sink.connected, [])


class DeckNumberingTests(unittest.TestCase):
    """Labels must match the controller, and must never move once assigned."""

    def _state(self, blocks, *, swap: bool = False):
        return direct_memory._Discovered(
            pid=1,
            candidates=frozenset(blocks),
            pointer_slots=[],
            quorum=1,
            frames_offset=0x10,
            seconds_offset=0x18,
            deck_blocks=list(blocks),
            swap=swap,
        )

    def test_a_partner_found_after_the_master_still_lands_in_address_order(self):
        # Observed: the partner turned up at -0x1E0, so it was appended and Deck
        # 1 became "whichever deck was master at startup". Between runs that
        # flips, and the saved swap preference means the opposite thing.
        state = self._state([MASTER])
        state.adopt(MASTER - 0x1E0)
        self.assertEqual(state.deck_of(MASTER), 1)  # appended, so master is 1
        state.order_pair_by_address(swap=False)
        self.assertEqual(state.deck_of(MASTER - 0x1E0), 1)
        self.assertEqual(state.deck_of(MASTER), 2)

    def test_ordering_the_pair_respects_the_swap_preference(self):
        state = self._state([MASTER])
        state.adopt(MASTER - 0x1E0)
        state.order_pair_by_address(swap=True)
        self.assertEqual(state.deck_of(MASTER), 1)
        self.assertEqual(state.deck_of(MASTER - 0x1E0), 2)

    def test_ordering_leaves_a_third_deck_alone(self):
        state = self._state([MASTER])
        state.adopt(MASTER - 0x1E0)
        state.adopt(MASTER + 0x960)
        before = state.numbers()
        state.order_pair_by_address(swap=False)
        self.assertEqual(state.numbers(), before)

    def test_a_guessed_block_gives_way_to_one_master_names(self):
        """Why a two-deck setup ever saw a DECK 3.

        The neighbour search picks the nearest address that answers the
        transport rule, which can be something other than the partner deck.
        Once MASTER names the real one, the pair is full and it used to be
        appended as a third deck — where the admin page does not render it and
        the tracks put there vanished. MASTER only ever selects a real deck, so
        the guess gives up its number instead.
        """
        state = self._state([MASTER])
        state.adopt(MASTER + 0x1E0, guessed=True)
        self.assertEqual(state.deck_of(MASTER + 0x1E0), 2)

        state.adopt(OTHER)  # named by MASTER
        self.assertEqual(state.deck_of(OTHER), 2)
        self.assertIsNone(state.deck_of(MASTER + 0x1E0))
        self.assertEqual(len(state.deck_blocks), 2, "no third deck invented")
        self.assertEqual(state.deck_of(MASTER), 1, "the first deck keeps its number")

    def test_two_master_named_blocks_are_not_displaced_by_a_third(self):
        # A real four-deck setup must still be able to grow.
        state = self._state([MASTER])
        state.adopt(OTHER)
        state.adopt(MASTER + 0x3C0)
        self.assertEqual(state.deck_of(MASTER + 0x3C0), 3)
        self.assertEqual(len(state.deck_blocks), 3)

    def test_swap_decks_turns_the_pair_around(self):
        # Address order is a heuristic from one machine. Where it comes out
        # backwards, this is the correction — labels only.
        state = self._state([MASTER, OTHER], swap=True)
        self.assertEqual(state.deck_of(OTHER), 1)
        self.assertEqual(state.deck_of(MASTER), 2)

    def test_the_pair_is_numbered_by_address_whatever_order_it_arrives_in(self):
        # Deck 1's transport block is the lower of the pair. Numbering by first
        # sight instead tied Deck 1 to whichever deck happened to be MASTER when
        # discovery ran, so a track playing on Deck 1 showed up under Deck 2.
        for blocks in ([MASTER, OTHER], [OTHER, MASTER]):
            with self.subTest(blocks=blocks):
                state = self._state(blocks)
                self.assertLess(MASTER, OTHER)
                self.assertEqual(state.deck_of(MASTER), 1)
                self.assertEqual(state.deck_of(OTHER), 2)

    def test_adopting_a_lower_block_does_not_renumber_the_deck_on_air(self):
        # A block found after the numbering is settled goes above the existing
        # decks even if its address is lower. Inserting it by address would move
        # the deck that is playing, and its track with it.
        state = self._state([MASTER])
        self.assertEqual(state.deck_of(MASTER), 1)
        state.adopt(MASTER - 0x960)
        self.assertEqual(state.deck_of(MASTER), 1)
        self.assertEqual(state.deck_of(MASTER - 0x960), 2)

    def test_adopting_the_same_block_twice_keeps_one_number(self):
        state = self._state([MASTER])
        self.assertEqual(state.adopt(OTHER), 2)
        self.assertEqual(state.adopt(OTHER), 2)
        self.assertEqual(len(state.deck_blocks), 2)

    def test_an_adopted_block_is_a_valid_master_target(self):
        # Otherwise the first MASTER change onto it forces a rediscovery.
        state = self._state([MASTER])
        state.adopt(OTHER)
        self.assertIn(OTHER, state.candidates)

    def test_current_master_can_be_calibrated_as_deck_four(self):
        state = self._state([MASTER, OTHER])
        state.assign_number(MASTER, 4)
        self.assertEqual(state.deck_of(MASTER), 4)
        self.assertEqual(state.deck_of(OTHER), 2)


class DiscoveryAndPollTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, process: FakeProcess, *, stubs: dict | None = None, settle: float = 0.2):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bridge" / "layouts"
            path.mkdir(parents=True)
            (path / "7.2.18.json").write_text(json.dumps(_layout(True)), encoding="utf-8")
            sink = RecordingSink()
            provider = DirectMemoryProvider(
                sink, rekordbox_version="7.2.18", root=Path(root), poll_interval=0.02
            )
            with mock.patch.multiple(
                direct_memory, **(stubs or _observation_stubs())
            ), mock.patch.object(
                direct_memory, "ReadOnlyWindowsProcess", lambda name: process
            ):
                await provider.start()
                await asyncio.sleep(settle)
                await provider.stop()
            return sink, provider

    async def test_spread_picks_the_master_over_a_higher_count(self):
        sink, provider = await self._run(FakeProcess(MASTER, 12.5))
        # DECOY has 61 referrers to MASTER's 23, but they sit in one granule.
        self.assertEqual(provider._state.pointer_slots[0], POINTER_SLOTS[0])
        self.assertIn((provider.name, True, True), sink.connected)
        self.assertTrue(sink.positions)
        self.assertAlmostEqual(sink.positions[0], 12.5)

    async def test_the_process_is_opened_once_and_reused(self):
        # Opening it walks the whole process table to find rekordbox — measured
        # at 7ms, which was being paid on every poll for an answer that cannot
        # change while the pid is the same.
        opens = {"n": 0}
        process = FakeProcess(MASTER, 12.5)

        def opener(_name):
            opens["n"] += 1
            return process

        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bridge" / "layouts"
            path.mkdir(parents=True)
            (path / "7.2.18.json").write_text(json.dumps(_layout(True)), encoding="utf-8")
            provider = DirectMemoryProvider(
                RecordingSink(), rekordbox_version="7.2.18", root=Path(root), poll_interval=0.01
            )
            with mock.patch.multiple(direct_memory, **_observation_stubs()), mock.patch.object(
                direct_memory, "ReadOnlyWindowsProcess", opener
            ):
                await provider.start()
                await asyncio.sleep(0.2)
                await provider.stop()
        self.assertEqual(opens["n"], 1)
        self.assertTrue(process.closed)

    async def test_a_master_change_is_followed_without_rediscovery(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bridge" / "layouts"
            path.mkdir(parents=True)
            (path / "7.2.18.json").write_text(json.dumps(_layout(True)), encoding="utf-8")
            sink = RecordingSink()
            provider = DirectMemoryProvider(
                sink, rekordbox_version="7.2.18", root=Path(root), poll_interval=0.02
            )
            process = FakeProcess(MASTER, 5.0)
            stubs = _observation_stubs()
            calls = {"discoveries": 0}
            original = stubs["find_self_referential_slots"]

            def counting(**kwargs):
                calls["discoveries"] += 1
                return original(**kwargs)

            stubs["find_self_referential_slots"] = counting
            with mock.patch.multiple(direct_memory, **stubs), mock.patch.object(
                direct_memory, "ReadOnlyWindowsProcess", lambda name: process
            ):
                await provider.start()
                await asyncio.sleep(0.1)
                process.master = OTHER
                process.seconds = 30.0
                await asyncio.sleep(0.2)
                await provider.stop()
        self.assertEqual(calls["discoveries"], 1)
        self.assertIn(30.0, sink.positions)

    async def test_discovery_keeps_all_referrers_so_the_following_majority_wins(self):
        """Regression from the 2026-08-31 hardware run.

        Discovery found 22 external referrers: 19 followed MASTER and three
        stayed on one deck. Production sliced the address-sorted result to its
        lowest eight; in that process all eight were static, so the majority
        voter never received a following vote at all.
        """
        static_slots = [0x2D8D0000000 + (index << 16) for index in range(8)]
        following_slots = [0x2D8F0000000 + (index << 16) for index in range(19)]

        class MixedReferrers(FakeProcess):
            def read(self, address, size):
                if address in static_slots:
                    return struct.pack("<Q", MASTER)
                if address in following_slots:
                    return struct.pack("<Q", self.master)
                return super().read(address, size)

        stubs = _observation_stubs()
        original_refs = stubs["find_pointer_references"]

        def mixed_refs(targets, **kwargs):
            result = original_refs(targets, **kwargs)
            result["matches"][f"0x{MASTER:X}"] = [
                f"0x{value:X}" for value in static_slots + following_slots
            ]
            return result

        stubs["find_pointer_references"] = mixed_refs
        process = MixedReferrers(MASTER, 5.0)

        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bridge" / "layouts"
            path.mkdir(parents=True)
            (path / "7.2.18.json").write_text(json.dumps(_layout(True)), encoding="utf-8")
            sink = RecordingSink()
            provider = DirectMemoryProvider(
                sink, rekordbox_version="7.2.18", root=Path(root), poll_interval=0.02
            )
            with mock.patch.multiple(direct_memory, **stubs), mock.patch.object(
                direct_memory, "ReadOnlyWindowsProcess", lambda name: process
            ):
                await provider.start()
                await asyncio.sleep(0.1)
                self.assertEqual(len(provider._state.pointer_slots), 27)
                process.master = OTHER
                process.seconds = 30.0
                await asyncio.sleep(0.2)
                await provider.stop()

        self.assertEqual([deck for deck in sink.tempo_masters if deck is not None], [1, 2])
        self.assertIn(30.0, sink.positions)

    async def test_becoming_master_is_reported_as_a_deck_change(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bridge" / "layouts"
            path.mkdir(parents=True)
            (path / "7.2.18.json").write_text(json.dumps(_layout(True)), encoding="utf-8")
            sink = RecordingSink()
            provider = DirectMemoryProvider(
                sink, rekordbox_version="7.2.18", root=Path(root), poll_interval=0.02
            )
            process = FakeProcess(MASTER, 5.0)
            with mock.patch.multiple(direct_memory, **_observation_stubs()), mock.patch.object(
                direct_memory, "ReadOnlyWindowsProcess", lambda name: process
            ):
                await provider.start()
                await asyncio.sleep(0.1)
                process.master = OTHER
                await asyncio.sleep(0.2)
                await provider.stop()
        # OTHER sits one sibling offset from MASTER, so both are known decks and
        # the switch is a deck number, not a rediscovery.
        self.assertEqual(sink.tempo_masters[0], 1)
        self.assertIn(2, sink.tempo_masters)
        self.assertEqual([deck for deck in sink.tempo_masters if deck is not None], [1, 2])

    async def test_master_consensus_adopts_a_deck_missing_from_startup_candidates(self):
        # An empty partner deck may be absent from startup enumeration. Once
        # MASTER moves there, the pointer quorum plus the transport rule is
        # enough to learn it immediately instead of rediscovering it as Deck 1.
        # Near the deck we know: engine objects are allocated together, and an
        # address far away is a stale pointer rather than a deck.
        unknown = MASTER + 0x3C0

        class NewlyVisibleDeck(FakeProcess):
            def read(self, address, size):
                if address == unknown + 0x10:
                    return struct.pack("<Q", 44100)
                return super().read(address, size)

        process = NewlyVisibleDeck(unknown, 1.0)
        sink = RecordingSink()
        provider = DirectMemoryProvider(sink, rekordbox_version="7.2.18")
        provider._state = direct_memory._Discovered(
            pid=process.pid,
            candidates=frozenset({MASTER}),
            pointer_slots=list(POINTER_SLOTS),
            quorum=3,
            frames_offset=0x10,
            seconds_offset=0x18,
            deck_blocks=[MASTER],
        )
        provider._process = process

        # A new deck costs a number the admin page then shows, so it takes a few
        # polls of agreement — a single odd reading invented a DECK 3 once.
        for _ in range(direct_memory.NEW_DECK_CONFIRMATIONS - 1):
            self.assertIsNone(provider._poll()[0], "not on the strength of one reading")
        master, positions = provider._poll()
        self.assertEqual(master, unknown)
        self.assertEqual(positions[unknown], 1.0)
        self.assertEqual(provider._state.deck_of(unknown), 2)

    async def test_a_far_transport_candidate_from_startup_can_become_master(self):
        """Regression from the same 2026-08-31 hardware process.

        Its two real deck blocks were about 135MB apart.  Distance is useful
        for rejecting an unknown stale pointer, but cannot overrule the full
        startup scan that already admitted the target as a transport.
        """
        far_deck = MASTER + 0x819B3F0
        process = FakeProcess(far_deck, 9.0)
        provider = DirectMemoryProvider(RecordingSink(), rekordbox_version="7.2.18")
        provider._state = direct_memory._Discovered(
            pid=process.pid,
            candidates=frozenset({MASTER, far_deck}),
            pointer_slots=list(POINTER_SLOTS),
            quorum=3,
            frames_offset=0x10,
            seconds_offset=0x18,
            deck_blocks=[MASTER],
        )
        provider._process = process

        for _ in range(direct_memory.NEW_DECK_CONFIRMATIONS - 1):
            self.assertIsNone(provider._poll()[0])
        master, positions = provider._poll()
        self.assertEqual(master, far_deck)
        self.assertEqual(positions[far_deck], 9.0)
        self.assertEqual(provider._state.deck_of(far_deck), 2)

    async def test_a_stale_pointer_far_from_the_decks_is_ignored(self):
        """Observed 04:04: a MASTER slot still held an address from an earlier
        topology, 0x819AA90 — about 135MB — from the real decks.

        While the true MASTER pointers outvoted it nothing showed. The moment
        the master cleared, the stale value won, was numbered Deck 3, and the
        video stopped: the admin page draws two decks, and that one held no
        track.
        """
        stale = MASTER + 0x819AA90

        class StaleSlot(FakeProcess):
            def read(self, address, size):
                if address in POINTER_SLOTS:
                    return struct.pack("<Q", stale)
                if address == stale + 0x10:
                    return struct.pack("<Q", 44100)
                if address == stale + 0x18:
                    return struct.pack("<d", 1.0)
                return super().read(address, size)

        process = StaleSlot(MASTER, 12.5)
        provider = DirectMemoryProvider(RecordingSink(), rekordbox_version="7.2.18")
        provider._state = direct_memory._Discovered(
            pid=process.pid,
            candidates=frozenset({MASTER, OTHER}),
            pointer_slots=list(POINTER_SLOTS),
            quorum=3,
            frames_offset=0x10,
            seconds_offset=0x18,
            deck_blocks=[MASTER, OTHER],
        )
        provider._process = process

        for _ in range(5):
            master, _positions = provider._poll()
            self.assertIsNone(master, "a stale address is not a master")
        self.assertIsNone(provider._state.deck_of(stale))
        self.assertEqual(len(provider._state.deck_blocks), 2, "no Deck 3 invented")

    async def test_one_odd_reading_does_not_invent_a_deck(self):
        # Observed: MASTER named a third block for an instant on a two-deck
        # setup, and DECK 3 appeared in the admin page and collected tracks.
        stray = 0xDEADBEEF000

        class BlipsOnce(FakeProcess):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.polls = 0

            def read(self, address, size):
                if address in POINTER_SLOTS:
                    self.polls += 1
                    # One poll's worth of slots read the stray address.
                    if self.polls <= len(POINTER_SLOTS):
                        return struct.pack("<Q", stray)
                    return struct.pack("<Q", self.master)
                if address == stray + 0x10:
                    return struct.pack("<Q", 44100)
                if address == stray + 0x18:
                    return struct.pack("<d", 1.0)
                return super().read(address, size)

        process = BlipsOnce(MASTER, 12.5)
        provider = DirectMemoryProvider(RecordingSink(), rekordbox_version="7.2.18")
        provider._state = direct_memory._Discovered(
            pid=process.pid,
            candidates=frozenset({MASTER, OTHER}),
            pointer_slots=list(POINTER_SLOTS),
            quorum=3,
            frames_offset=0x10,
            seconds_offset=0x18,
            deck_blocks=[MASTER, OTHER],
        )
        provider._process = process

        for _ in range(4):
            provider._poll()
        self.assertIsNone(provider._state.deck_of(stray), "no deck invented")
        self.assertEqual(len(provider._state.deck_blocks), 2)

    async def test_one_stale_slot_does_not_cost_a_rediscovery(self):
        # A referrer that merely held the address at scan time must not outvote
        # the real MASTER pointers; rediscovery costs about 25 seconds.
        class OneStaleSlot(FakeProcess):
            def read(self, address, size):
                if address == POINTER_SLOTS[0]:
                    return struct.pack("<Q", OTHER)
                return super().read(address, size)

        sink, provider = await self._run(OneStaleSlot(MASTER, 7.5))
        self.assertTrue(sink.positions)
        self.assertAlmostEqual(sink.positions[0], 7.5)
        self.assertEqual(sink.tempo_masters, [1])

    async def test_stopping_every_deck_does_not_cost_a_rediscovery(self):
        """Observed: both decks stopped, MASTER cleared, and the provider threw
        away its layout and spent thirty seconds finding it again.

        A track loaded 0.2s into that window had no deck to be attributed to,
        was held, and expired unnoticed. No master is an ordinary state — the
        deck blocks are still exactly where they were.
        """

        class NoMaster(FakeProcess):
            """The MASTER slots hold nothing recognisable; the decks still read."""

            def read(self, address, size):
                if address in POINTER_SLOTS:
                    return struct.pack("<Q", 0)
                return super().read(address, size)

        sink, provider = await self._run(NoMaster(MASTER, 12.5))
        self.assertIsNotNone(provider._state, "the layout must survive")
        self.assertNotIn((provider.name, False, True), sink.connected)
        self.assertTrue(sink.deck_positions, "deck positions must keep flowing")

    async def test_a_process_restart_is_detected(self):
        process = FakeProcess(MASTER, 1.0, pid=999)
        sink, provider = await self._run(process)
        self.assertEqual(sink.positions, [])

    async def test_discovery_does_not_guess_a_partner_from_proximity(self):
        """A transport-looking neighbour is not evidence of deck ownership.

        Real hardware produced one beside the startup master while the actual
        other deck was about 135MB away.  Only a later MASTER majority may give
        another block a public deck number.
        """
        stubs = _observation_stubs()
        # The self-pointer scan misses the partner: only MASTER and DECOY.
        stubs["find_self_referential_slots"] = lambda **kwargs: {
            "pid": 11120,
            "results_truncated": {"0xA0": False},
            "matches": {"0xA0": [f"0x{base + DELTA:X}" for base in (MASTER, DECOY)]},
            "slots_found": {"0xA0": 2},
        }
        probed: list[list[int]] = []

        def probe(bases, **kwargs):
            probed.append(list(bases))
            found = [base for base in bases if base == OTHER] or [MASTER, DECOY]
            return {
                "candidates": [
                    {"base": f"0x{base:X}", "sample_rate": 44100.0, "at_zero": False}
                    for base in found
                ],
                "candidates_at_zero": 0,
            }

        stubs["probe_transport_candidates"] = probe
        _sink, provider = await self._run(FakeProcess(MASTER, 12.5), stubs=stubs)
        self.assertNotIn([MASTER - 0x960, MASTER + 0x960], probed)
        self.assertEqual(provider._state.deck_of(MASTER), 1)
        self.assertIsNone(provider._state.deck_of(OTHER))
        self.assertEqual(len(provider._state.deck_blocks), 1)

    async def test_a_loaded_neighbour_is_not_called_a_deck_before_master_names_it(self):
        stubs = _observation_stubs()
        # OTHER holds no track yet, so it fails the rule wherever it is offered
        # — including the sibling probe discovery now makes.
        stubs["probe_transport_candidates"] = lambda bases, **kwargs: {
            "candidates": [
                {"base": f"0x{base:X}", "sample_rate": 44100.0, "at_zero": False}
                for base in bases
                if base in (MASTER, DECOY)
            ],
            "candidates_at_zero": 0,
        }

        class LoadedLater(FakeProcess):
            """OTHER answers the transport rule once a track sits on it."""

            def read(self, address, size):
                if address == OTHER + 0x10:
                    return struct.pack("<Q", round(3.0 * 44100.0))
                if address == OTHER + 0x18:
                    return struct.pack("<d", 3.0)
                return super().read(address, size)

        sink, provider = await self._run(LoadedLater(MASTER, 12.5), stubs=stubs)
        self.assertIsNone(provider._state.deck_of(OTHER))
        self.assertNotIn((2, 3.0), sink.deck_positions)
        self.assertIn((1, 12.5), sink.deck_positions)

    async def test_a_new_master_is_numbered_before_a_sibling_lookalike(self):
        """Regression for the real Deck 2 track being published as Deck 3.

        Discovery may know a transport candidate without having numbered it as
        a deck.  Once the MASTER pointers select it, that evidence outranks the
        sibling heuristic and it must consume Deck 2 before any neighbour can.
        """
        sink = RecordingSink()
        process = FakeProcess(MASTER, 5.0)
        provider = DirectMemoryProvider(sink, rekordbox_version="7.2.18", poll_interval=0.02)
        provider._state = direct_memory._Discovered(
            pid=process.pid,
            candidates=frozenset({MASTER, OTHER}),
            pointer_slots=list(POINTER_SLOTS),
            quorum=3,
            frames_offset=0x10,
            seconds_offset=0x18,
            deck_blocks=[MASTER],
        )
        provider._process = process

        first_master, _positions = provider._poll()
        self.assertEqual(first_master, MASTER)
        self.assertEqual(provider._state.deck_of(MASTER), 1)

        process.master = OTHER
        process.seconds = 9.0
        # Numbering a new deck takes a few polls of agreement, so that one odd
        # reading cannot invent one; the block still consumes Deck 2 when it
        # does, ahead of any neighbour the sibling search might have liked.
        for _ in range(direct_memory.NEW_DECK_CONFIRMATIONS - 1):
            self.assertIsNone(provider._poll()[0])
        second_master, _positions = provider._poll()
        self.assertEqual(second_master, OTHER)
        self.assertEqual(provider._state.deck_of(OTHER), 2)
        self.assertEqual(len(provider._state.deck_blocks), 2)

    async def test_a_late_transport_looking_neighbour_does_not_relabel_the_engine(self):
        low = MASTER - 0x1E0
        stubs = _observation_stubs()
        stubs["probe_transport_candidates"] = lambda bases, **kwargs: {
            "candidates": [
                {"base": f"0x{base:X}", "sample_rate": 44100.0, "at_zero": False}
                for base in bases
                if base in (MASTER, DECOY)
            ],
            "candidates_at_zero": 0,
        }

        class PartnerBelow(FakeProcess):
            def read(self, address, size):
                if address == low + 0x10:
                    return struct.pack("<Q", round(3.0 * 44100.0))
                if address == low + 0x18:
                    return struct.pack("<d", 3.0)
                return super().read(address, size)

        sink, provider = await self._run(PartnerBelow(MASTER, 12.5), stubs=stubs)
        self.assertIsNone(provider._state.deck_of(low))
        self.assertEqual(provider._state.deck_of(MASTER), 1)
        self.assertFalse(sink.swaps, "a proximity guess must not move live deck state")

    async def test_an_address_that_fails_the_transport_rule_is_not_adopted(self):
        # The sibling offset alone is not enough to call something a deck.
        stubs = _observation_stubs()
        # OTHER holds no track yet, so it fails the rule wherever it is offered
        # — including the sibling probe discovery now makes.
        stubs["probe_transport_candidates"] = lambda bases, **kwargs: {
            "candidates": [
                {"base": f"0x{base:X}", "sample_rate": 44100.0, "at_zero": False}
                for base in bases
                if base in (MASTER, DECOY)
            ],
            "candidates_at_zero": 0,
        }

        class Inconsistent(FakeProcess):
            def read(self, address, size):
                if address == OTHER + 0x10:
                    return struct.pack("<Q", 999)
                if address == OTHER + 0x18:
                    return struct.pack("<d", 42.0)  # 999 / 44100 is not 42.0
                return super().read(address, size)

        sink, provider = await self._run(Inconsistent(MASTER, 12.5), stubs=stubs)
        self.assertIsNone(provider._state.deck_of(OTHER))

    async def test_the_monitor_survives_an_unexpected_failure(self):
        # A dead asyncio task raises nothing at anyone: the bridge simply stopped
        # reporting positions, with no line in the log to say so.
        original = DirectMemoryProvider._poll
        calls = {"n": 0}

        def failing_once(self):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ValueError("boom")
            return original(self)

        with mock.patch.object(direct_memory, "MONITOR_RETRY_SECONDS", 0.01), mock.patch.object(
            DirectMemoryProvider, "_poll", failing_once
        ):
            sink, provider = await self._run(FakeProcess(MASTER, 12.5))
        self.assertGreater(calls["n"], 1)
        self.assertTrue(sink.positions)


class PairRetryTests(unittest.IsolatedAsyncioTestCase):
    """The rediscovery that looks for the partner must add, never replace.

    From the 2026-09-02 portable run. Discovery returns only the block MASTER
    selects while it runs, so when the DJ moved MASTER during the twenty-five
    seconds a retry took, the retry came back holding the *other* deck and the
    state was replaced with it. ``0x2062FD8E680`` and ``0x20600B75890`` then took
    turns being "deck 1" across five retries, both real decks were never present
    together, and the admin page sat at "Deck 1/2 recognised" indefinitely.
    """

    def _discovered(self, blocks, pid=11120):
        return direct_memory._Discovered(
            pid=pid,
            candidates=frozenset(blocks),
            pointer_slots=list(POINTER_SLOTS),
            quorum=3,
            frames_offset=0x10,
            seconds_offset=0x18,
            deck_blocks=list(blocks),
        )

    async def _run_retry(self, *, second_block=OTHER, retry_target=None, stay_on_second=False, slow=False):
        """One startup discovery finding MASTER, one retry finding the other."""
        positions = {MASTER: 12.5, OTHER: 30.0}
        if retry_target is not None:
            positions[retry_target] = 75.0

        class TwoDeckProcess(FakeProcess):
            def read(self, address, size):
                if address in POINTER_SLOTS:
                    return struct.pack("<Q", self.master)
                for block, seconds in positions.items():
                    if address == block + 0x10:
                        return struct.pack("<Q", int(round(seconds * 44100)))
                    if address == block + 0x18:
                        return struct.pack("<d", int(round(seconds * 44100)) / 44100.0)
                raise OSError("unreadable")

        process = TwoDeckProcess(MASTER, 12.5)
        results = [self._discovered([MASTER]), self._discovered([second_block])]
        if retry_target is not None:
            results[1].candidates |= {retry_target}
        calls = {"n": 0}

        def discover(_self):
            calls["n"] += 1
            if calls["n"] == 2 and slow:
                import time
                before = len(sink.deck_positions)
                time.sleep(0.1)
                calls["during"] = len(sink.deck_positions) - before
            if calls["n"] == 2 and stay_on_second:
                process.master = second_block
            if calls["n"] == 2 and retry_target is not None:
                process.master = retry_target
            return results.pop(0) if results else self._discovered([second_block])

        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bridge" / "layouts"
            path.mkdir(parents=True)
            (path / "7.2.18.json").write_text(json.dumps(_layout(True)), encoding="utf-8")
            sink = RecordingSink()
            with mock.patch.object(direct_memory, "PAIR_RETRY_SECONDS", 0.05), mock.patch.object(
                DirectMemoryProvider, "_discover", discover
            ), mock.patch.object(
                direct_memory, "ReadOnlyWindowsProcess", lambda name: process
            ):
                provider = DirectMemoryProvider(
                    sink, rekordbox_version="7.2.18", root=Path(root), poll_interval=0.01
                )
                await provider.start()
                # Long enough for the startup discovery, the retry, and polls
                # either side of it.
                await asyncio.sleep(0.35)
                await provider.stop()
        return sink, provider, calls

    async def test_polling_continues_during_slow_retry(self):
        _, _, calls = await self._run_retry(slow=True)
        self.assertGreater(calls["during"], 0)

    async def test_reserved_deck_does_not_stop_pair_retries(self):
        sink, provider, calls = await self._run_retry(stay_on_second=True)
        self.assertGreaterEqual(calls["n"], 3)
        self.assertEqual(provider._state.confirmed_deck_count, 1)
        self.assertEqual(len(provider._state.deck_blocks), 2)
        self.assertGreater(provider._pair_retry_after, 0.05)
        self.assertNotIn(3, sink.tempo_masters)

    async def test_a_retry_keeps_the_deck_it_already_had(self):
        sink, provider, _ = await self._run_retry()
        self.assertEqual(sorted(provider._state.deck_blocks), sorted([MASTER, OTHER]))
        # The deck already earned keeps its number; the new one is appended.
        self.assertEqual(provider._state.deck_of(MASTER), 1)
        self.assertEqual(provider._state.deck_of(OTHER), 2)

    async def test_switch_during_retry_does_not_clear_replacement_identity_twice(self):
        sink, provider, _ = await self._run_retry(retry_target=DECOY)
        self.assertEqual(provider._state.deck_of(DECOY), 1)
        self.assertEqual(provider._state.deck_of(OTHER), 2)
        self.assertIsNone(provider._state.deck_of(MASTER))
        self.assertEqual(sink.invalidated, [1])
        self.assertEqual(sink.identity_resets, [])
        self.assertNotIn(3, sink.tempo_masters)

    async def test_both_decks_then_report_positions(self):
        """What the admin page's "1/2" counts.

        Readiness is one first position sample per adopted deck. While the two
        blocks alternated, only ever one deck could produce one.
        """
        sink, provider, _ = await self._run_retry()
        self.assertEqual({deck for deck, _ in sink.deck_positions}, {1, 2})
        self.assertIn(1, sink.invalidated)

    async def test_a_carried_block_stays_a_valid_master_target(self):
        # Otherwise MASTER moving back onto it reads as the pointer leaving the
        # candidate set, which costs the rediscovery this is meant to avoid.
        _, provider, _ = await self._run_retry()
        self.assertIn(MASTER, provider._state.candidates)

    async def test_a_block_that_no_longer_reads_as_a_transport_is_dropped(self):
        _, provider, _ = await self._run_retry(second_block=DECOY)
        # DECOY answers no transport read in the fake process, and MASTER does,
        # so the carried one is the earned deck and the unreadable one is not.
        self.assertIn(MASTER, provider._state.deck_blocks)
        self.assertEqual(provider._state.deck_of(MASTER), 1)

    async def test_the_retry_backs_off_while_the_partner_stays_missing(self):
        """It used to be timed from the start of a 25s scan against a 45s timer.

        That left twenty seconds of polling per minute, for ever: no positions,
        no MASTER edges, and loads arriving in the blind windows logging
        "no deck moved".
        """
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bridge" / "layouts"
            path.mkdir(parents=True)
            (path / "7.2.18.json").write_text(json.dumps(_layout(True)), encoding="utf-8")
            process = FakeProcess(MASTER, 12.5)
            with mock.patch.object(direct_memory, "PAIR_RETRY_SECONDS", 0.02), mock.patch.object(
                direct_memory, "PAIR_RETRY_MAX_SECONDS", 0.2
            ), mock.patch.object(
                DirectMemoryProvider, "_discover",
                lambda _self: self._discovered([MASTER]),
            ), mock.patch.object(
                direct_memory, "ReadOnlyWindowsProcess", lambda name: process
            ):
                provider = DirectMemoryProvider(
                    RecordingSink(), rekordbox_version="7.2.18",
                    root=Path(root), poll_interval=0.01,
                )
                await provider.start()
                await asyncio.sleep(0.3)
                waited = provider._pair_retry_after
                await provider.stop()
        self.assertGreater(waited, 0.02)
        self.assertLessEqual(waited, 0.2)


class MasterQuorumTests(unittest.TestCase):
    """A lone slot must never move MASTER.

    From the 2026-09-02 long-blend report. With both decks playing, twenty slots
    named deck 2 and one deck-specific referrer stayed on deck 1. Twice the
    twenty briefly read as nothing; ``min(quorum, len(seen))`` collapsed the
    layout's quorum of three to one, the dissenter won 1/1, and MASTER went
    2 -> 1 -> 2 within 107ms — two spurious crossfades. A long mix is simply a
    longer window in which to hit that.
    """

    def _provider(self, root: Path, process) -> DirectMemoryProvider:
        provider = DirectMemoryProvider(
            RecordingSink(), rekordbox_version="7.2.18", root=root
        )
        provider._state = direct_memory._Discovered(
            pid=process.pid,
            candidates=frozenset([MASTER, OTHER]),
            pointer_slots=list(POINTER_SLOTS),
            quorum=3,
            frames_offset=0x10,
            seconds_offset=0x18,
            deck_blocks=[MASTER, OTHER],
        )
        return provider

    class SplitSlots:
        """One static referrer on MASTER, the rest following on OTHER."""

        def __init__(self):
            self.pid = 11120
            self.following = True
            self.closed = False

        def close(self):
            self.closed = True

        def image_path(self):
            return r"C:\Program Files\rekordbox\rekordbox.exe"

        def read(self, address, size):
            if address == POINTER_SLOTS[0]:
                return struct.pack("<Q", MASTER)  # never follows
            if address in POINTER_SLOTS:
                if not self.following:
                    raise OSError("slot momentarily unreadable")
                return struct.pack("<Q", OTHER)
            for block, seconds in ((MASTER, 12.5), (OTHER, 30.0)):
                if address == block + 0x10:
                    return struct.pack("<Q", int(round(seconds * 44100)))
                if address == block + 0x18:
                    return struct.pack("<d", int(round(seconds * 44100)) / 44100.0)
            raise OSError("unreadable")

    def _run_polls(self):
        process = self.SplitSlots()
        with tempfile.TemporaryDirectory() as root, mock.patch.object(
            direct_memory, "ReadOnlyWindowsProcess", lambda name: process
        ):
            provider = self._provider(Path(root), process)
            first = provider._poll()
            process.following = False
            second = provider._poll()
            process.following = True
            third = provider._poll()
        return first, second, third

    def test_the_majority_wins_while_the_slots_are_readable(self):
        first, _, _ = self._run_polls()
        self.assertEqual(first[0], OTHER)

    def test_a_lone_dissenter_does_not_take_master(self):
        _, second, _ = self._run_polls()
        self.assertNotEqual(second[0], MASTER)

    def test_the_established_master_is_held_through_the_weak_sample(self):
        # Reporting "no master" here is nearly as bad: the engine clears MASTER
        # and the next real edge re-publishes it, which is a visible flip too.
        _, second, _ = self._run_polls()
        self.assertEqual(second[0], OTHER)

    def test_both_deck_positions_still_flow_during_a_weak_sample(self):
        _, second, _ = self._run_polls()
        self.assertEqual(sorted(second[1]), sorted([MASTER, OTHER]))

    def test_the_majority_still_wins_afterwards(self):
        _, _, third = self._run_polls()
        self.assertEqual(third[0], OTHER)

    def test_a_real_edge_is_still_followed(self):
        """The following slots move together, so a real change is 19/20, not 1/1."""

        class MovingSlots(MasterQuorumTests.SplitSlots):
            def __init__(self):
                super().__init__()
                self.target = OTHER

            def read(self, address, size):
                if address == POINTER_SLOTS[0]:
                    return struct.pack("<Q", MASTER)
                if address in POINTER_SLOTS:
                    return struct.pack("<Q", self.target)
                return super().read(address, size)

        process = MovingSlots()
        with tempfile.TemporaryDirectory() as root, mock.patch.object(
            direct_memory, "ReadOnlyWindowsProcess", lambda name: process
        ):
            provider = self._provider(Path(root), process)
            self.assertEqual(provider._poll()[0], OTHER)
            process.target = MASTER
            self.assertEqual(provider._poll()[0], MASTER)


class KeepBlocksTests(unittest.TestCase):
    def _state(self, blocks):
        return direct_memory._Discovered(
            pid=1,
            candidates=frozenset(blocks),
            pointer_slots=[],
            quorum=1,
            frames_offset=0x10,
            seconds_offset=0x18,
            deck_blocks=list(blocks),
        )

    def test_unconfirmed_startup_object_does_not_consume_a_third_deck(self):
        state = self._state([OTHER])
        state.keep_blocks({MASTER: 1})
        state._unconfirmed.add(MASTER)
        # The new pointer set selects a second real deck, not the carried seed.
        self.assertEqual(state.adopt(DECOY), 1)
        self.assertEqual(state.numbers(), {OTHER: 2, DECOY: 1})
        self.assertIsNone(state.deck_of(MASTER))

    def test_a_real_carried_deck_reclaims_its_reserved_number(self):
        state = self._state([OTHER])
        state.keep_blocks({MASTER: 1})
        state._unconfirmed.add(MASTER)
        self.assertEqual(state.adopt(MASTER), 1)
        self.assertFalse(state._unconfirmed)
        # Genuine additional decks are still supported after both are confirmed.
        self.assertEqual(state.adopt(DECOY), 3)

    def test_unconfirmed_object_cannot_publish_position(self):
        state = self._state([MASTER, OTHER])
        state._unconfirmed.add(MASTER)
        class Process:
            def read(self, address, size):
                return struct.pack("<d", 1173.747)
        self.assertEqual(
            DirectMemoryProvider._deck_positions(Process(), state, state.deck_blocks),
            {OTHER: 1173.747},
        )

    def test_retry_then_master_edge_replaces_only_unconfirmed_startup_object(self):
        class Process(FakeProcess):
            def read(self, address, size):
                if address in POINTER_SLOTS:
                    return struct.pack("<Q", self.master)
                for block in (MASTER, OTHER, DECOY):
                    if address == block + 0x10:
                        return struct.pack("<Q", 44100 * 75)
                    if address == block + 0x18:
                        return struct.pack("<d", 75.0)
                raise OSError("unreadable")

        process = Process(OTHER, 75.0)
        with tempfile.TemporaryDirectory() as root, mock.patch.object(
            direct_memory, "ReadOnlyWindowsProcess", lambda name: process
        ):
            provider = DirectMemoryProvider(RecordingSink(), rekordbox_version="7.2.18", root=Path(root))
            provider._state = self._state([MASTER])
            provider._state.pid = process.pid
            found = self._state([OTHER])
            found.pid = process.pid
            found.pointer_slots = list(POINTER_SLOTS)
            found.quorum = 3
            found.candidates |= {DECOY}
            self.assertEqual(provider._carry_over_decks(found, {MASTER: 1}), [MASTER])
            provider._state = found
            self.assertEqual(provider._poll(), (OTHER, {OTHER: 75.0}))
            process.master = DECOY
            for _ in range(direct_memory.NEW_DECK_CONFIRMATIONS - 1):
                self.assertEqual(provider._poll()[0], OTHER)
                self.assertIsNone(found.deck_of(DECOY))
            self.assertEqual(provider._poll(), (DECOY, {OTHER: 75.0, DECOY: 75.0}))
            self.assertEqual(found.numbers(), {OTHER: 2, DECOY: 1})
            process.master = OTHER
            self.assertEqual(provider._poll()[0], OTHER)

    def test_the_carried_deck_keeps_its_number_and_the_new_one_is_appended(self):
        state = self._state([OTHER])  # what the retry came back with
        state.keep_blocks({MASTER: 1})  # what it had before
        self.assertEqual(state.deck_of(MASTER), 1)
        self.assertEqual(state.deck_of(OTHER), 2)

    def test_a_block_found_by_both_passes_is_not_duplicated(self):
        state = self._state([MASTER, OTHER])
        state.keep_blocks({})
        self.assertEqual(state.numbers(), {MASTER: 1, OTHER: 2})

    def test_carrying_leaves_no_gap_in_the_numbering(self):
        state = self._state([OTHER])
        state.keep_blocks({MASTER: 1, DECOY: 2})
        self.assertEqual(
            sorted(state.numbers().values()), [1, 2, 3]
        )

    def test_nothing_is_carried_into_a_different_process(self):
        """Heap addresses are valid for one rekordbox process only."""
        with tempfile.TemporaryDirectory() as root:
            provider = DirectMemoryProvider(
                RecordingSink(), rekordbox_version="7.2.18", root=Path(root)
            )
            provider._state = self._state([MASTER])
            found = direct_memory._Discovered(
                pid=44444,
                candidates=frozenset([OTHER]),
                pointer_slots=[],
                quorum=1,
                frames_offset=0x10,
                seconds_offset=0x18,
                deck_blocks=[OTHER],
            )
            carried = provider._carry_over_decks(found, {MASTER: 1})
        self.assertEqual(carried, [])
        self.assertEqual(found.deck_blocks, [OTHER])


class EmptySlotSampleTests(unittest.TestCase):
    """Nothing readable is no evidence, not evidence of no master.

    Measured over one day: 28 moments where every pointer slot read as
    something other than a deck address. All 28 recovered; 26 of them within
    250ms. Each published ``[MASTER] x -> None`` and then ``None -> x`` again,
    with a pair of spurious master_track_changed events and a window in which
    the master deck lost the protection that stops a held name landing on the
    deck that is on air.

    "No master" is still a real state — stopping every deck clears the pointer —
    so it is reported, just not on the strength of a single poll. The two
    genuinely long absences in that day's log lasted 8.9s and 17.2s.
    """

    class SilentSlots:
        """Slots readable but pointing nowhere near a deck, then recovering."""

        def __init__(self):
            self.pid = 11121
            self.silent = False
            self.closed = False

        def close(self):
            self.closed = True

        def image_path(self):
            return r"C:\Program Files\rekordbox\rekordbox.exe"

        def read(self, address, size):
            if address in POINTER_SLOTS:
                return struct.pack("<Q", 0 if self.silent else MASTER)
            for block, seconds in ((MASTER, 12.5), (OTHER, 30.0)):
                if address == block + 0x10:
                    return struct.pack("<Q", int(round(seconds * 44100)))
                if address == block + 0x18:
                    return struct.pack("<d", int(round(seconds * 44100)) / 44100.0)
            raise OSError("unreadable")

    def _provider(self, root: Path, process) -> DirectMemoryProvider:
        provider = DirectMemoryProvider(
            RecordingSink(), rekordbox_version="7.2.18", root=root
        )
        provider._state = direct_memory._Discovered(
            pid=process.pid,
            candidates=frozenset([MASTER, OTHER]),
            pointer_slots=list(POINTER_SLOTS),
            quorum=3,
            frames_offset=0x10,
            seconds_offset=0x18,
            deck_blocks=[MASTER, OTHER],
        )
        return provider

    def _run(self, silence_seconds: float):
        real_monotonic = time.monotonic
        offset = 0.0
        process = self.SilentSlots()
        with tempfile.TemporaryDirectory() as root, mock.patch.object(
            direct_memory, "ReadOnlyWindowsProcess", lambda name: process
        ), mock.patch.object(
            direct_memory.time, "monotonic", lambda: real_monotonic() + offset
        ):
            provider = self._provider(Path(root), process)
            established = provider._poll()
            process.silent = True
            first_silent = provider._poll()
            offset = silence_seconds
            later = provider._poll()
            process.silent = False
            offset = silence_seconds + 0.1
            recovered = provider._poll()
        return established, first_silent, later, recovered

    def test_the_master_is_established_first(self):
        established, _, _, _ = self._run(0.2)
        self.assertEqual(established[0], MASTER)

    def test_a_brief_silence_does_not_drop_the_master(self):
        _, first_silent, later, _ = self._run(0.2)
        self.assertEqual(first_silent[0], MASTER, "not even on the first poll")
        self.assertEqual(later[0], MASTER)

    def test_deck_positions_keep_flowing_through_the_silence(self):
        _, first_silent, _, _ = self._run(0.2)
        self.assertEqual(sorted(first_silent[1]), sorted([MASTER, OTHER]))

    def test_the_master_comes_back_without_an_edge(self):
        _, _, _, recovered = self._run(0.2)
        self.assertEqual(recovered[0], MASTER)

    def test_a_sustained_silence_is_still_reported_as_no_master(self):
        # Both decks stopped is a real state and has to reach the engine.
        _, _, later, _ = self._run(direct_memory.EMPTY_SLOTS_HOLD_SECONDS + 0.5)
        self.assertIsNone(later[0])

    def test_the_hold_covers_every_dropout_measured(self):
        # 26 of the 28 recovered within 250ms; the longest brief one was 383ms.
        self.assertGreaterEqual(direct_memory.EMPTY_SLOTS_HOLD_SECONDS, 0.5)


if __name__ == "__main__":
    unittest.main()
