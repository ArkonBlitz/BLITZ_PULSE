from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

if sys.platform != "win32":
    # These read rekordbox's memory through the Windows API; ``ctypes.wintypes``
    # cannot even be imported elsewhere, so the skip has to precede the import.
    raise unittest.SkipTest("Windows only: reads rekordbox process memory")

# Frame payload after the 16-byte lead-in; a multiple of 8 keeps every slot aligned.
WATCH_PAD = 4096 - 16

from bridge import observation
from bridge.windows_process import (
    MEM_IMAGE,
    MEM_MAPPED,
    MEM_PRIVATE,
    PAGE_EXECUTE_READ,
    PAGE_READONLY,
    PAGE_READWRITE,
    USER_ADDRESS_LIMIT,
    MemoryRegion,
)


def _private(base: int, size: int) -> MemoryRegion:
    return MemoryRegion(base, size, PAGE_READWRITE, MEM_PRIVATE)


class FakeProcess:
    """Stands in for ReadOnlyWindowsProcess; serves bytes from a region map."""

    def __init__(self, layout: list[tuple[MemoryRegion, bytes]]):
        self._layout = layout
        self.pid = 4242

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def image_path(self):
        return r"C:\Program Files\rekordbox\rekordbox.exe"

    def readable_regions(self, *, start_address=0, max_address=USER_ADDRESS_LIMIT):
        for region, _ in self._layout:
            if region.end <= start_address or region.base >= max_address:
                continue
            yield region

    def read(self, address: int, size: int) -> bytes:
        for region, payload in self._layout:
            if region.base <= address < region.end:
                offset = address - region.base
                return payload[offset : offset + size]
        raise OSError("unreadable")


def _patched(layout):
    return mock.patch.object(observation, "ReadOnlyWindowsProcess", lambda name: FakeProcess(layout))


class RegionClassificationTests(unittest.TestCase):
    def test_private_writable_memory_is_the_heap_candidate(self):
        self.assertTrue(_private(0x1000, 0x1000).is_heap_candidate)

    def test_read_only_private_and_mapped_and_image_are_not_heap_candidates(self):
        for region in (
            MemoryRegion(0x1000, 0x1000, PAGE_READONLY, MEM_PRIVATE),
            MemoryRegion(0x1000, 0x1000, PAGE_READWRITE, MEM_MAPPED),
            MemoryRegion(0x1000, 0x1000, PAGE_EXECUTE_READ, MEM_IMAGE),
        ):
            with self.subTest(region=region):
                self.assertFalse(region.is_heap_candidate)

    def test_region_dict_exposes_attributes_only(self):
        payload = _private(0x240896C8000, 0x2000).as_dict()
        self.assertEqual(payload["base"], "0x240896C8000")
        self.assertEqual(payload["type"], "private")
        self.assertTrue(payload["heap_candidate"])


class ScanWindowTests(unittest.TestCase):
    def test_max_address_must_exceed_start_address(self):
        with self.assertRaises(ValueError):
            observation._clamp_window(0x2000, 0x2000)

    def test_window_is_clamped_to_user_address_space(self):
        start, end = observation._clamp_window(0, 1 << 60)
        self.assertEqual((start, end), (0, USER_ADDRESS_LIMIT))


class TextObservationTests(unittest.TestCase):
    def test_match_address_is_reported_without_memory_content(self):
        base = 0x240896C8000
        payload = b"\x00" * 0x40 + "Light colors".encode("utf-8")
        with _patched([(_private(base, len(payload)), payload)]):
            report = observation.find_text_addresses("Light colors")
        self.assertEqual(report["matches"]["utf8"], [f"0x{base + 0x40:X}"])
        self.assertEqual(report["matches"]["utf16le"], [])
        self.assertEqual(report["scan"]["regions_scanned"], 1)
        self.assertEqual(report["match_regions"][0]["matches"], 1)
        self.assertNotIn("Light colors", repr(report))

    def test_non_heap_regions_are_skipped_by_default_and_included_on_request(self):
        base = 0x7FF000000000
        payload = "Light colors".encode("utf-8")
        layout = [(MemoryRegion(base, len(payload), PAGE_READONLY, MEM_IMAGE), payload)]
        with _patched(layout):
            default = observation.find_text_addresses("Light colors")
            widened = observation.find_text_addresses("Light colors", region_filter="all")
        self.assertEqual(default["matches"]["utf8"], [])
        self.assertEqual(default["scan"]["regions_skipped"], 1)
        self.assertEqual(widened["matches"]["utf8"], [f"0x{base:X}"])

    def test_address_window_excludes_regions_outside_the_range(self):
        low, high = 0x10000000, 0x20000000
        payload = "Light colors".encode("utf-8")
        layout = [(_private(low, len(payload)), payload), (_private(high, len(payload)), payload)]
        with _patched(layout):
            report = observation.find_text_addresses(
                "Light colors", start_address=high, max_address=high + 0x1000
            )
        self.assertEqual(report["matches"]["utf8"], [f"0x{high:X}"])

    def test_budget_exhaustion_is_reported_as_truncated(self):
        base = 0x30000000
        payload = b"\x00" * (2 * observation.CHUNK_BYTES)
        with _patched([(_private(base, len(payload)), payload)]):
            report = observation.find_text_addresses("Light colors", max_bytes=1024)
        self.assertTrue(report["scan"]["truncated"])
        self.assertLessEqual(report["scan"]["bytes_scanned"], 1024)

    def test_short_needle_is_rejected(self):
        with self.assertRaises(ValueError):
            observation.find_text_addresses("abc")

    def test_match_cap_limits_results_not_coverage(self):
        needle = "Light colors"
        payload = needle.encode("utf-8") * 2
        layout = [
            (_private(0x30000000, len(payload)), payload),
            (_private(0x40000000, len(payload)), payload),
        ]
        with _patched(layout):
            report = observation.find_text_addresses(needle, max_matches=1)
        self.assertEqual(report["matches_found"]["utf8"], 4)
        self.assertEqual(len(report["matches"]["utf8"]), 1)
        self.assertTrue(report["results_truncated"]["utf8"])
        self.assertEqual(report["scan"]["regions_scanned"], 2)


class MultiNeedleTests(unittest.TestCase):
    def test_one_pass_reports_each_needle_separately(self):
        base = 0x240CA9D0000
        payload = b"\x00" * 16 + "Light colors".encode("utf-8") + b"\x00" * 16 + "Cover mix".encode(
            "utf-8"
        )
        with _patched([(_private(base, len(payload)), payload)]):
            report = observation.find_texts(["Light colors", "Cover mix"])
        first, second = report["needles"]
        self.assertEqual(first["matches"]["utf8"], [f"0x{base + 16:X}"])
        self.assertEqual(second["matches"]["utf8"], [f"0x{base + 44:X}"])
        # A single walk, so both decks are read from the identical heap snapshot.
        self.assertEqual(report["scan"]["regions_scanned"], 1)

    def test_single_needle_wrapper_keeps_the_flat_shape(self):
        base = 0x240CA9D0000
        payload = "Light colors".encode("utf-8")
        with _patched([(_private(base, len(payload)), payload)]):
            report = observation.find_text_addresses("Light colors")
        self.assertEqual(report["matches"]["utf8"], [f"0x{base:X}"])
        self.assertNotIn("needles", report)

    def test_needle_list_limits_are_enforced(self):
        with self.assertRaises(ValueError):
            observation.find_texts([])
        with self.assertRaises(ValueError):
            observation.find_texts(["Light colors", "abc"])


class TitleRecordTests(unittest.TestCase):
    """The adjacency signature separates a record from a plain string hit."""

    def test_offset_prediction_pads_to_four_bytes(self):
        """Observed on real titles; 2-byte padding fits only when L8 % 4 == 2."""
        for length, expected in ((78, 0x50), (38, 0x28), (15, 0x10), (48, 0x34)):
            with self.subTest(length=length):
                self.assertEqual(observation.utf16_offset_for("a" * length), expected)

    def test_a_length_divisible_by_four_distinguishes_the_alignments(self):
        # L8 = 48 is the case that ruled 2-byte padding out: it predicts 0x32.
        self.assertEqual(observation.utf16_offset_for("a" * 48), 0x34)

    def _record(self, title: str) -> bytes:
        u8 = title.encode("utf-8")
        pad = observation.utf16_offset_for(title) - len(u8)
        return u8 + b"\x00" * pad + title.encode("utf-16-le")

    def test_a_record_is_kept_and_a_bare_string_is_not(self):
        title = "Light colors"
        base = 0x240F86E5000
        record = self._record(title)
        # A record, then the same text on its own further along.
        payload = record + b"\x00" * 64 + title.encode("utf-8")
        with _patched([(_private(base, len(payload)), payload)]):
            report = observation.find_title_records([title])
        entry = report["needles"][0]
        self.assertEqual(entry["signature_sites"], [f"0x{base:X}"])
        self.assertEqual(len(entry["matches"]["utf8"]), 2)

    def test_utf16_at_the_wrong_offset_is_rejected(self):
        title = "Light colors"
        base = 0x240F86E5000
        payload = (
            title.encode("utf-8") + b"\x00" * 32 + title.encode("utf-16-le")
        )
        with _patched([(_private(base, len(payload)), payload)]):
            report = observation.find_title_records([title])
        self.assertEqual(report["needles"][0]["signature_sites"], [])


class SurveyTests(unittest.TestCase):
    def test_survey_sizes_the_heap_without_reading_it(self):
        layout = [
            (_private(0x10000000, 0x2000), b""),
            (MemoryRegion(0x20000000, 0x1000, PAGE_EXECUTE_READ, MEM_IMAGE), b""),
        ]
        with _patched(layout):
            report = observation.survey_regions()
        self.assertEqual(report["totals"]["heap_candidate"], {"regions": 1, "bytes": 0x2000})
        self.assertEqual(report["totals"]["image"], {"regions": 1, "bytes": 0x1000})
        self.assertEqual(report["heap_span"]["required_scan_bytes"], 0x2000)
        self.assertEqual(report["heap_span"]["highest"], "0x10002000")


class PointerObservationTests(unittest.TestCase):
    def test_aligned_pointer_reference_is_found(self):
        target = 0x240896C8838
        base = 0x1F0000000
        payload = b"\x11" * 16 + target.to_bytes(8, "little") + b"\x22" * 16
        with _patched([(_private(base, len(payload)), payload)]):
            report = observation.find_pointer_references([target])
        self.assertEqual(report["matches"][f"0x{target:X}"], [f"0x{base + 16:X}"])
        self.assertEqual(report["pointer_size"], 8)

    def test_unaligned_occurrence_is_not_reported(self):
        target = 0x240896C8838
        base = 0x1F0000000
        payload = b"\x11" * 12 + target.to_bytes(8, "little") + b"\x22" * 12
        with _patched([(_private(base, len(payload)), payload)]):
            report = observation.find_pointer_references([target])
        self.assertEqual(report["matches"][f"0x{target:X}"], [])

    def test_exact_pointer_cap_limits_results_not_coverage(self):
        target = 0x240896C8838
        pointer = target.to_bytes(8, "little")
        layout = [
            (_private(0x1F0000000, 32), pointer * 4),
            (_private(0x2F0000000, 32), pointer * 4),
        ]
        with _patched(layout):
            report = observation.find_pointer_references([target], max_matches=1)
        key = f"0x{target:X}"
        self.assertEqual(report["referrers_found"][key], 8)
        self.assertEqual(report["referrers_reported"][key], 1)
        self.assertTrue(report["results_truncated"][key])
        self.assertEqual(len(report["match_regions"]), 2)

    def test_pointer_into_a_range_is_found_with_its_offset(self):
        low, high = 0x240F843F000, 0x240F843F200
        base = 0x1F0000000
        payload = b"\x11" * 16 + (low + 0x118).to_bytes(8, "little") + b"\x22" * 8
        with _patched([(_private(base, len(payload)), payload)]):
            report = observation.find_pointers_into_range(low, high)
        self.assertEqual(len(report["matches"]), 1)
        self.assertEqual(report["matches"][0]["address"], f"0x{base + 16:X}")
        self.assertEqual(report["matches"][0]["target_offset"], 0x118)

    def test_pointer_outside_the_range_is_ignored(self):
        low, high = 0x240F843F000, 0x240F843F200
        base = 0x1F0000000
        payload = b"\x11" * 16 + (high + 8).to_bytes(8, "little") + b"\x22" * 8
        with _patched([(_private(base, len(payload)), payload)]):
            report = observation.find_pointers_into_range(low, high)
        self.assertEqual(report["matches"], [])

    def test_range_match_cap_limits_results_not_coverage(self):
        """Breaking the walk at the cap would skip every higher-addressed region."""
        low, high = 0x240F843F000, 0x240F843F200
        pointer = (low + 8).to_bytes(8, "little")
        layout = [
            (_private(0x1F0000000, 32), pointer * 4),
            (_private(0x2F0000000, 32), pointer * 4),
        ]
        with _patched(layout):
            report = observation.find_pointers_into_range(low, high, max_matches=1)
        self.assertEqual(report["referrers_reported"], 1)
        self.assertEqual(report["referrers_found"], 8)
        self.assertTrue(report["results_truncated"])
        # Both regions must appear; the second one is only reached if the walk continued.
        self.assertEqual(len(report["match_regions"]), 2)

    def test_range_bounds_are_validated(self):
        with self.assertRaises(ValueError):
            observation.find_pointers_into_range(0x2000, 0x1000)
        with self.assertRaises(ValueError):
            observation.find_pointers_into_range(0x1000, 0x1000 + 32 * 1024**2)

    def test_target_outside_user_address_space_is_rejected(self):
        with self.assertRaises(ValueError):
            observation.find_pointer_references([USER_ADDRESS_LIMIT + 1])

    def test_empty_target_list_is_rejected(self):
        with self.assertRaises(ValueError):
            observation.find_pointer_references([])

    def test_pointer_target_limit_covers_a_full_transport_candidate_set(self):
        targets = [0x100000 + index * 0x1000 for index in range(21)]
        with _patched([(_private(0x50000000, 8), b"\x00" * 8)]):
            report = observation.find_pointer_references(targets)
        self.assertEqual(len(report["targets"]), 21)

    def test_pointer_target_limit_is_still_bounded(self):
        targets = [0x100000 + index * 0x1000 for index in range(65)]
        with self.assertRaises(ValueError):
            observation.find_pointer_references(targets)


class WatchWindowTests(unittest.TestCase):
    """The watch pass must name moving slots without ever returning their values."""

    def _watch(self, frames: list[bytes], **kwargs):
        base = 0x240F7972000
        region = _private(base, len(frames[0]))
        state = {"index": 0}

        class Sampler(FakeProcess):
            def read(self, address, size):
                frame = frames[min(state["index"], len(frames) - 1)]
                state["index"] += 1
                offset = address - base
                return frame[offset : offset + size]

        with mock.patch.object(
            observation, "ReadOnlyWindowsProcess", lambda name: Sampler([(region, frames[0])])
        ), mock.patch.object(observation.time, "sleep", lambda _: None):
            return base, observation.watch_window(base, len(frames[0]), **kwargs)

    def _frames(self, values, *, width=8):
        return [
            b"\x00" * 16 + value.to_bytes(width, "little") + b"\x00" * (WATCH_PAD - width)
            for value in values
        ]

    def test_a_monotonically_rising_slot_is_flagged_as_increasing(self):
        base, report = self._watch(self._frames([100, 200, 300, 400]), samples=4, interval=0.02)
        rising = [slot for slot in report["slots"] if slot["strictly_increasing"]]
        self.assertTrue(rising)
        self.assertEqual(rising[0]["address"], f"0x{base + 16:X}")
        self.assertEqual(rising[0]["changes"], 3)

    def test_a_flag_toggling_between_two_values_is_not_increasing(self):
        _, report = self._watch(self._frames([1, 2, 1, 2]), samples=4, interval=0.02)
        toggles = [slot for slot in report["slots"] if slot["distinct_values"] == 2]
        self.assertTrue(toggles)
        self.assertFalse(any(slot["strictly_increasing"] for slot in toggles))

    def test_a_static_window_reports_nothing(self):
        _, report = self._watch(self._frames([7, 7, 7, 7]), samples=4, interval=0.02)
        self.assertEqual(report["slots_changed"], 0)
        self.assertEqual(report["blocks_changed"], 0)

    def test_no_slot_value_appears_anywhere_in_the_report(self):
        marker = 0xDEADBEEFCAFE1234
        _, report = self._watch(
            self._frames([marker, marker + 1, marker + 2, marker + 3]), samples=4, interval=0.02
        )
        self.assertNotIn(f"{marker:X}", json.dumps(report).upper())

    def test_window_bounds_and_alignment_are_enforced(self):
        with self.assertRaises(ValueError):
            observation.watch_window(0x1000, observation.WATCH_WINDOW_MAX + 1)
        with self.assertRaises(ValueError):
            observation.watch_window(0x1004, 4096)
        with self.assertRaises(ValueError):
            observation.watch_window(0x1000, 4096, samples=1)
        with self.assertRaises(ValueError):
            observation.watch_window(0x1000, 4096, interval=99.0)


class TransportBlockTests(unittest.TestCase):
    """Discovery by self-consistency: frames / rate == seconds, at rest."""

    def _payload(self, frames: int, seconds: float, *, lead: int = 16) -> bytes:
        import struct

        body = struct.pack("<Qd", frames, seconds)
        return b"\x00" * lead + body + b"\x00" * 32

    def _find(self, payload: bytes, base=0x240F843F100, **kwargs):
        with _patched([(_private(base, len(payload)), payload)]):
            return observation.find_transport_blocks(**kwargs)

    def test_a_consistent_frames_seconds_pair_is_found(self):
        base = 0x240F843F100
        report = self._find(self._payload(44100 * 90, 90.0))
        self.assertEqual(len(report["matches"]), 1)
        found = report["matches"][0]
        self.assertEqual(found["frames_address"], f"0x{base + 16:X}")
        self.assertEqual(found["seconds_address"], f"0x{base + 24:X}")
        self.assertEqual(found["sample_rate"], 44100.0)

    def test_48000_is_matched_too(self):
        report = self._find(self._payload(48000 * 30, 30.0))
        self.assertEqual([m["sample_rate"] for m in report["matches"]], [48000.0])

    def test_an_inconsistent_pair_is_rejected(self):
        # Right shape, wrong arithmetic: the counter does not match the seconds.
        self.assertEqual(self._find(self._payload(44100 * 90, 12.5))["matches"], [])

    def test_zero_and_out_of_range_positions_are_rejected(self):
        for frames, seconds in ((0, 0.0), (44100, 1.0)):
            with self.subTest(seconds=seconds):
                report = self._find(self._payload(frames, seconds), min_seconds=5.0)
                self.assertEqual(report["matches"], [])

    def test_non_finite_seconds_never_matches(self):
        import struct

        payload = b"\x00" * 16 + struct.pack("<Q", 44100) + struct.pack("<d", float("nan"))
        self.assertEqual(self._find(payload + b"\x00" * 32)["matches"], [])

    def test_no_counter_or_seconds_value_appears_in_the_report(self):
        frames, seconds = 44100 * 1234, 1234.0
        report = self._find(self._payload(frames, seconds))
        blob = json.dumps(report)
        self.assertNotIn(str(frames), blob)
        self.assertNotIn("1234.0", blob)

    def test_packed_cue_arrays_are_dropped_by_the_isolation_filter(self):
        """Cue/beat-grid entries match the arithmetic but sit at a constant stride."""
        import struct

        base = 0x2408964D000
        stride = 0x180
        payload = bytearray(b"\x00" * (stride * 4))
        for index in range(4):
            struct.pack_into("<Qd", payload, index * stride, 44100 * (index + 10), index + 10.0)
        with _patched([(_private(base, len(payload)), bytes(payload))]):
            loose = observation.find_transport_blocks()
            tight = observation.find_transport_blocks(min_neighbour_distance=0x1000)
        self.assertEqual(len(loose["matches"]), 4)
        self.assertEqual(loose["matches"][0]["region_matches"], 4)
        self.assertEqual(loose["matches"][0]["nearest_neighbour"], stride)
        self.assertEqual(tight["matches"], [])
        self.assertEqual(tight["matches_before_isolation"], 4)

    def test_sparse_region_union_prevents_close_candidates_from_being_lost(self):
        import struct

        base = 0x2408964D000
        stride = 0x180
        payload = bytearray(b"\x00" * (stride * 4))
        for index in range(4):
            struct.pack_into("<Qd", payload, index * stride, 44100 * (index + 10), index + 10.0)
        with _patched([(_private(base, len(payload)), bytes(payload))]):
            report = observation.find_transport_blocks(
                min_neighbour_distance=0x1000,
                max_sparse_region_matches=4,
            )
        self.assertEqual(report["matches_found_after_filter"], 4)
        self.assertEqual(len(report["matches"]), 4)

    def test_a_lone_block_survives_the_isolation_filter(self):
        report = self._find(self._payload(44100 * 90, 90.0), min_neighbour_distance=0x1000)
        self.assertEqual(len(report["matches"]), 1)
        self.assertIsNone(report["matches"][0]["nearest_neighbour"])
        self.assertEqual(report["matches"][0]["region_matches"], 1)

    def test_match_cap_limits_results_not_coverage(self):
        payload = self._payload(44100 * 90, 90.0)
        layout = [
            (_private(0x240F843F100, len(payload)), payload),
            (_private(0x250F843F100, len(payload)), payload),
        ]
        with _patched(layout):
            report = observation.find_transport_blocks(
                min_neighbour_distance=0x1000, max_matches=1
            )
        self.assertEqual(report["matches_before_isolation"], 2)
        self.assertEqual(report["matches_found_after_isolation"], 2)
        self.assertEqual(report["matches_reported"], 1)
        self.assertTrue(report["results_truncated"])
        self.assertEqual(report["scan"]["regions_scanned"], 2)

    def test_candidate_watch_reports_motion_shape_without_values(self):
        import struct

        base = 0x240F843F110
        frames = [44100 * 90 + 4410 * index for index in range(6)]
        payloads = [struct.pack("<Qd", value, value / 44100) for value in frames]

        class Sampler(FakeProcess):
            def __init__(self):
                super().__init__([(_private(base, 16), payloads[0])])
                self._index = 0

            def read(self, address, size):
                payload = payloads[self._index]
                self._index += 1
                return payload

        times = iter([0.0, 0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.5])
        candidate = {
            "frames_address": f"0x{base:X}",
            "seconds_address": f"0x{base + 8:X}",
            "sample_rate": 44100.0,
        }
        with mock.patch.object(
            observation, "ReadOnlyWindowsProcess", lambda name: Sampler()
        ), mock.patch.object(observation.time, "sleep", lambda _: None), mock.patch.object(
            observation.time, "monotonic", lambda: next(times)
        ):
            report = observation.watch_transport_candidates(
                [candidate], samples=6, interval=0.1, expected_pid=4242
            )
        self.assertEqual(report["rising_candidates"], 1)
        self.assertTrue(report["candidates"][0]["rising_position"])
        blob = json.dumps(report)
        self.assertNotIn(str(frames[0]), blob)
        self.assertNotIn(str(frames[-1]), blob)

    def test_candidate_watch_allows_full_discovery_follow_up(self):
        candidate = {
            "frames_address": "0x1000",
            "seconds_address": "0x1008",
            "sample_rate": 44100.0,
        }
        with self.assertRaisesRegex(ValueError, "between 1 and 512"):
            observation.watch_transport_candidates([candidate] * 513)

    def test_parameters_are_validated(self):
        with self.assertRaises(ValueError):
            observation.find_transport_blocks(sample_rates=())
        with self.assertRaises(ValueError):
            observation.find_transport_blocks(min_neighbour_distance=-1)
        with self.assertRaises(ValueError):
            observation.find_transport_blocks(max_sparse_region_matches=0)
        with self.assertRaises(ValueError):
            observation.find_transport_blocks(relative_tolerance=0)
        with self.assertRaises(ValueError):
            observation.find_transport_blocks(min_seconds=10.0, max_seconds=1.0)


class StaticWindowComparisonTests(unittest.TestCase):
    def test_only_relations_and_offsets_are_reported(self):
        import struct

        first, second = 0x50001000, 0x60001000
        marker_a = 0xDEADBEEF
        marker_b = 0xCAFEBABE
        radius = 0x40
        payload_a = bytearray(b"\x00" * (radius * 2))
        payload_b = bytearray(b"\x00" * (radius * 2))
        struct.pack_into("<I", payload_a, radius + 4, marker_a)
        struct.pack_into("<I", payload_b, radius + 4, marker_b)
        layout = [
            (_private(first - radius, radius * 2), bytes(payload_a)),
            (_private(second - radius, radius * 2), bytes(payload_b)),
        ]
        with _patched(layout), mock.patch.object(observation.time, "sleep", lambda _: None):
            report = observation.compare_static_windows(
                [first, second], radius=radius, samples=3, expected_pid=4242
            )
        match = next(
            item
            for item in report["differences"]
            if item["width"] == "u32" and item["offset_from_anchor"] == 4
        )
        self.assertEqual(match["order"], "anchor_2_lower")
        blob = json.dumps(report).upper()
        self.assertNotIn(f"{marker_a:X}", blob)
        self.assertNotIn(f"{marker_b:X}", blob)


class StateSignatureTests(unittest.TestCase):
    def test_alternating_state_signature_reports_no_values_and_chance_baseline(self):
        import struct

        base = 0x5000
        marker_a = 0x13572468
        marker_b = 0x24681357
        payloads = {}
        for state, marker in (("master_1", marker_a), ("master_2", marker_b)):
            payload = bytearray(b"\x00" * 0x20)
            struct.pack_into("<I", payload, 8, marker)
            payloads[state] = bytes(payload)

        class StateProcess(FakeProcess):
            def __init__(self):
                super().__init__([(_private(base, 0x20), payloads["master_1"])])
                self.state = "master_1"

            def read(self, address, size):
                offset = address - base
                return payloads[self.state][offset : offset + size]

        process = StateProcess()

        def prepare(_index, state):
            process.state = state

        with mock.patch.object(
            observation, "ReadOnlyWindowsProcess", lambda name: process
        ), mock.patch.object(observation.time, "sleep", lambda _: None):
            report = observation.watch_state_signatures(
                [(base, 0x20)],
                [
                    "master_2",
                    "master_2",
                    "master_1",
                    "master_2",
                    "master_1",
                    "master_1",
                    "master_2",
                    "master_1",
                ],
                prepare,
                samples_per_phase=3,
            )

        match = next(
            item
            for item in report["matches"]
            if item["address"] == f"0x{base + 8:X}" and item["width"] == "u32"
        )
        self.assertEqual(
            match["state_signature"],
            "master_2_master_2_master_1_master_2_master_1_master_1_master_2_master_1",
        )
        self.assertEqual(report["uniform_phase_partitions"], 35)
        self.assertEqual(report["enrichment_ratio"], 35.0)
        blob = json.dumps(report).upper()
        self.assertNotIn(f"{marker_a:X}", blob)
        self.assertNotIn(f"{marker_b:X}", blob)
        self.assertNotIn(str(marker_a), blob)
        self.assertNotIn(str(marker_b), blob)

    def test_state_result_cap_does_not_limit_slots_tested(self):
        base = 0x6000
        payloads = {
            "a": b"\x11" * 0x20,
            "b": b"\x22" * 0x20,
        }

        class StateProcess(FakeProcess):
            def __init__(self):
                super().__init__([(_private(base, 0x20), payloads["a"])])
                self.state = "a"

            def read(self, address, size):
                return payloads[self.state][:size]

        process = StateProcess()

        def prepare(_index, state):
            process.state = state

        with mock.patch.object(
            observation, "ReadOnlyWindowsProcess", lambda name: process
        ), mock.patch.object(observation.time, "sleep", lambda _: None):
            report = observation.watch_state_signatures(
                [(base, 0x20)], ["a", "b", "a", "b", "a"], prepare, max_results=1
            )
        self.assertGreater(report["signature_matches_found"], 1)
        self.assertEqual(report["signature_matches_reported"], 1)
        self.assertTrue(report["results_truncated"])
        self.assertEqual(report["slots_tested"], 60)

    def test_result_cap_does_not_stop_offset_enumeration(self):
        first, second = 0x50001000, 0x60001000
        radius = 0x40
        layout = [
            (_private(first - radius, radius * 2), b"\x11" * (radius * 2)),
            (_private(second - radius, radius * 2), b"\x22" * (radius * 2)),
        ]
        with _patched(layout), mock.patch.object(observation.time, "sleep", lambda _: None):
            report = observation.compare_static_windows(
                [first, second], radius=radius, samples=3, max_results=1
            )
        self.assertGreater(report["stable_differences_found"], 1)
        self.assertEqual(report["stable_differences_reported"], 1)
        self.assertTrue(report["results_truncated"])


class PointerCountTests(unittest.TestCase):
    """Counts for many targets at once; no addresses, so no content either."""

    BASE = 0x279E7556000

    def test_each_target_gets_its_own_count(self):
        import struct

        deck_a, deck_b = 0x279E7592AE0, 0x279EEBF7A10
        payload = bytearray(0x100)
        for offset in (0x00, 0x20, 0x40):
            struct.pack_into("<Q", payload, offset, deck_a)
        struct.pack_into("<Q", payload, 0x60, deck_b)
        with _patched([(_private(self.BASE, len(payload)), bytes(payload))]):
            report = observation.count_pointer_references([deck_a, deck_b])
        self.assertEqual(report["counts"][f"0x{deck_a:X}"], 3)
        self.assertEqual(report["counts"][f"0x{deck_b:X}"], 1)
        self.assertEqual(report["targets_tested"], 2)

    def test_a_target_with_no_referrer_is_reported_as_zero(self):
        with _patched([(_private(self.BASE, 0x80), b"\x00" * 0x80)]):
            report = observation.count_pointer_references([0x279E7592AE0])
        self.assertEqual(report["counts"]["0x279E7592AE0"], 0)
        self.assertFalse(report["scan"]["truncated"])

    def test_invalid_targets_are_rejected(self):
        for targets in ([], [0], [observation.USER_ADDRESS_LIMIT + 1]):
            with self.subTest(targets=targets), self.assertRaises(ValueError):
                observation.count_pointer_references(targets)


class TransportProbeTests(unittest.TestCase):
    """The rule applied to named bases, including the deck resting at zero."""

    BASE = 0x279E7556000

    def _layout(self, entries: list[tuple[int, int, float]]):
        import struct

        payload = bytearray(0x400)
        for offset, frames, seconds in entries:
            struct.pack_into("<Q", payload, offset + 0x10, frames)
            struct.pack_into("<d", payload, offset + 0x18, seconds)
        return [(_private(self.BASE, len(payload)), bytes(payload))]

    def test_a_consistent_pair_is_a_candidate_with_its_rate(self):
        frames = 441000
        with _patched(self._layout([(0x100, frames, frames / 44100.0)])):
            report = observation.probe_transport_candidates([self.BASE + 0x100])
        row = report["candidates"][0]
        self.assertEqual(row["base"], f"0x{self.BASE + 0x100:X}")
        self.assertEqual(row["sample_rate"], 44100.0)
        self.assertFalse(row["at_zero"])

    def test_a_deck_resting_at_zero_is_kept_and_flagged(self):
        with _patched(self._layout([(0x100, 0, 0.0)])):
            report = observation.probe_transport_candidates([self.BASE + 0x100])
        self.assertEqual(report["candidates_at_zero"], 1)
        self.assertTrue(report["candidates"][0]["at_zero"])
        self.assertIsNone(report["candidates"][0]["sample_rate"])

    def test_an_inconsistent_pair_is_rejected(self):
        with _patched(self._layout([(0x100, 441000, 3.0)])):
            report = observation.probe_transport_candidates([self.BASE + 0x100])
        self.assertEqual(report["candidates_found"], 0)

    def test_a_non_finite_or_negative_seconds_value_is_rejected(self):
        import struct

        for seconds in (float("nan"), float("inf"), -1.0):
            payload = bytearray(0x400)
            struct.pack_into("<Q", payload, 0x110, 441000)
            struct.pack_into("<d", payload, 0x118, seconds)
            with self.subTest(seconds=seconds), _patched(
                [(_private(self.BASE, len(payload)), bytes(payload))]
            ):
                report = observation.probe_transport_candidates([self.BASE + 0x100])
            self.assertEqual(report["candidates_found"], 0)

    def test_report_carries_no_position_value(self):
        frames = 1234567
        with _patched(self._layout([(0x100, frames, frames / 44100.0)])):
            report = observation.probe_transport_candidates([self.BASE + 0x100])
        blob = json.dumps(report).upper()
        self.assertNotIn(f"{frames:X}", blob)
        self.assertNotIn(str(frames), blob)


class IntegerValueScanTests(unittest.TestCase):
    """Database ids located in memory: addresses out, the scanned bytes never."""

    BASE = 0x279C9370000
    TRACK_ID = 167539139
    OTHER_ID = 176934434

    def _layout(self, entries: list[tuple[int, int, str]], size: int = 0x200):
        import struct

        payload = bytearray(size)
        for offset, value, width in entries:
            struct.pack_into("<I" if width == "u32" else "<Q", payload, offset, value)
        return [(_private(self.BASE, size), bytes(payload))]

    def test_an_id_is_found_at_both_widths_and_named(self):
        layout = self._layout(
            [(0x20, self.TRACK_ID, "u32"), (0x40, self.OTHER_ID, "u64")]
        )
        with _patched(layout):
            report = observation.find_integer_values(
                {"deck1_track_id": self.TRACK_ID, "deck2_track_id": self.OTHER_ID}
            )
        self.assertEqual(
            report["matches"]["deck1_track_id"]["u32"], [f"0x{self.BASE + 0x20:X}"]
        )
        self.assertEqual(
            report["matches"]["deck2_track_id"]["u64"], [f"0x{self.BASE + 0x40:X}"]
        )
        # The u64 write leaves its low four bytes readable as the same u32.
        self.assertEqual(
            report["matches"]["deck2_track_id"]["u32"], [f"0x{self.BASE + 0x40:X}"]
        )

    def test_result_cap_limits_what_is_kept_not_what_is_scanned(self):
        entries = [(0x20 + index * 0x20, self.TRACK_ID, "u32") for index in range(4)]
        with _patched(self._layout(entries)):
            report = observation.find_integer_values(
                {"track": self.TRACK_ID}, widths=("u32",), max_matches=1
            )
        self.assertEqual(report["values_found"]["track"]["u32"], 4)
        self.assertEqual(report["values_reported"]["track"]["u32"], 1)
        self.assertTrue(report["results_truncated"]["track"]["u32"])
        self.assertFalse(report["scan"]["truncated"])

    def test_a_value_too_large_for_a_width_is_skipped_not_wrapped(self):
        big = (1 << 40) + 7
        with _patched(self._layout([(0x20, big, "u64")])):
            report = observation.find_integer_values({"big": big}, widths=("u32", "u64"))
        self.assertEqual(report["values_found"]["big"]["u32"], 0)
        self.assertEqual(report["values_found"]["big"]["u64"], 1)

    def test_invalid_arguments_are_rejected(self):
        for kwargs in (
            {"targets": {}},
            {"targets": {"a": -1}},
            {"targets": {"a": 1}, "widths": ()},
            {"targets": {"a": 1}, "widths": ("u16",)},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                observation.find_integer_values(**kwargs)

    def test_report_carries_no_neighbouring_content(self):
        marker = 0x5EC7E7
        with _patched(self._layout([(0x20, self.TRACK_ID, "u32"), (0x60, marker, "u32")])):
            report = observation.find_integer_values(
                {"track": self.TRACK_ID}, widths=("u32",)
            )
        blob = json.dumps(report).upper()
        self.assertNotIn(f"{marker:X}", blob)


class ScalarStateClassificationTests(unittest.TestCase):
    """A slot naming one deck's track per MASTER state, with no value disclosed."""

    BASE = 0x8000
    ID_A = 167539139
    ID_B = 176934434
    SECRET = 0x0BADF00D
    PHASES = ["master_1", "master_2", "master_2", "master_1", "master_2", "master_1"]

    def _run(self, values_by_state, slots, known, **kwargs):
        import struct

        size = 0x40
        payloads = {}
        for state, entries in values_by_state.items():
            payload = bytearray(size)
            for offset, value, width in entries:
                struct.pack_into("<I" if width == "u32" else "<Q", payload, offset, value)
            payloads[state] = bytes(payload)

        class StateProcess(FakeProcess):
            def __init__(self, outer):
                super().__init__([(_private(outer.BASE, size), payloads[outer.PHASES[0]])])
                self.state = outer.PHASES[0]
                self._outer = outer

            def read(self, address, read_size):
                offset = address - self._outer.BASE
                return payloads[self.state][offset : offset + read_size]

        process = StateProcess(self)

        def prepare(_index, state):
            process.state = state

        with mock.patch.object(
            observation, "ReadOnlyWindowsProcess", lambda name: process
        ), mock.patch.object(observation.time, "sleep", lambda _: None):
            return observation.classify_scalar_state_targets(
                slots, known, self.PHASES, prepare, **kwargs
            )

    def test_a_slot_naming_the_master_deck_track_is_reported(self):
        report = self._run(
            {
                "master_1": [(0x10, self.ID_A, "u32"), (0x20, self.SECRET, "u32")],
                "master_2": [(0x10, self.ID_B, "u32"), (0x20, self.SECRET, "u32")],
            },
            [{"address": self.BASE + 0x10, "width": "u32"},
             {"address": self.BASE + 0x20, "width": "u32"}],
            {"track_a": self.ID_A, "track_b": self.ID_B},
        )
        following, constant = report["results"]
        self.assertEqual(
            following["state_labels"], {"master_1": "track_a", "master_2": "track_b"}
        )
        self.assertTrue(following["selects_known_values_per_state"])
        self.assertEqual(constant["phase_labels"], ["other"] * 6)
        self.assertTrue(constant["constant"])
        self.assertEqual(report["slots_selecting_known_values_per_state"], 1)
        blob = json.dumps(report).upper()
        self.assertNotIn(f"{self.SECRET:X}", blob)
        self.assertNotIn(str(self.SECRET), blob)

    def test_widths_are_read_independently(self):
        report = self._run(
            {
                "master_1": [(0x10, self.ID_A, "u64")],
                "master_2": [(0x10, self.ID_B, "u64")],
            },
            [{"address": self.BASE + 0x10, "width": "u64"}],
            {"track_a": self.ID_A, "track_b": self.ID_B},
        )
        self.assertTrue(report["results"][0]["selects_known_values_per_state"])

    def test_misaligned_and_reserved_inputs_are_rejected(self):
        slot = [{"address": self.BASE + 0x10, "width": "u32"}]
        for slots, known in (
            ([{"address": self.BASE + 2, "width": "u32"}], {"a": 1}),
            ([{"address": self.BASE, "width": "u16"}], {"a": 1}),
            (slot, {}),
            (slot, {"other": 1}),
            (slot, {"a": 1, "b": 1}),
        ):
            with self.subTest(slots=slots, known=known), self.assertRaises(ValueError):
                observation.classify_scalar_state_targets(
                    slots, known, self.PHASES, lambda *_: None
                )


class SelfReferentialSlotTests(unittest.TestCase):
    """A field pointing at its own object base, found without knowing any value."""

    BASE = 0x279E7556000

    def _layout(self, objects: list[tuple[int, int]], size: int = 0x400):
        """objects: (offset of the object base, delta of its self-pointer)."""
        import struct

        payload = bytearray(size)
        for object_offset, delta in objects:
            struct.pack_into(
                "<Q", payload, object_offset + delta, self.BASE + object_offset
            )
        return [(_private(self.BASE, size), bytes(payload))]

    def test_a_self_pointer_is_found_and_named_against_a_known_base(self):
        layout = self._layout([(0x100, 0xA0), (0x200, 0xA0)])
        with _patched(layout):
            report = observation.find_self_referential_slots(
                deltas=[0xA0],
                known_bases={"deck1_block": self.BASE + 0x100},
            )
        self.assertEqual(report["slots_found"]["0xA0"], 2)
        self.assertEqual(
            report["matches"]["0xA0"],
            [f"0x{self.BASE + 0x1A0:X}", f"0x{self.BASE + 0x2A0:X}"],
        )
        self.assertEqual(report["known_bases_matched"], 1)
        hit = report["known_base_hits"][0]
        self.assertEqual(hit["label"], "deck1_block")
        self.assertEqual(hit["slot_address"], f"0x{self.BASE + 0x1A0:X}")
        self.assertEqual(hit["delta"], 0xA0)

    def test_the_histogram_separates_a_distinctive_offset_from_a_common_shape(self):
        objects = [(0x100 + index * 0x20, 0x8) for index in range(8)]
        objects.append((0x300, 0xA0))
        with _patched(self._layout(objects)):
            report = observation.find_self_referential_slots(deltas=[0xA0], max_delta=0x200)
        histogram = {row["delta_hex"]: row["slots"] for row in report["delta_histogram"]}
        self.assertEqual(histogram["0x8"], 8)
        self.assertEqual(histogram["0xA0"], 1)
        self.assertEqual(report["self_referential_slots_total"], 9)

    def test_a_forward_pointer_is_not_mistaken_for_a_self_reference(self):
        import struct

        payload = bytearray(0x400)
        # The slot at +0x100 points forward to +0x200; unsigned wrap must not
        # turn that into a small delta.
        struct.pack_into("<Q", payload, 0x100, self.BASE + 0x200)
        with _patched([(_private(self.BASE, 0x400), bytes(payload))]):
            report = observation.find_self_referential_slots(deltas=[0xA0])
        self.assertEqual(report["self_referential_slots_total"], 0)
        self.assertEqual(report["slots_found"]["0xA0"], 0)

    def test_result_cap_limits_what_is_kept_not_what_is_scanned(self):
        objects = [(0x100 + index * 0x100, 0xA0) for index in range(3)]
        with _patched(self._layout(objects, size = 0x400 + 0x200)):
            report = observation.find_self_referential_slots(deltas=[0xA0], max_matches=1)
        self.assertEqual(report["slots_found"]["0xA0"], 3)
        self.assertEqual(report["slots_reported"]["0xA0"], 1)
        self.assertTrue(report["results_truncated"]["0xA0"])
        self.assertFalse(report["scan"]["truncated"])

    def test_zero_slots_are_not_counted_as_self_references(self):
        with _patched([(_private(self.BASE, 0x400), b"\x00" * 0x400)]):
            report = observation.find_self_referential_slots(deltas=[0xA0], max_delta=0x1000)
        self.assertEqual(report["self_referential_slots_total"], 0)

    def test_invalid_deltas_are_rejected(self):
        for kwargs in (
            {"deltas": []},
            {"deltas": [0xA1]},
            {"deltas": [-8]},
            {"deltas": [0x2000], "max_delta": 0x1000},
            {"deltas": [0xA0], "max_delta": 0x12},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                observation.find_self_referential_slots(**kwargs)

    def test_report_carries_no_memory_content(self):
        marker = 0x1234ABCD5678
        import struct

        payload = bytearray(0x400)
        struct.pack_into("<Q", payload, 0x1A0, self.BASE + 0x100)
        struct.pack_into("<Q", payload, 0x300, marker)
        with _patched([(_private(self.BASE, 0x400), bytes(payload))]):
            report = observation.find_self_referential_slots(deltas=[0xA0])
        blob = json.dumps(report).upper()
        self.assertNotIn(f"{marker:X}", blob)


class PointerStateClassificationTests(unittest.TestCase):
    """A pointer slot is reduced to the name of what it selects, never a value."""

    BASE = 0x7000
    DECK1_BLOCK = 0x279E7592AE0
    DECK2_BLOCK = 0x279EEBF7A10
    UNKNOWN_A = 0x1122334455667788
    UNKNOWN_B = 0x8877665544332218
    PHASES = ["master_2", "master_2", "master_1", "master_2", "master_1"]

    def _run(self, values_by_state: dict[str, list[int]], **kwargs):
        """values_by_state maps a state to the value of each consecutive slot."""
        import struct

        slot_count = len(next(iter(values_by_state.values())))
        size = slot_count * 8
        payloads = {}
        for state, values in values_by_state.items():
            payload = bytearray(size)
            for index, value in enumerate(values):
                struct.pack_into("<Q", payload, index * 8, value)
            payloads[state] = bytes(payload)

        class StateProcess(FakeProcess):
            def __init__(self, outer):
                super().__init__([(_private(outer.BASE, size), payloads[outer.PHASES[0]])])
                self.state = outer.PHASES[0]
                self._outer = outer

            def read(self, address, read_size):
                offset = address - self._outer.BASE
                return payloads[self.state][offset : offset + read_size]

        process = StateProcess(self)

        def prepare(_index, state):
            process.state = state

        with mock.patch.object(
            observation, "ReadOnlyWindowsProcess", lambda name: process
        ), mock.patch.object(observation.time, "sleep", lambda _: None):
            return observation.classify_pointer_state_targets(
                [self.BASE + index * 8 for index in range(slot_count)],
                {"deck1_block": self.DECK1_BLOCK, "deck2_block": self.DECK2_BLOCK},
                {"deck2_region": (self.DECK2_BLOCK - 0x1000, 0x4000)},
                self.PHASES,
                prepare,
                **kwargs,
            )

    def test_a_slot_that_retargets_with_the_state_is_named_per_state(self):
        report = self._run(
            {
                "master_1": [self.DECK1_BLOCK, self.DECK2_BLOCK],
                "master_2": [self.DECK2_BLOCK, self.DECK2_BLOCK],
            }
        )
        following, constant = report["results"]
        self.assertEqual(
            following["state_labels"], {"master_2": "deck2_block", "master_1": "deck1_block"}
        )
        self.assertTrue(following["selects_known_addresses_per_state"])
        self.assertEqual(following["distinct_values"], 2)
        self.assertTrue(constant["constant"])
        self.assertFalse(constant["selects_a_distinct_label_per_state"])
        self.assertEqual(report["slots_selecting_known_addresses_per_state"], 1)
        self.assertEqual(report["slots_constant"], 1)

    def test_inverted_polarity_is_reported_rather_than_missed(self):
        report = self._run(
            {
                "master_1": [self.DECK2_BLOCK],
                "master_2": [self.DECK1_BLOCK],
            }
        )
        row = report["results"][0]
        self.assertEqual(
            row["state_labels"], {"master_2": "deck1_block", "master_1": "deck2_block"}
        )
        self.assertTrue(row["selects_known_addresses_per_state"])

    def test_a_neighbouring_field_of_a_known_object_reports_its_offset(self):
        report = self._run(
            {
                "master_1": [self.DECK2_BLOCK + 0x10],
                "master_2": [self.DECK1_BLOCK],
            }
        )
        row = report["results"][0]
        self.assertEqual(row["state_labels"]["master_1"], "in:deck2_region")
        self.assertEqual(row["state_labels"]["master_2"], "deck1_block")
        self.assertEqual(set(row["phase_range_offsets"]) - {None}, {0x1010})
        self.assertFalse(row["selects_known_addresses_per_state"])

    def test_alternation_between_unknown_values_is_a_shape_without_the_values(self):
        report = self._run(
            {
                "master_1": [self.UNKNOWN_A],
                "master_2": [self.UNKNOWN_B],
            }
        )
        row = report["results"][0]
        self.assertEqual(row["phase_labels"], ["other"] * 5)
        self.assertEqual(row["phase_value_identity"], [0, 0, 1, 0, 1])
        self.assertFalse(row["selects_a_distinct_label_per_state"])
        blob = json.dumps(report).upper()
        for marker in (self.UNKNOWN_A, self.UNKNOWN_B):
            self.assertNotIn(f"{marker:X}", blob)
            self.assertNotIn(str(marker), blob)

    def test_an_unknown_pointer_is_resolved_to_the_region_it_points_into(self):
        # The value is inside the fake process's own region, so it is an address
        # in that process and is reported as one.
        # Two slots so the fake region spans far enough to contain the target.
        report = self._run(
            {
                "master_1": [self.BASE + 8, 0],
                "master_2": [self.DECK1_BLOCK, 0],
            },
            resolve_regions=True,
        )
        row = report["results"][0]
        self.assertEqual(row["state_labels"]["master_1"], f"region:0x{self.BASE:X}")
        self.assertEqual(row["state_labels"]["master_2"], "deck1_block")
        self.assertEqual(set(row["phase_range_offsets"]) - {None}, {8})
        self.assertTrue(report["regions_resolved"])

    def test_a_value_outside_every_region_is_never_disclosed(self):
        report = self._run(
            {"master_1": [self.UNKNOWN_A], "master_2": [self.UNKNOWN_B]},
            resolve_regions=True,
        )
        row = report["results"][0]
        self.assertEqual(row["phase_labels"], ["other"] * 5)
        blob = json.dumps(report).upper()
        for marker in (self.UNKNOWN_A, self.UNKNOWN_B):
            self.assertNotIn(f"{marker:X}", blob)

    def test_a_slot_that_moves_within_a_state_is_unstable_not_a_selection(self):
        import struct

        payload = bytearray(8)
        struct.pack_into("<Q", payload, 0, self.DECK1_BLOCK)

        class DriftingProcess(FakeProcess):
            def __init__(self, outer):
                super().__init__([(_private(outer.BASE, 8), bytes(payload))])
                self.reads = 0
                self._outer = outer

            def read(self, address, read_size):
                self.reads += 1
                return struct.pack("<Q", self._outer.DECK1_BLOCK + self.reads)[:read_size]

        process = DriftingProcess(self)
        with mock.patch.object(
            observation, "ReadOnlyWindowsProcess", lambda name: process
        ), mock.patch.object(observation.time, "sleep", lambda _: None):
            report = observation.classify_pointer_state_targets(
                [self.BASE],
                {"deck1_block": self.DECK1_BLOCK},
                {},
                self.PHASES,
                lambda _index, _state: None,
            )
        row = report["results"][0]
        self.assertEqual(row["phase_labels"], ["unstable"] * 5)
        self.assertFalse(row["labels_consistent_per_state"])

    def test_misaligned_slots_and_reserved_labels_are_rejected(self):
        with self.assertRaises(ValueError):
            observation.classify_pointer_state_targets(
                [self.BASE + 1], {"a": 8}, {}, self.PHASES, lambda *_: None
            )
        with self.assertRaises(ValueError):
            observation.classify_pointer_state_targets(
                [self.BASE], {"other": 8}, {}, self.PHASES, lambda *_: None
            )
        with self.assertRaises(ValueError):
            observation.classify_pointer_state_targets(
                [self.BASE], {"a": 8}, {}, ["x", "x", "x", "x"], lambda *_: None
            )


class MonotonicScanTests(unittest.TestCase):
    """Heap-wide rising-slot scan: bounded memory, addresses out, values never."""

    def _scan(self, frames, base=0x240F7972000, **kwargs):
        region = _private(base, len(frames[0]))
        state = {"index": -1}

        class Sampler(FakeProcess):
            def read(self, address, size):
                # One frame per sweep of the batch; this fake holds a single region.
                state["index"] += 1
                frame = frames[min(state["index"], len(frames) - 1)]
                offset = address - base
                return frame[offset : offset + size]

        with mock.patch.object(
            observation, "ReadOnlyWindowsProcess", lambda name: Sampler([(region, frames[0])])
        ), mock.patch.object(observation.time, "sleep", lambda _: None):
            return observation.find_monotonic_slots(interval=0.02, **kwargs)

    def _frames(self, values, width=8):
        return [
            b"\x00" * 16 + v.to_bytes(width, "little") + b"\x00" * (WATCH_PAD - width)
            for v in values
        ]

    def test_a_steadily_rising_slot_is_reported(self):
        report = self._scan(self._frames([1000, 2000, 3000, 4000]), samples=4)
        addresses = {c["address"] for c in report["candidates"]}
        self.assertIn(f"0x{0x240F7972000 + 16:X}", addresses)
        self.assertTrue(all(c["steady_rate"] for c in report["candidates"]))

    def test_an_erratic_riser_is_dropped_unless_allowed(self):
        frames = self._frames([1, 2, 3, 100000])
        strict = self._scan(frames, samples=4)
        loose = self._scan(frames, samples=4, require_steady_rate=False)
        self.assertEqual(strict["candidates_found"], 0)
        self.assertGreater(loose["candidates_found"], 0)

    def test_a_falling_or_static_slot_is_never_reported(self):
        for values in ([4000, 3000, 2000, 1000], [7, 7, 7, 7]):
            with self.subTest(values=values):
                self.assertEqual(self._scan(self._frames(values), samples=4)["candidates_found"], 0)

    def test_no_slot_value_appears_in_the_report(self):
        marker = 0x0000BEEF00001000
        report = self._scan(
            self._frames([marker, marker * 2, marker * 3, marker * 4]), samples=4
        )
        self.assertNotIn(f"{marker:X}", json.dumps(report).upper())

    def test_a_seconds_clock_is_labelled_and_an_arbitrary_riser_is_not(self):
        """Rate matching is what separates a transport counter from noise."""
        self.assertEqual(observation._rate_label([10.0, 11.0, 12.0], 2.0), "seconds")
        self.assertEqual(observation._rate_label([0, 44100, 88200], 2.0), "frames_44100")
        self.assertIsNone(observation._rate_label([0, 7, 14], 2.0))
        self.assertIsNone(observation._rate_label([0, 1, 2], 0.0))

    def test_require_position_rate_drops_risers_on_no_known_clock(self):
        frames = self._frames([100, 200, 300, 400])
        kept = self._scan(frames, samples=4)
        dropped = self._scan(frames, samples=4, require_position_rate=True)
        self.assertGreater(kept["candidates_found"], 0)
        self.assertEqual(dropped["candidates_found"], 0)

    def test_reaching_the_result_cap_still_scans_every_region(self):
        """The cap limits what is kept, never how much of the heap is examined."""
        report = self._scan(self._frames([1000, 2000, 3000, 4000]), samples=4, max_results=1)
        self.assertEqual(report["candidates_reported"], 1)
        self.assertGreater(report["candidates_found"], 1)
        self.assertTrue(report["results_truncated"])
        self.assertEqual(report["scan"]["regions_examined"], 1)

    def test_scan_parameters_are_validated(self):
        with self.assertRaises(ValueError):
            observation.find_monotonic_slots(samples=1)
        with self.assertRaises(ValueError):
            observation.find_monotonic_slots(interval=99.0)
        with self.assertRaises(ValueError):
            observation.find_monotonic_slots(batch_bytes=0)


def _load_driver():
    path = Path(__file__).resolve().parents[1] / "scripts" / "observe_deck_state.py"
    spec = importlib.util.spec_from_file_location("observe_deck_state", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PointerTargetRankingTests(unittest.TestCase):
    """A region that every deck title landed in outranks a single-deck region."""

    @classmethod
    def setUpClass(cls):
        cls.driver = _load_driver()

    def _entry(self, regions, addresses):
        return {
            "match_regions": [{"base": base, "size": size} for base, size in regions],
            "matches": {"utf8": addresses, "utf16le": []},
        }

    def test_addresses_in_shared_regions_are_ranked_first(self):
        shared = ("0x240CA9D0000", 0x21000)
        deck_a_only = ("0x240B28F0000", 0x61000)
        deck_b_only = ("0x240CF08E000", 0x5A000)
        entries = [
            self._entry([shared, deck_a_only], ["0x240CA9DF3D0", "0x240B29044B0"]),
            self._entry([shared, deck_b_only], ["0x240CA9E0010", "0x240CF0CE19C"]),
        ]
        targets, shared_notes = self.driver._rank_targets(entries)
        self.assertEqual(
            [f"0x{value:X}" for value in targets[:2]], ["0x240CA9DF3D0", "0x240CA9E0010"]
        )
        self.assertEqual(shared_notes, ["0x240CA9D0000"])

    def test_without_a_shared_region_every_address_is_still_returned(self):
        entries = [
            self._entry([("0x240B28F0000", 0x1000)], ["0x240B28F0100"]),
            self._entry([("0x240CF08E000", 0x1000)], ["0x240CF08E100"]),
        ]
        targets, shared_notes = self.driver._rank_targets(entries)
        self.assertEqual(len(targets), 2)
        self.assertEqual(shared_notes, [])


if __name__ == "__main__":
    unittest.main()
