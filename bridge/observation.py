"""Clean-room READ ONLY observation of the running rekordbox process.

Every helper here returns addresses, counters and region attributes only. Raw
memory content, neighbouring bytes and decoded strings are never returned or
logged, so an observation result can never become a redistributable copy of
another program's data.
"""

from __future__ import annotations

import hashlib
import math
import struct
import time
from array import array
from bisect import bisect_right
from collections.abc import Callable

import numpy as np

from bridge.windows_process import (
    MEM_IMAGE,
    USER_ADDRESS_LIMIT,
    MemoryRegion,
    ReadOnlyWindowsProcess,
    product_version,
)

PROCESS_NAME = "rekordbox.exe"
CHUNK_BYTES = 1024 * 1024
POINTER_SIZE = 8
POINTER_TARGET_MAX = 64
TRANSPORT_WATCH_TARGET_MAX = 512
DEFAULT_MAX_BYTES = 2 * 1024**3
SCAN_BYTES_CEILING = 16 * 1024**3
REGION_FILTERS = ("private_heap", "private", "all")

# Bounds for the behavioural watch pass.
WATCH_WINDOW_MAX = 2 * 1024**2
STATE_WATCH_BYTES_MAX = 16 * 1024**2
WATCH_BLOCK_BYTES = 4096
WATCH_SAMPLE_RANGE = (2, 64)
WATCH_INTERVAL_RANGE = (0.02, 5.0)
# typecode -> (label, element size); all are naturally aligned reads.
WATCH_WIDTHS = {"I": ("u32", 4), "Q": ("u64", 8), "f": ("f32", 4), "d": ("f64", 8)}

# Rates a play position plausibly advances at, per wall-clock second. Matching one
# of these is what separates a transport counter from an unrelated riser. Only the
# matched label is ever reported, never the value or the measured rate.
POSITION_RATES = {
    "seconds": 1.0,
    "milliseconds": 1000.0,
    "microseconds": 1e6,
    "frames_44100": 44100.0,
    "frames_48000": 48000.0,
}
RATE_TOLERANCE = 0.25


def _clamp_window(start_address: int, max_address: int | None) -> tuple[int, int]:
    start = max(0, int(start_address))
    end = USER_ADDRESS_LIMIT if max_address is None else int(max_address)
    end = min(max(end, 0), USER_ADDRESS_LIMIT)
    if end <= start:
        raise ValueError("max_address must be greater than start_address")
    return start, end


def _accepts(region: MemoryRegion, region_filter: str) -> bool:
    if region_filter == "all":
        return True
    if region_filter == "private":
        return region.is_private
    return region.is_heap_candidate


class _ScanWindow:
    """Region walk shared by the text and pointer observers."""

    def __init__(self, process: ReadOnlyWindowsProcess, start: int, end: int, region_filter: str):
        self._process = process
        self._start = start
        self._end = end
        self._filter = region_filter
        self.regions_considered = 0
        self.regions_scanned = 0
        self.regions_skipped = 0
        self.bytes_scanned = 0
        self.highest_address_scanned = 0
        self.truncated = False

    def regions(self):
        for region in self._process.readable_regions(
            start_address=self._start, max_address=self._end
        ):
            self.regions_considered += 1
            if not _accepts(region, self._filter):
                self.regions_skipped += 1
                continue
            base = max(region.base, self._start)
            end = min(region.end, self._end)
            if end <= base:
                self.regions_skipped += 1
                continue
            self.regions_scanned += 1
            yield region, base, end - base

    def chunks(self, base: int, size: int, budget: int, *, overlap: int = 0, align: int = 1):
        """Yield (chunk_base, data) for one region, honouring the remaining budget."""
        position = 0
        tail = b""
        while position < size and self.bytes_scanned < budget:
            request = min(CHUNK_BYTES, size - position, budget - self.bytes_scanned)
            if align > 1:
                request -= request % align
                if request <= 0:
                    break
            try:
                data = self._process.read(base + position, request)
            except OSError:
                break
            if align > 1:
                data = data[: len(data) - (len(data) % align)]
            if not data:
                break
            combined = tail + data
            yield base + position - len(tail), combined
            self.bytes_scanned += len(data)
            position += len(data)
            self.highest_address_scanned = max(self.highest_address_scanned, base + position)
            tail = combined[-overlap:] if overlap else b""
        if position < size:
            self.truncated = True

    def as_dict(self) -> dict:
        return {
            "start_address": f"0x{self._start:X}",
            "max_address": f"0x{self._end:X}",
            "region_filter": self._filter,
            "regions_considered": self.regions_considered,
            "regions_scanned": self.regions_scanned,
            "regions_skipped": self.regions_skipped,
            "bytes_scanned": self.bytes_scanned,
            "highest_address_scanned": f"0x{self.highest_address_scanned:X}",
            "truncated": self.truncated,
        }


def _header(process: ReadOnlyWindowsProcess, started: float) -> dict:
    return {
        "process": PROCESS_NAME,
        "pid": process.pid,
        "path": str(process.image_path()),
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }


def survey_regions(
    *,
    start_address: int = 0,
    max_address: int | None = None,
    region_filter: str = "private_heap",
) -> dict:
    """Size the address space without reading a single byte of it.

    Uses VirtualQueryEx only, so it is cheap and tells a caller how large a
    scan budget a full pass actually needs.
    """
    if region_filter not in REGION_FILTERS:
        raise ValueError(f"region_filter must be one of {REGION_FILTERS}")
    start, end = _clamp_window(start_address, max_address)
    started = time.monotonic()
    totals = {"heap_candidate": [0, 0], "other_private": [0, 0], "mapped": [0, 0], "image": [0, 0]}
    largest: list[dict] = []
    lowest = highest = 0

    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        for region in process.readable_regions(start_address=start, max_address=end):
            if region.is_heap_candidate:
                bucket = "heap_candidate"
            elif region.is_private:
                bucket = "other_private"
            elif region.kind == MEM_IMAGE:
                bucket = "image"
            else:
                bucket = "mapped"
            totals[bucket][0] += 1
            totals[bucket][1] += region.size
            if bucket == "heap_candidate":
                lowest = region.base if not lowest else min(lowest, region.base)
                highest = max(highest, region.end)
                largest.append({**region.as_dict(), "_size": region.size})
        header = _header(process, started)

    largest.sort(key=lambda item: item["_size"], reverse=True)
    matched = "heap_candidate" if region_filter == "private_heap" else None
    return {
        **header,
        "region_filter": region_filter,
        "totals": {
            name: {"regions": count, "bytes": size} for name, (count, size) in totals.items()
        },
        "heap_span": {
            "lowest": f"0x{lowest:X}",
            "highest": f"0x{highest:X}",
            "required_scan_bytes": totals["heap_candidate"][1] if matched else None,
        },
        "largest_heap_regions": [
            {key: value for key, value in item.items() if key != "_size"} for item in largest[:16]
        ],
    }


def find_texts(
    needles: list[str],
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_matches: int = 128,
    start_address: int = 0,
    max_address: int | None = None,
    region_filter: str = "private_heap",
) -> dict:
    """Locate several strings in one walk of memory; report addresses only.

    One pass costs the same as one needle, so deck A and deck B are always
    observed against the identical heap snapshot rather than two walks taken
    seconds apart.
    """
    if not needles:
        raise ValueError("at least one needle is required")
    if len(needles) > 8:
        raise ValueError("at most 8 needles per observation")
    for needle in needles:
        if not needle or len(needle) < 4:
            raise ValueError("every needle must contain at least 4 characters")
    if region_filter not in REGION_FILTERS:
        raise ValueError(f"region_filter must be one of {REGION_FILTERS}")
    budget = min(max(int(max_bytes), 0), SCAN_BYTES_CEILING)
    start, end = _clamp_window(start_address, max_address)

    patterns = [
        (index, encoding, needle.encode(codec))
        for index, needle in enumerate(needles)
        for encoding, codec in (("utf8", "utf-8"), ("utf16le", "utf-16-le"))
    ]
    retain_limit = max(int(max_matches), 0)
    matches: list[dict[str, list[str]]] = [{"utf8": [], "utf16le": []} for _ in needles]
    match_counts: list[dict[str, int]] = [{"utf8": 0, "utf16le": 0} for _ in needles]
    seen: list[dict[str, set[int]]] = [
        {"utf8": set(), "utf16le": set()} for _ in needles
    ]
    hit_regions: list[list[dict]] = [[] for _ in needles]
    overlap = max(len(pattern) for _, _, pattern in patterns) - 1
    started = time.monotonic()

    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        window = _ScanWindow(process, start, end, region_filter)
        for region, base, size in window.regions():
            if window.bytes_scanned >= budget:
                window.truncated = True
                break
            region_hits = [0] * len(needles)
            for chunk_base, combined in window.chunks(base, size, budget, overlap=overlap):
                for index, encoding, pattern in patterns:
                    offset = combined.find(pattern)
                    while offset >= 0:
                        address = chunk_base + offset
                        if address not in seen[index][encoding]:
                            seen[index][encoding].add(address)
                            match_counts[index][encoding] += 1
                            region_hits[index] += 1
                            if len(matches[index][encoding]) < retain_limit:
                                matches[index][encoding].append(f"0x{address:X}")
                        offset = combined.find(pattern, offset + 1)
            for index, hits in enumerate(region_hits):
                if hits:
                    hit_regions[index].append({**region.as_dict(), "matches": hits})
        header = _header(process, started)

    return {
        **header,
        "scan": window.as_dict(),
        "needles": [
            {
                "needle_sha256": hashlib.sha256(needle.encode("utf-8")).hexdigest(),
                "needle_characters": len(needle),
                "match_regions": hit_regions[index],
                "matches": matches[index],
                "matches_found": match_counts[index],
                "results_truncated": {
                    encoding: match_counts[index][encoding]
                    > len(matches[index][encoding])
                    for encoding in ("utf8", "utf16le")
                },
            }
            for index, needle in enumerate(needles)
        ],
    }


TITLE_RECORD_ALIGNMENT = 4


def utf16_offset_for(needle: str) -> int:
    """Where the UTF-16LE copy sits relative to the UTF-8 one in a title record.

    The layout is the UTF-8 bytes, a NUL terminator, then padding to a 4-byte
    boundary. Two-byte padding also fits titles whose UTF-8 length is 2 mod 4 --
    which the first two observed titles both were -- so it must be checked
    against a title whose length is 0 mod 4 before being believed.
    """
    length = len(needle.encode("utf-8")) + 1
    return length + (-length % TITLE_RECORD_ALIGNMENT)


def find_title_records(
    titles: list[str],
    **kwargs,
) -> dict:
    """Locate title records by the UTF-8 / UTF-16LE adjacency signature.

    A plain string search finds the title wherever it appears -- library rows,
    history, serialised buffers. Only a record keeps both encodings adjacent, so
    requiring the UTF-16LE copy at its predicted offset filters the rest out.
    """
    report = find_texts(titles, **kwargs)
    for index, title in enumerate(titles):
        entry = report["needles"][index]
        expected = utf16_offset_for(title)
        wide = {int(value, 16) for value in entry["matches"]["utf16le"]}
        sites = [
            f"0x{address:X}"
            for address in (int(value, 16) for value in entry["matches"]["utf8"])
            if address + expected in wide
        ]
        entry["utf16_offset"] = expected
        entry["signature_sites"] = sites
        entry["signature_site_count"] = len(sites)
    report["rule"] = "utf8 + NUL + pad4 + utf16le at the predicted offset"
    return report


def find_text_addresses(needle: str, **kwargs) -> dict:
    """Single-needle form of :func:`find_texts`, flattened for one string."""
    report = find_texts([needle], **kwargs)
    entry = report.pop("needles")[0]
    return {**report, **entry}


def _changed_blocks(samples: list[bytes]) -> list[int]:
    """Block offsets that differ between any two consecutive samples.

    Comparing whole blocks in C first keeps the per-slot classification off the
    ~99% of the window that never moves.
    """
    length = min(len(sample) for sample in samples)
    changed = []
    for offset in range(0, length, WATCH_BLOCK_BYTES):
        end = min(offset + WATCH_BLOCK_BYTES, length)
        first = samples[0][offset:end]
        if any(sample[offset:end] != first for sample in samples[1:]):
            changed.append(offset)
    return changed


def _classify_slot(values: list) -> dict | None:
    """Describe how one slot moved. Values are never returned, only their shape."""
    if any(isinstance(value, float) and not math.isfinite(value) for value in values):
        return None
    transitions = sum(1 for a, b in zip(values, values[1:]) if a != b)
    if not transitions:
        return None
    return {
        "changes": transitions,
        "strictly_increasing": all(a < b for a, b in zip(values, values[1:])),
        "non_decreasing": all(a <= b for a, b in zip(values, values[1:])),
        "strictly_decreasing": all(a > b for a, b in zip(values, values[1:])),
        "distinct_values": len(set(values)),
    }


def watch_window(
    base_address: int,
    size: int,
    *,
    samples: int = 8,
    interval: float = 0.25,
    max_slots: int = 256,
) -> dict:
    """Sample a bounded window over time and classify how each aligned slot moves.

    Returns the address and movement shape of changing slots -- a position
    candidate is a slot that only ever increases. The values themselves are
    compared in-process and never leave this function, so the result stays a
    behavioural description rather than a copy of the data.
    """
    if not 0 < size <= WATCH_WINDOW_MAX:
        raise ValueError(f"size must be between 1 and {WATCH_WINDOW_MAX} bytes")
    if not WATCH_SAMPLE_RANGE[0] <= samples <= WATCH_SAMPLE_RANGE[1]:
        raise ValueError(f"samples must be within {WATCH_SAMPLE_RANGE}")
    if not WATCH_INTERVAL_RANGE[0] <= interval <= WATCH_INTERVAL_RANGE[1]:
        raise ValueError(f"interval must be within {WATCH_INTERVAL_RANGE}")
    if base_address % POINTER_SIZE:
        raise ValueError("base_address must be 8-byte aligned so 64-bit slots stay aligned")
    base, _ = _clamp_window(base_address, base_address + size)

    started = time.monotonic()
    captured: list[bytes] = []
    timestamps: list[float] = []
    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        for index in range(samples):
            if index:
                time.sleep(interval)
            timestamps.append(round(time.monotonic() - started, 3))
            captured.append(process.read(base, size))
        header = _header(process, started)

    slots: list[dict] = []
    blocks = _changed_blocks(captured)
    for block in blocks:
        end = min(block + WATCH_BLOCK_BYTES, min(len(sample) for sample in captured))
        for typecode, (label, item_size) in WATCH_WIDTHS.items():
            # array() needs a whole number of elements; trim any short tail block.
            stop = end - (end - block) % item_size
            columns = [array(typecode, sample[block:stop]) for sample in captured]
            for index in range(len(columns[0])):
                verdict = _classify_slot([column[index] for column in columns])
                if verdict:
                    slots.append(
                        {
                            "address": f"0x{base + block + index * item_size:X}",
                            "offset": block + index * item_size,
                            "width": label,
                            **verdict,
                        }
                    )

    slots.sort(key=lambda slot: (not slot["strictly_increasing"], -slot["changes"]))
    return {
        **header,
        "window": {"base": f"0x{base:X}", "size": size},
        "samples": samples,
        "interval_seconds": interval,
        "sample_times": timestamps,
        "blocks_changed": len(blocks),
        "slots_changed": len(slots),
        "slots_reported": min(len(slots), max_slots),
        "slots": slots[:max_slots],
    }


def _rate_label(values: list, seconds: float, tolerance: float = RATE_TOLERANCE) -> str | None:
    """Name the clock a rising slot advances at, if it matches a plausible one.

    Returns a label such as "seconds" or "frames_44100" -- never the measured
    rate or the underlying value.
    """
    if seconds <= 0:
        return None
    observed = (values[-1] - values[0]) / seconds
    for label, expected in POSITION_RATES.items():
        if abs(observed - expected) <= expected * tolerance:
            return label
    return None


def _steady_rate(values: list, tolerance: float) -> bool:
    """True when the step sizes are all within `tolerance`x of each other.

    A play position advances by roughly the same amount per sample; an unrelated
    counter that happens to rise usually does not.
    """
    deltas = [b - a for a, b in zip(values, values[1:])]
    smallest, largest = min(deltas), max(deltas)
    if smallest <= 0:
        return False
    return largest / smallest <= tolerance


def find_monotonic_slots(
    *,
    samples: int = 6,
    interval: float = 0.12,
    batch_bytes: int = 192 * 1024**2,
    max_results: int = 200000,
    steady_tolerance: float = 1.5,
    require_steady_rate: bool = True,
    require_position_rate: bool = False,
    start_address: int = 0,
    max_address: int | None = None,
    region_filter: str = "private_heap",
) -> dict:
    """Find slots that only ever rise, across the whole heap, in bounded memory.

    Regions are processed in batches: each batch is read `samples` times a short
    interval apart, classified, then discarded. Peak memory is therefore
    `samples * batch_bytes`, not the size of the heap, and no snapshot is ever
    written anywhere.

    Run this while a deck is playing. Values are compared in-process only; the
    result carries addresses and movement shape.
    """
    if not WATCH_SAMPLE_RANGE[0] <= samples <= WATCH_SAMPLE_RANGE[1]:
        raise ValueError(f"samples must be within {WATCH_SAMPLE_RANGE}")
    if not WATCH_INTERVAL_RANGE[0] <= interval <= WATCH_INTERVAL_RANGE[1]:
        raise ValueError(f"interval must be within {WATCH_INTERVAL_RANGE}")
    if region_filter not in REGION_FILTERS:
        raise ValueError(f"region_filter must be one of {REGION_FILTERS}")
    if batch_bytes <= 0:
        raise ValueError("batch_bytes must be positive")
    start, end = _clamp_window(start_address, max_address)

    started = time.monotonic()
    results: list[dict] = []
    found = 0
    regions_examined = 0
    bytes_examined = 0
    batches = 0

    def classify(
        batch: list[tuple[int, int]], snapshots: list[dict[int, bytes]], seconds: float
    ) -> None:
        nonlocal found
        for base, size in batch:
            frames = [snapshot.get(base) for snapshot in snapshots]
            if any(frame is None or len(frame) < size for frame in frames):
                continue
            for block in _changed_blocks(frames):
                stop = min(block + WATCH_BLOCK_BYTES, size)
                for typecode, (label, item_size) in WATCH_WIDTHS.items():
                    trimmed = stop - (stop - block) % item_size
                    columns = [array(typecode, frame[block:trimmed]) for frame in frames]
                    for index in range(len(columns[0])):
                        values = [column[index] for column in columns]
                        if any(isinstance(v, float) and not math.isfinite(v) for v in values):
                            continue
                        if not all(a < b for a, b in zip(values, values[1:])):
                            continue
                        steady = _steady_rate(values, steady_tolerance)
                        if require_steady_rate and not steady:
                            continue
                        rate = _rate_label(values, seconds)
                        if require_position_rate and rate is None:
                            continue
                        found += 1
                        # Cap what is kept, never what is scanned.
                        if len(results) < max_results:
                            results.append(
                                {
                                    "address": f"0x{base + block + index * item_size:X}",
                                    "width": label,
                                    "steady_rate": steady,
                                    "rate_matches": rate,
                                }
                            )

    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        window = _ScanWindow(process, start, end, region_filter)
        batch: list[tuple[int, int]] = []
        batch_size = 0

        def run_batch() -> None:
            nonlocal batch, batch_size, batches
            if not batch:
                return
            batches += 1
            snapshots: list[dict[int, bytes]] = []
            sweep_times: list[float] = []
            for index in range(samples):
                if index:
                    time.sleep(interval)
                # Time the sweep itself; reading a batch takes far longer than the
                # sleep, so a nominal interval would misjudge every rate.
                sweep_times.append(time.monotonic())
                frame: dict[int, bytes] = {}
                for base, size in batch:
                    try:
                        frame[base] = process.read(base, size)
                    except OSError:
                        continue
                snapshots.append(frame)
            classify(batch, snapshots, sweep_times[-1] - sweep_times[0])
            snapshots.clear()
            batch, batch_size = [], 0

        for region, base, size in window.regions():
            regions_examined += 1
            bytes_examined += size
            batch.append((base, size))
            batch_size += size
            if batch_size >= batch_bytes:
                run_batch()
        run_batch()
        header = _header(process, started)

    results.sort(key=lambda item: int(item["address"], 16))
    return {
        **header,
        "scan": {
            "start_address": f"0x{start:X}",
            "max_address": f"0x{end:X}",
            "region_filter": region_filter,
            "regions_examined": regions_examined,
            "bytes_examined": bytes_examined,
            "batches": batches,
        },
        "samples": samples,
        "interval_seconds": interval,
        "require_steady_rate": require_steady_rate,
        "require_position_rate": require_position_rate,
        "steady_tolerance": steady_tolerance,
        "candidates_found": found,
        "candidates_reported": len(results),
        "results_truncated": found > len(results),
        "candidates": results,
    }


def find_transport_blocks(
    *,
    sample_rates: tuple[float, ...] = (44100.0, 48000.0),
    relative_tolerance: float = 1e-3,
    min_seconds: float = 0.05,
    max_seconds: float = 86400.0,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_matches: int = 512,
    min_neighbour_distance: int = 0,
    max_sparse_region_matches: int | None = None,
    start_address: int = 0,
    max_address: int | None = None,
    region_filter: str = "private_heap",
) -> dict:
    """Locate transport blocks by their internal self-consistency.

    A deck's transport block holds a frame counter immediately followed by the
    same position expressed in seconds, so ``frames / sample_rate == seconds``
    holds within rounding. That relation is checkable at rest, which makes this
    a discovery rule rather than an observation: it needs no playback, no
    baseline, and one pass instead of the several minutes a monotonic scan costs.

    Cue point and beat grid entries store a position the same way, so they match
    too -- but they live in dense arrays at a constant stride, whereas a deck's
    transport block sits alone in its region. Each match therefore reports how
    many matches share its region and how far the nearest one is;
    ``min_neighbour_distance`` drops the packed-array hits outright.

    Reports the addresses of each matching pair and which sample rate it matched.
    The counter and the seconds value are never returned.
    """
    if not sample_rates:
        raise ValueError("at least one sample rate is required")
    if not 0 < relative_tolerance < 1:
        raise ValueError("relative_tolerance must be between 0 and 1")
    if not 0 <= min_seconds < max_seconds:
        raise ValueError("require 0 <= min_seconds < max_seconds")
    if min_neighbour_distance < 0:
        raise ValueError("min_neighbour_distance must not be negative")
    if max_sparse_region_matches is not None and max_sparse_region_matches <= 0:
        raise ValueError("max_sparse_region_matches must be positive when given")
    if region_filter not in REGION_FILTERS:
        raise ValueError(f"region_filter must be one of {REGION_FILTERS}")
    budget = min(max(int(max_bytes), 0), SCAN_BYTES_CEILING)
    start, end = _clamp_window(start_address, max_address)

    retain_limit = max(int(max_matches), 0)
    matches: list[dict] = []
    hit_regions: list[dict] = []
    started = time.monotonic()

    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        window = _ScanWindow(process, start, end, region_filter)
        for region, base, size in window.regions():
            if window.bytes_scanned >= budget:
                window.truncated = True
                break
            aligned_base = base + (-base % POINTER_SIZE)
            aligned_size = size - (aligned_base - base)
            if aligned_size < 2 * POINTER_SIZE:
                continue
            region_hits = 0
            for chunk_base, data in window.chunks(
                aligned_base, aligned_size, budget, align=POINTER_SIZE
            ):
                if len(data) < 2 * POINTER_SIZE:
                    continue
                # The same bytes read as a counter and, one slot along, as seconds.
                frames = np.frombuffer(data, dtype="<u8")[:-1]
                seconds = np.frombuffer(data, dtype="<f8")[1:]
                with np.errstate(invalid="ignore"):
                    plausible = (
                        np.isfinite(seconds)
                        & (seconds >= min_seconds)
                        & (seconds <= max_seconds)
                        & (frames > 0)
                    )
                if not plausible.any():
                    continue
                for rate in sample_rates:
                    with np.errstate(invalid="ignore", over="ignore"):
                        estimate = frames / rate
                        agrees = plausible & (
                            np.abs(estimate - seconds) <= seconds * relative_tolerance
                        )
                    for index in np.nonzero(agrees)[0]:
                        offset = int(index) * POINTER_SIZE
                        matches.append(
                            {
                                "frames_address": f"0x{chunk_base + offset:X}",
                                "seconds_address": f"0x{chunk_base + offset + POINTER_SIZE:X}",
                                "sample_rate": rate,
                                "region_base": f"0x{region.base:X}",
                            }
                        )
                        region_hits += 1
            if region_hits:
                hit_regions.append({**region.as_dict(), "matches": region_hits})
        header = _header(process, started)

    # Annotate each hit with how crowded its region is, then optionally drop the
    # packed cue/beat-grid arrays.
    by_region: dict[str, list[int]] = {}
    for match in matches:
        by_region.setdefault(match["region_base"], []).append(int(match["frames_address"], 16))
    for match in matches:
        siblings = by_region[match["region_base"]]
        address = int(match["frames_address"], 16)
        distances = [abs(other - address) for other in siblings if other != address]
        match["region_matches"] = len(siblings)
        match["nearest_neighbour"] = min(distances) if distances else None
    isolated = [
        match
        for match in matches
        if match["nearest_neighbour"] is None
        or match["nearest_neighbour"] >= min_neighbour_distance
        or (
            max_sparse_region_matches is not None
            and match["region_matches"] <= max_sparse_region_matches
        )
    ]

    return {
        **header,
        "rule": "frames / sample_rate == seconds (adjacent 8-byte slots)",
        "sample_rates": list(sample_rates),
        "relative_tolerance": relative_tolerance,
        "seconds_bounds": [min_seconds, max_seconds],
        "min_neighbour_distance": min_neighbour_distance,
        "max_sparse_region_matches": max_sparse_region_matches,
        "scan": window.as_dict(),
        "match_regions": hit_regions,
        "matches_before_isolation": len(matches),
        "matches_found_after_isolation": len(isolated),
        "matches_found_after_filter": len(isolated),
        "matches_reported": min(len(isolated), retain_limit),
        "results_truncated": len(isolated) > retain_limit,
        "matches": isolated[:retain_limit],
    }


def watch_transport_candidates(
    candidates: list[dict],
    *,
    samples: int = 12,
    interval: float = 0.25,
    expected_pid: int | None = None,
    relative_tolerance: float = 1e-3,
) -> dict:
    """Classify known transport candidates during one controlled phase.

    Each candidate is sampled at its frames/seconds pair. Values are unpacked
    and compared only in-process; the report contains addresses, counters and
    movement labels, never the sampled memory content.
    """
    if not candidates or len(candidates) > TRANSPORT_WATCH_TARGET_MAX:
        raise ValueError(
            f"candidates must contain between 1 and {TRANSPORT_WATCH_TARGET_MAX} entries"
        )
    if not WATCH_SAMPLE_RANGE[0] <= samples <= WATCH_SAMPLE_RANGE[1]:
        raise ValueError(f"samples must be within {WATCH_SAMPLE_RANGE}")
    if not WATCH_INTERVAL_RANGE[0] <= interval <= WATCH_INTERVAL_RANGE[1]:
        raise ValueError(f"interval must be within {WATCH_INTERVAL_RANGE}")
    if not 0 < relative_tolerance < 1:
        raise ValueError("relative_tolerance must be between 0 and 1")

    normalized: list[tuple[int, int, float]] = []
    for candidate in candidates:
        frames_address = int(candidate["frames_address"], 16)
        seconds_address = int(candidate["seconds_address"], 16)
        sample_rate = float(candidate["sample_rate"])
        if frames_address % POINTER_SIZE or seconds_address != frames_address + POINTER_SIZE:
            raise ValueError("candidate fields must be adjacent aligned 8-byte slots")
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        normalized.append((frames_address, seconds_address, sample_rate))
    if len({address for address, _, _ in normalized}) != len(normalized):
        raise ValueError("candidate frame addresses must be unique")

    started = time.monotonic()
    timestamps: list[float] = []
    captured: list[list[tuple[int, float] | None]] = []
    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        if expected_pid is not None and process.pid != expected_pid:
            raise RuntimeError("rekordbox restarted during the observation series")
        for sample_index in range(samples):
            if sample_index:
                time.sleep(interval)
            timestamps.append(time.monotonic() - started)
            row: list[tuple[int, float] | None] = []
            for frames_address, _, _ in normalized:
                try:
                    payload = process.read(frames_address, 2 * POINTER_SIZE)
                    row.append(struct.unpack("<Qd", payload) if len(payload) == 16 else None)
                except (OSError, struct.error):
                    row.append(None)
            captured.append(row)
        header = _header(process, started)

    elapsed = timestamps[-1] - timestamps[0]
    results: list[dict] = []
    for index, (frames_address, seconds_address, sample_rate) in enumerate(normalized):
        pairs = [row[index] for row in captured if row[index] is not None]
        readable = len(pairs)
        consistent = sum(
            1
            for frames, seconds in pairs
            if math.isfinite(seconds)
            and seconds > 0
            and abs(frames / sample_rate - seconds) <= seconds * relative_tolerance
        )
        frame_shape = _classify_slot([pair[0] for pair in pairs]) if readable == samples else None
        second_shape = _classify_slot([pair[1] for pair in pairs]) if readable == samples else None
        frame_rate = (
            _rate_label([pair[0] for pair in pairs], elapsed)
            if readable == samples and elapsed > 0
            else None
        )
        second_rate = (
            _rate_label([pair[1] for pair in pairs], elapsed)
            if readable == samples and elapsed > 0
            else None
        )
        minimum_changes = max(2, (samples - 1) // 2)
        rising_position = bool(
            frame_shape
            and second_shape
            and frame_shape["non_decreasing"]
            and second_shape["non_decreasing"]
            and frame_shape["changes"] >= minimum_changes
            and second_shape["changes"] >= minimum_changes
            and frame_rate == f"frames_{int(sample_rate)}"
            and second_rate == "seconds"
            and consistent == samples
        )
        results.append(
            {
                "frames_address": f"0x{frames_address:X}",
                "seconds_address": f"0x{seconds_address:X}",
                "sample_rate": sample_rate,
                "readable_samples": readable,
                "consistent_samples": consistent,
                "frame_changes": frame_shape["changes"] if frame_shape else 0,
                "frame_non_decreasing": bool(frame_shape and frame_shape["non_decreasing"]),
                "frame_rate_matches": frame_rate,
                "seconds_changes": second_shape["changes"] if second_shape else 0,
                "seconds_non_decreasing": bool(second_shape and second_shape["non_decreasing"]),
                "seconds_rate_matches": second_rate,
                "rising_position": rising_position,
            }
        )

    return {
        **header,
        "samples": samples,
        "interval_seconds": interval,
        "elapsed_seconds": round(elapsed, 3),
        "candidates_observed": len(results),
        "rising_candidates": sum(1 for item in results if item["rising_position"]),
        "candidates": results,
    }


def watch_state_signatures(
    windows: list[tuple[int, int]],
    phase_states: list[str],
    prepare_phase: Callable[[int, str], None],
    *,
    samples_per_phase: int = 3,
    interval: float = 0.1,
    max_results: int = 8192,
    expected_pid: int | None = None,
) -> dict:
    """Find integer slots that reproduce an alternating two-state signature.

    ``prepare_phase`` performs the operator-controlled state change before each
    sample group. Raw slot values remain local to this function. The report
    contains addresses, widths, counts and the state signature only.
    """
    if len(phase_states) < 4 or len(set(phase_states)) != 2:
        raise ValueError("phase_states must contain at least four phases and exactly two states")
    if not WATCH_SAMPLE_RANGE[0] <= samples_per_phase <= WATCH_SAMPLE_RANGE[1]:
        raise ValueError(f"samples_per_phase must be within {WATCH_SAMPLE_RANGE}")
    if not WATCH_INTERVAL_RANGE[0] <= interval <= WATCH_INTERVAL_RANGE[1]:
        raise ValueError(f"interval must be within {WATCH_INTERVAL_RANGE}")
    if max_results < 0:
        raise ValueError("max_results must not be negative")

    normalized: list[tuple[int, int]] = []
    for base, size in windows:
        base = int(base)
        size = int(size)
        if base < 0 or size <= 0:
            raise ValueError("windows must contain non-negative bases and positive sizes")
        normalized.append((base, size))
    normalized.sort()
    if not normalized or sum(size for _, size in normalized) > STATE_WATCH_BYTES_MAX:
        raise ValueError(f"total window bytes must be between 1 and {STATE_WATCH_BYTES_MAX}")
    if any(a_base + a_size > b_base for (a_base, a_size), (b_base, _) in zip(normalized, normalized[1:])):
        raise ValueError("windows must not overlap")

    started = time.monotonic()
    captured: list[list[list[bytes | None]]] = []
    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        if expected_pid is not None and process.pid != expected_pid:
            raise RuntimeError("rekordbox restarted during the state observation series")
        for phase_index, state in enumerate(phase_states):
            prepare_phase(phase_index, state)
            phase_samples: list[list[bytes | None]] = []
            for sample_index in range(samples_per_phase):
                if sample_index:
                    time.sleep(interval)
                row: list[bytes | None] = []
                for base, size in normalized:
                    try:
                        payload = process.read(base, size)
                        row.append(payload if len(payload) == size else None)
                    except OSError:
                        row.append(None)
                phase_samples.append(row)
            captured.append(phase_samples)
        header = _header(process, started)

    state_names = list(dict.fromkeys(phase_states))
    first_state, second_state = state_names
    first_indexes = [index for index, state in enumerate(phase_states) if state == first_state]
    second_indexes = [index for index, state in enumerate(phase_states) if state == second_state]
    partitions = math.comb(len(phase_states), len(first_indexes))
    # When the two groups have equal size, a partition and its complement are
    # the same unlabeled two-value split. Count that split only once.
    if len(first_indexes) == len(second_indexes):
        partitions //= 2
    signature = "_".join(phase_states)
    widths = (("u8", 1, "B"), ("u16", 2, "H"), ("u32", 4, "I"), ("u64", 8, "Q"))
    found = 0
    tested = 0
    stable = 0
    two_level_partitionable = 0
    results: list[dict] = []
    window_stats: list[dict] = []

    for window_index, (base, size) in enumerate(normalized):
        if any(
            captured[phase][sample][window_index] is None
            for phase in range(len(phase_states))
            for sample in range(samples_per_phase)
        ):
            window_stats.append(
                {
                    "base": f"0x{base:X}",
                    "size": size,
                    "readable": False,
                    "slots_tested": 0,
                    "stable_slots": 0,
                    "two_level_partitionable_slots": 0,
                    "signature_matches_found": 0,
                    "expected_signature_matches": None,
                    "enrichment_ratio": None,
                }
            )
            continue
        local_tested = 0
        local_stable = 0
        local_partitionable = 0
        local_found = 0
        for width_label, item_size, typecode in widths:
            aligned_start = (-base) % item_size
            usable = size - aligned_start
            usable -= usable % item_size
            if usable <= 0:
                continue
            per_phase: list[list[array]] = []
            for phase in range(len(phase_states)):
                phase_columns = []
                for sample in range(samples_per_phase):
                    payload = captured[phase][sample][window_index]
                    phase_columns.append(array(typecode, payload[aligned_start : aligned_start + usable]))
                per_phase.append(phase_columns)
            slot_count = usable // item_size
            tested += slot_count
            local_tested += slot_count
            for slot_index in range(slot_count):
                phase_values = []
                is_stable = True
                for phase_columns in per_phase:
                    values = [column[slot_index] for column in phase_columns]
                    if any(value != values[0] for value in values[1:]):
                        is_stable = False
                        break
                    phase_values.append(values[0])
                if not is_stable:
                    continue
                stable += 1
                local_stable += 1
                distinct = set(phase_values)
                if len(distinct) != 2:
                    continue
                counts = sorted(phase_values.count(value) for value in distinct)
                if counts == sorted((len(first_indexes), len(second_indexes))):
                    two_level_partitionable += 1
                    local_partitionable += 1
                first_value = phase_values[first_indexes[0]]
                second_value = phase_values[second_indexes[0]]
                if first_value == second_value:
                    continue
                if not all(phase_values[index] == first_value for index in first_indexes):
                    continue
                if not all(phase_values[index] == second_value for index in second_indexes):
                    continue
                found += 1
                local_found += 1
                if len(results) < max_results:
                    results.append(
                        {
                            "address": f"0x{base + aligned_start + slot_index * item_size:X}",
                            "width": width_label,
                            "window_base": f"0x{base:X}",
                            "state_signature": signature,
                        }
                    )
        local_expected = local_partitionable / partitions if partitions else None
        window_stats.append(
            {
                "base": f"0x{base:X}",
                "size": size,
                "readable": True,
                "slots_tested": local_tested,
                "stable_slots": local_stable,
                "two_level_partitionable_slots": local_partitionable,
                "signature_matches_found": local_found,
                "expected_signature_matches": local_expected,
                "enrichment_ratio": (
                    local_found / local_expected if local_expected else None
                ),
            }
        )

    expected = two_level_partitionable / partitions if partitions else None
    enrichment = found / expected if expected else None
    return {
        **header,
        "windows": [{"base": f"0x{base:X}", "size": size} for base, size in normalized],
        "window_statistics": window_stats,
        "total_window_bytes": sum(size for _, size in normalized),
        "phase_states": phase_states,
        "samples_per_phase": samples_per_phase,
        "interval_seconds": interval,
        "slots_tested": tested,
        "stable_slots": stable,
        "two_level_partitionable_slots": two_level_partitionable,
        "uniform_phase_partitions": partitions,
        "expected_signature_matches": expected,
        "signature_matches_found": found,
        "signature_matches_reported": len(results),
        "results_truncated": found > len(results),
        "enrichment_ratio": enrichment,
        "matches": results,
    }


def watch_pointer_state_targets(
    referrer_addresses: list[int],
    target_by_state: dict[str, int],
    phase_states: list[str],
    prepare_phase: Callable[[int, str], None],
    *,
    samples_per_phase: int = 3,
    interval: float = 0.1,
    expected_pid: int | None = None,
) -> dict:
    """Test whether known pointer slots select the target for each state.

    Pointer values are compared to caller-supplied target addresses in-process.
    Only referrer addresses, state labels and match counters are returned.
    """
    addresses = sorted({int(address) for address in referrer_addresses})
    if not addresses or len(addresses) > POINTER_TARGET_MAX:
        raise ValueError(f"referrer_addresses must contain 1 to {POINTER_TARGET_MAX} entries")
    if any(address < 0 or address % POINTER_SIZE for address in addresses):
        raise ValueError("referrer addresses must be non-negative and 8-byte aligned")
    if not phase_states or any(state not in target_by_state for state in phase_states):
        raise ValueError("every phase state must have a target")
    if len(set(phase_states)) != len(target_by_state):
        raise ValueError("phase states must exercise every target state")
    if len(set(int(target) for target in target_by_state.values())) != len(target_by_state):
        raise ValueError("state targets must be distinct")
    if not WATCH_SAMPLE_RANGE[0] <= samples_per_phase <= WATCH_SAMPLE_RANGE[1]:
        raise ValueError(f"samples_per_phase must be within {WATCH_SAMPLE_RANGE}")
    if not WATCH_INTERVAL_RANGE[0] <= interval <= WATCH_INTERVAL_RANGE[1]:
        raise ValueError(f"interval must be within {WATCH_INTERVAL_RANGE}")

    started = time.monotonic()
    captured: list[list[list[int | None]]] = []
    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        if expected_pid is not None and process.pid != expected_pid:
            raise RuntimeError("rekordbox restarted during pointer-state observation")
        for phase_index, state in enumerate(phase_states):
            prepare_phase(phase_index, state)
            phase_samples: list[list[int | None]] = []
            for sample_index in range(samples_per_phase):
                if sample_index:
                    time.sleep(interval)
                row = []
                for address in addresses:
                    try:
                        payload = process.read(address, POINTER_SIZE)
                        row.append(struct.unpack("<Q", payload)[0] if len(payload) == 8 else None)
                    except (OSError, struct.error):
                        row.append(None)
                phase_samples.append(row)
            captured.append(phase_samples)
        header = _header(process, started)

    rows = []
    for address_index, address in enumerate(addresses):
        readable = 0
        target_matches = 0
        phases_matching = 0
        for phase_index, state in enumerate(phase_states):
            values = [sample[address_index] for sample in captured[phase_index]]
            readable += sum(value is not None for value in values)
            target = int(target_by_state[state])
            matches = [value == target for value in values if value is not None]
            target_matches += sum(matches)
            if len(matches) == samples_per_phase and all(matches):
                phases_matching += 1
        follows = phases_matching == len(phase_states)
        rows.append(
            {
                "referrer_address": f"0x{address:X}",
                "readable_samples": readable,
                "expected_target_matches": target_matches,
                "phases_matching_expected_target": phases_matching,
                "follows_state_targets": follows,
            }
        )

    return {
        **header,
        "phase_states": phase_states,
        "samples_per_phase": samples_per_phase,
        "interval_seconds": interval,
        "referrers_tested": len(rows),
        "referrers_following_state_targets": sum(row["follows_state_targets"] for row in rows),
        "results": rows,
    }


# Classification reads eight bytes per slot per sample, so it scales far past the
# target limit that bounds a whole-heap pointer scan.
CLASSIFY_SLOT_MAX = 512
CLASSIFY_FAILURE_LABELS = ("unreadable", "unstable")
CLASSIFY_RESERVED_LABELS = ("null", "other", "unaligned", *CLASSIFY_FAILURE_LABELS)


def classify_pointer_state_targets(
    slot_addresses: list[int],
    known_addresses: dict[str, int],
    known_ranges: dict[str, tuple[int, int]],
    phase_states: list[str],
    prepare_phase: Callable[[int, str], None],
    *,
    samples_per_phase: int = 3,
    interval: float = 0.1,
    resolve_regions: bool = False,
    expected_pid: int | None = None,
) -> dict:
    """Label what each pointer slot selects in every operator-controlled state.

    ``watch_pointer_state_targets`` can only confirm one mapping the caller
    guessed in advance, so an inverted polarity or a pointer aimed at a
    neighbouring field of the same object reads as a null. This classifies
    instead: each read is reduced to the *name* of a caller-supplied address or
    range, so one pass answers which target a slot selects, in which direction,
    and whether it moves between two addresses that are known at all.

    Slot values are compared in-process. The report carries labels, address
    names, offsets relative to caller-supplied bases and counters only; a value
    that matches nothing known is reported as ``other`` and never disclosed.
    Values are additionally reduced to per-slot identity indices, so an
    alternation between two unknown values is visible as a shape without the
    values leaving the process.
    """
    addresses = sorted({int(address) for address in slot_addresses})
    if not addresses or len(addresses) > CLASSIFY_SLOT_MAX:
        raise ValueError(f"slot_addresses must contain 1 to {CLASSIFY_SLOT_MAX} entries")
    if any(address < 0 or address % POINTER_SIZE for address in addresses):
        raise ValueError("slot addresses must be non-negative and 8-byte aligned")
    if len(phase_states) < 4 or len(set(phase_states)) < 2:
        raise ValueError("phase_states must contain at least four phases and two distinct states")
    if not WATCH_SAMPLE_RANGE[0] <= samples_per_phase <= WATCH_SAMPLE_RANGE[1]:
        raise ValueError(f"samples_per_phase must be within {WATCH_SAMPLE_RANGE}")
    if not WATCH_INTERVAL_RANGE[0] <= interval <= WATCH_INTERVAL_RANGE[1]:
        raise ValueError(f"interval must be within {WATCH_INTERVAL_RANGE}")

    named = {str(name): int(value) for name, value in known_addresses.items()}
    ranges = {
        str(name): (int(base), int(size)) for name, (base, size) in known_ranges.items()
    }
    if not named:
        raise ValueError("at least one known address is required to classify against")
    reserved = set(CLASSIFY_RESERVED_LABELS)
    if (reserved & set(named)) or (reserved & set(ranges)):
        raise ValueError(f"labels must not use the reserved names {CLASSIFY_RESERVED_LABELS}")
    if set(named) & set(ranges):
        raise ValueError("address labels and range labels must not collide")
    if len(set(named.values())) != len(named):
        raise ValueError("known addresses must be distinct")
    if any(size <= 0 for _, size in ranges.values()):
        raise ValueError("known ranges must have positive sizes")

    by_address = {value: name for name, value in named.items()}

    started = time.monotonic()
    captured: list[list[list[int | None]]] = []
    region_spans: list[tuple[int, int]] = []
    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        if expected_pid is not None and process.pid != expected_pid:
            raise RuntimeError("rekordbox restarted during pointer-state classification")
        for phase_index, state in enumerate(phase_states):
            prepare_phase(phase_index, state)
            phase_samples: list[list[int | None]] = []
            for sample_index in range(samples_per_phase):
                if sample_index:
                    time.sleep(interval)
                row: list[int | None] = []
                for address in addresses:
                    try:
                        payload = process.read(address, POINTER_SIZE)
                        row.append(
                            struct.unpack("<Q", payload)[0] if len(payload) == POINTER_SIZE else None
                        )
                    except (OSError, struct.error):
                        row.append(None)
                phase_samples.append(row)
            captured.append(phase_samples)
        if resolve_regions:
            region_spans = sorted(
                (region.base, region.end) for region in process.readable_regions()
            )
        header = _header(process, started)

    def containing_region(value: int) -> int | None:
        index = bisect_right(region_spans, (value, USER_ADDRESS_LIMIT + 1)) - 1
        if index < 0:
            return None
        base, end = region_spans[index]
        return base if base <= value < end else None

    def label_of(value: int) -> tuple[str, int | None]:
        name = by_address.get(value)
        if name is not None:
            return name, None
        if value == 0:
            return "null", None
        for range_name, (base, size) in ranges.items():
            if base <= value < base + size:
                return f"in:{range_name}", value - base
        if value % POINTER_SIZE:
            return "unaligned", None
        if resolve_regions:
            # An 8-aligned value that lands in a mapped region is reported as the
            # address it is: where it points, never the bytes it stands for. A
            # value outside every region stays "other" and is not disclosed.
            base = containing_region(value)
            if base is not None:
                return f"region:0x{base:X}", value - base
        return "other", None

    states = list(dict.fromkeys(phase_states))
    rows: list[dict] = []
    for address_index, address in enumerate(addresses):
        identities: dict[int, int] = {}
        phase_labels: list[str] = []
        phase_offsets: list[int | None] = []
        phase_identity: list[int | None] = []
        for phase_index in range(len(phase_states)):
            values = [sample[address_index] for sample in captured[phase_index]]
            if any(value is None for value in values):
                phase_labels.append("unreadable")
                phase_offsets.append(None)
                phase_identity.append(None)
                continue
            if any(value != values[0] for value in values[1:]):
                phase_labels.append("unstable")
                phase_offsets.append(None)
                phase_identity.append(None)
                continue
            value = values[0]
            label, offset = label_of(value)
            phase_labels.append(label)
            phase_offsets.append(offset)
            phase_identity.append(identities.setdefault(value, len(identities)))

        state_labels: dict[str, str | None] = {}
        for state in states:
            labels = {
                phase_labels[index]
                for index, phase_state in enumerate(phase_states)
                if phase_state == state
            }
            state_labels[state] = labels.pop() if len(labels) == 1 else None
        resolved = [state_labels[state] for state in states]
        # A slot that drifts inside a phase, or that cannot be read, resolves to
        # one label per state without having selected anything.
        consistent = all(
            label is not None and label not in CLASSIFY_FAILURE_LABELS for label in resolved
        )
        distinct = consistent and len(set(resolved)) == len(resolved)
        rows.append(
            {
                "slot_address": f"0x{address:X}",
                "phase_labels": phase_labels,
                "phase_range_offsets": phase_offsets,
                "phase_value_identity": phase_identity,
                "distinct_values": len(identities),
                "state_labels": state_labels,
                "labels_consistent_per_state": consistent,
                "selects_a_distinct_label_per_state": distinct,
                "selects_known_addresses_per_state": bool(
                    distinct and all(label in named for label in resolved)
                ),
                "constant": len(identities) == 1,
            }
        )

    return {
        **header,
        "phase_states": phase_states,
        "samples_per_phase": samples_per_phase,
        "interval_seconds": interval,
        "known_addresses": {name: f"0x{value:X}" for name, value in named.items()},
        "known_ranges": {
            name: {"base": f"0x{base:X}", "size": size} for name, (base, size) in ranges.items()
        },
        "regions_resolved": bool(resolve_regions),
        "slots_tested": len(rows),
        "slots_constant": sum(row["constant"] for row in rows),
        "slots_selecting_a_distinct_label_per_state": sum(
            row["selects_a_distinct_label_per_state"] for row in rows
        ),
        "slots_selecting_known_addresses_per_state": sum(
            row["selects_known_addresses_per_state"] for row in rows
        ),
        "results": rows,
    }


def classify_scalar_state_targets(
    slots: list[dict],
    known_values: dict[str, int],
    phase_states: list[str],
    prepare_phase: Callable[[int, str], None],
    *,
    samples_per_phase: int = 3,
    interval: float = 0.1,
    expected_pid: int | None = None,
) -> dict:
    """Label which caller-supplied number each slot holds in every state.

    The pointer form of this cannot answer the question once the state turns out
    to be carried by scalars rather than addresses. Each slot is read at its own
    width and reduced to the *name* of a value the operator supplied — a track
    id, a file size — so a slot that names one deck's track under MASTER 1 and
    the other's under MASTER 2 is identity that follows the master deck.

    Values are compared in-process. Anything that matches nothing known is
    reported as ``other`` and never disclosed.
    """
    parsed: list[tuple[int, str, int, str]] = []
    seen: set[tuple[int, str]] = set()
    for slot in slots:
        address = int(slot["address"], 16) if isinstance(slot["address"], str) else int(slot["address"])
        width = str(slot["width"])
        if width not in INTEGER_VALUE_WIDTHS:
            raise ValueError(f"width must be one of {tuple(INTEGER_VALUE_WIDTHS)}")
        _, item = INTEGER_VALUE_WIDTHS[width]
        if address < 0 or address % item:
            raise ValueError("slot addresses must be non-negative and naturally aligned")
        if (address, width) in seen:
            continue
        seen.add((address, width))
        parsed.append((address, width, item, "<I" if item == 4 else "<Q"))
    if not parsed or len(parsed) > CLASSIFY_SLOT_MAX:
        raise ValueError(f"slots must contain 1 to {CLASSIFY_SLOT_MAX} entries")
    if len(phase_states) < 4 or len(set(phase_states)) < 2:
        raise ValueError("phase_states must contain at least four phases and two distinct states")
    if not WATCH_SAMPLE_RANGE[0] <= samples_per_phase <= WATCH_SAMPLE_RANGE[1]:
        raise ValueError(f"samples_per_phase must be within {WATCH_SAMPLE_RANGE}")
    if not WATCH_INTERVAL_RANGE[0] <= interval <= WATCH_INTERVAL_RANGE[1]:
        raise ValueError(f"interval must be within {WATCH_INTERVAL_RANGE}")
    named = {str(name): int(value) for name, value in known_values.items()}
    if not named:
        raise ValueError("at least one known value is required to classify against")
    if set(CLASSIFY_RESERVED_LABELS) & set(named):
        raise ValueError(f"labels must not use the reserved names {CLASSIFY_RESERVED_LABELS}")
    if len(set(named.values())) != len(named):
        raise ValueError("known values must be distinct")
    by_value = {value: name for name, value in named.items()}

    parsed.sort()
    started = time.monotonic()
    captured: list[list[list[int | None]]] = []
    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        if expected_pid is not None and process.pid != expected_pid:
            raise RuntimeError("rekordbox restarted during scalar-state classification")
        for phase_index, state in enumerate(phase_states):
            prepare_phase(phase_index, state)
            phase_samples: list[list[int | None]] = []
            for sample_index in range(samples_per_phase):
                if sample_index:
                    time.sleep(interval)
                row: list[int | None] = []
                for address, _width, item, code in parsed:
                    try:
                        payload = process.read(address, item)
                        row.append(struct.unpack(code, payload)[0] if len(payload) == item else None)
                    except (OSError, struct.error):
                        row.append(None)
                phase_samples.append(row)
            captured.append(phase_samples)
        header = _header(process, started)

    states = list(dict.fromkeys(phase_states))
    rows: list[dict] = []
    for slot_index, (address, width, _item, _code) in enumerate(parsed):
        identities: dict[int, int] = {}
        phase_labels: list[str] = []
        phase_identity: list[int | None] = []
        for phase_index in range(len(phase_states)):
            values = [sample[slot_index] for sample in captured[phase_index]]
            if any(value is None for value in values):
                phase_labels.append("unreadable")
                phase_identity.append(None)
                continue
            if any(value != values[0] for value in values[1:]):
                phase_labels.append("unstable")
                phase_identity.append(None)
                continue
            value = values[0]
            phase_labels.append(by_value.get(value, "null" if value == 0 else "other"))
            phase_identity.append(identities.setdefault(value, len(identities)))

        state_labels: dict[str, str | None] = {}
        for state in states:
            labels = {
                phase_labels[index]
                for index, phase_state in enumerate(phase_states)
                if phase_state == state
            }
            state_labels[state] = labels.pop() if len(labels) == 1 else None
        resolved = [state_labels[state] for state in states]
        consistent = all(
            label is not None and label not in CLASSIFY_FAILURE_LABELS for label in resolved
        )
        distinct = consistent and len(set(resolved)) == len(resolved)
        rows.append(
            {
                "slot_address": f"0x{address:X}",
                "width": width,
                "phase_labels": phase_labels,
                "phase_value_identity": phase_identity,
                "distinct_values": len(identities),
                "state_labels": state_labels,
                "selects_a_distinct_label_per_state": distinct,
                "selects_known_values_per_state": bool(
                    distinct and all(label in named for label in resolved)
                ),
                "constant": len(identities) == 1,
            }
        )

    return {
        **header,
        "phase_states": phase_states,
        "samples_per_phase": samples_per_phase,
        "interval_seconds": interval,
        "known_values": list(named),
        "slots_tested": len(rows),
        "slots_constant": sum(row["constant"] for row in rows),
        "slots_selecting_known_values_per_state": sum(
            row["selects_known_values_per_state"] for row in rows
        ),
        "results": rows,
    }


def compare_static_windows(
    anchors: list[int],
    *,
    radius: int = 0x400,
    samples: int = 3,
    interval: float = 0.1,
    max_results: int = 4096,
    expected_pid: int | None = None,
) -> dict:
    """Enumerate stable scalar differences around two statically chosen anchors.

    Memory values are compared only in-process. The report contains relative
    offsets, widths, ordering labels, counters and region attributes; it never
    contains either scalar value or the captured bytes.
    """
    if len(anchors) != 2 or len(set(int(anchor) for anchor in anchors)) != 2:
        raise ValueError("exactly two distinct anchors are required")
    if not 0x40 <= radius <= 0x4000 or radius % POINTER_SIZE:
        raise ValueError("radius must be an 8-byte multiple between 0x40 and 0x4000")
    if any(int(anchor) < radius or int(anchor) % POINTER_SIZE for anchor in anchors):
        raise ValueError("anchors must be aligned and leave room for the radius")
    if not WATCH_SAMPLE_RANGE[0] <= samples <= WATCH_SAMPLE_RANGE[1]:
        raise ValueError(f"samples must be within {WATCH_SAMPLE_RANGE}")
    if not WATCH_INTERVAL_RANGE[0] <= interval <= WATCH_INTERVAL_RANGE[1]:
        raise ValueError(f"interval must be within {WATCH_INTERVAL_RANGE}")

    normalized = [int(anchor) for anchor in anchors]
    size = radius * 2
    started = time.monotonic()
    captured: list[list[bytes]] = [[], []]
    region_details: list[dict | None] = [None, None]
    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        if expected_pid is not None and process.pid != expected_pid:
            raise RuntimeError("rekordbox restarted before the static comparison")
        for index, anchor in enumerate(normalized):
            low, high = anchor - radius, anchor + radius
            region_details[index] = next(
                (
                    region.as_dict()
                    for region in process.readable_regions(
                        start_address=low, max_address=high
                    )
                    if region.base <= low and region.end >= high
                ),
                None,
            )
            if region_details[index] is None:
                raise OSError(f"comparison window at 0x{anchor:X} crosses a region boundary")
        for sample_index in range(samples):
            if sample_index:
                time.sleep(interval)
            for index, anchor in enumerate(normalized):
                captured[index].append(process.read(anchor - radius, size))
        header = _header(process, started)

    results = []
    found = 0
    retain_limit = max(int(max_results), 0)
    for width, label in ((4, "u32"), (8, "u64")):
        for offset in range(0, size - width + 1, width):
            columns = [
                [int.from_bytes(sample[offset : offset + width], "little") for sample in side]
                for side in captured
            ]
            if any(any(value != values[0] for value in values[1:]) for values in columns):
                continue
            if columns[0][0] == columns[1][0]:
                continue
            found += 1
            if len(results) >= retain_limit:
                continue
            first_lower = columns[0][0] < columns[1][0]
            pointer_shaped = bool(
                width == POINTER_SIZE
                and all(0x10000 <= values[0] <= USER_ADDRESS_LIMIT for values in columns)
            )
            results.append(
                {
                    "offset_from_anchor": offset - radius,
                    "width": label,
                    "order": "anchor_1_lower" if first_lower else "anchor_2_lower",
                    "pointer_shaped": pointer_shaped,
                }
            )

    return {
        **header,
        "anchors": [f"0x{anchor:X}" for anchor in normalized],
        "radius": radius,
        "samples": samples,
        "interval_seconds": interval,
        "regions": region_details,
        "stable_differences_found": found,
        "stable_differences_reported": len(results),
        "results_truncated": found > len(results),
        "differences": results,
    }


def find_pointers_into_range(
    low: int,
    high: int,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_matches: int = 512,
    start_address: int = 0,
    max_address: int | None = None,
    region_filter: str = "private_heap",
) -> dict:
    """Find aligned 64-bit pointers whose target lands anywhere in [low, high).

    Unlike :func:`find_pointer_references`, which needs the exact target address,
    this locates whatever holds a pointer *into* an object whose base is unknown.
    Only referencing addresses, the offset hit within the range, and region
    attributes are reported -- never memory content.
    """
    if not 0 < low < high <= USER_ADDRESS_LIMIT:
        raise ValueError("require 0 < low < high <= user address limit")
    if high - low > 16 * 1024**2:
        raise ValueError("target range must be at most 16 MiB wide")
    if region_filter not in REGION_FILTERS:
        raise ValueError(f"region_filter must be one of {REGION_FILTERS}")
    budget = min(max(int(max_bytes), 0), SCAN_BYTES_CEILING)
    start, end = _clamp_window(start_address, max_address)

    matches: list[dict] = []
    found = 0
    hit_regions: list[dict] = []
    started = time.monotonic()

    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        window = _ScanWindow(process, start, end, region_filter)
        for region, base, size in window.regions():
            if window.bytes_scanned >= budget:
                window.truncated = True
                break
            aligned_base = base + (-base % POINTER_SIZE)
            aligned_size = size - (aligned_base - base)
            if aligned_size < POINTER_SIZE:
                continue
            region_hits = 0
            for chunk_base, data in window.chunks(
                aligned_base, aligned_size, budget, align=POINTER_SIZE
            ):
                values = np.frombuffer(data, dtype="<u8")
                for index in np.nonzero((values >= low) & (values < high))[0]:
                    found += 1
                    region_hits += 1
                    # Cap what is kept, never what is scanned: stopping the walk
                    # here would silently skip every higher-addressed region.
                    if len(matches) < max_matches:
                        matches.append(
                            {
                                "address": f"0x{chunk_base + int(index) * POINTER_SIZE:X}",
                                "target_offset": int(values[index]) - low,
                            }
                        )
            if region_hits:
                hit_regions.append({**region.as_dict(), "matches": region_hits})
        header = _header(process, started)

    return {
        **header,
        "target_range": {"low": f"0x{low:X}", "high": f"0x{high:X}", "size": high - low},
        "pointer_size": POINTER_SIZE,
        "scan": window.as_dict(),
        "match_regions": hit_regions,
        "referrers_found": found,
        "referrers_reported": len(matches),
        "results_truncated": found > len(matches),
        "matches": matches,
    }


COUNT_TARGET_MAX = 8192


def count_pointer_references(
    targets: list[int],
    *,
    expected_pid: int | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    start_address: int = 0,
    max_address: int | None = None,
    region_filter: str = "private_heap",
) -> dict:
    """Count aligned pointers to each of many targets in one pass.

    ``find_pointer_references`` retains addresses and so is capped at a handful
    of targets. Startup discovery needs the opposite trade: no addresses, but a
    count for every transport candidate at once, because the count is the
    signal — a deck that is MASTER carries roughly twenty more referrers than
    the same deck when it is not.

    Only counts keyed by target address are returned.
    """
    unique = sorted({int(target) for target in targets})
    if not unique or len(unique) > COUNT_TARGET_MAX:
        raise ValueError(f"targets must contain 1 to {COUNT_TARGET_MAX} entries")
    if any(not 0 < target <= USER_ADDRESS_LIMIT for target in unique):
        raise ValueError("targets must lie inside user address space")
    if region_filter not in REGION_FILTERS:
        raise ValueError(f"region_filter must be one of {REGION_FILTERS}")

    budget = min(max(int(max_bytes), 0), SCAN_BYTES_CEILING)
    start, end = _clamp_window(start_address, max_address)
    lookup = np.array(unique, dtype="<u8")
    counts = np.zeros(len(unique), dtype=np.int64)
    started = time.monotonic()

    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        if expected_pid is not None and process.pid != expected_pid:
            raise RuntimeError("rekordbox restarted during discovery")
        window = _ScanWindow(process, start, end, region_filter)
        for _region, base, size in window.regions():
            if window.bytes_scanned >= budget:
                window.truncated = True
                break
            aligned_base = base + (-base % POINTER_SIZE)
            aligned_size = size - (aligned_base - base)
            if aligned_size < POINTER_SIZE:
                continue
            for _chunk_base, data in window.chunks(
                aligned_base, aligned_size, budget, align=POINTER_SIZE
            ):
                values = np.frombuffer(data, dtype="<u8")
                # searchsorted keeps this linear in the chunk rather than in the
                # number of targets, which is what makes thousands affordable.
                position = np.searchsorted(lookup, values)
                position[position >= len(lookup)] = 0
                hit = lookup[position] == values
                if hit.any():
                    counts += np.bincount(position[hit], minlength=len(lookup))
        header = _header(process, started)

    return {
        **header,
        "pointer_size": POINTER_SIZE,
        "scan": window.as_dict(),
        "targets_tested": len(unique),
        "counts": {f"0x{target:X}": int(count) for target, count in zip(unique, counts)},
    }


TRANSPORT_PROBE_MAX = 8192


def probe_transport_candidates(
    bases: list[int],
    *,
    sample_rates: tuple[float, ...] = (44100.0, 48000.0),
    relative_tolerance: float = 1e-3,
    frames_offset: int = 0x10,
    seconds_offset: int = 0x18,
    expected_pid: int | None = None,
) -> dict:
    """Test given object bases against the transport self-consistency rule.

    ``find_transport_blocks`` searches the whole heap and must exclude a deck
    resting at position zero, because ``0 / rate == 0.0`` holds for any pair of
    zeroed slots and would otherwise flood the result. Applied to an already
    narrow candidate set it is safe to keep that case — which is exactly the
    deck the heap-wide rule cannot see.

    Reports which bases satisfy the rule and at which sample rate. Positions are
    never returned, only whether the pair is consistent and whether it is zero.
    """
    unique = sorted({int(base) for base in bases})
    if not unique or len(unique) > TRANSPORT_PROBE_MAX:
        raise ValueError(f"bases must contain 1 to {TRANSPORT_PROBE_MAX} entries")
    if relative_tolerance <= 0:
        raise ValueError("relative_tolerance must be positive")

    span = max(frames_offset, seconds_offset) + 8
    started = time.monotonic()
    rows: list[dict] = []
    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        if expected_pid is not None and process.pid != expected_pid:
            raise RuntimeError("rekordbox restarted during the transport probe")
        for base in unique:
            try:
                payload = process.read(base, span)
            except OSError:
                continue
            if len(payload) < span:
                continue
            frames = struct.unpack_from("<Q", payload, frames_offset)[0]
            seconds = struct.unpack_from("<d", payload, seconds_offset)[0]
            if not math.isfinite(seconds) or seconds < 0:
                continue
            if frames == 0 and seconds == 0.0:
                rows.append({"base": f"0x{base:X}", "sample_rate": None, "at_zero": True})
                continue
            if frames == 0 or seconds == 0.0:
                continue
            for rate in sample_rates:
                expected = frames / rate
                if abs(expected - seconds) <= relative_tolerance * max(expected, seconds):
                    rows.append(
                        {"base": f"0x{base:X}", "sample_rate": rate, "at_zero": False}
                    )
                    break
        header = _header(process, started)

    return {
        **header,
        "rule": "frames / sample_rate == seconds at the given offsets",
        "frames_offset": frames_offset,
        "seconds_offset": seconds_offset,
        "bases_tested": len(unique),
        "candidates_found": len(rows),
        "candidates_at_zero": sum(row["at_zero"] for row in rows),
        "candidates": rows,
    }


INTEGER_VALUE_TARGET_MAX = 32
INTEGER_VALUE_WIDTHS = {"u32": ("<u4", 4), "u64": ("<u8", 8)}


def find_integer_values(
    targets: dict[str, int],
    *,
    widths: tuple[str, ...] = ("u32", "u64"),
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_matches: int = 512,
    start_address: int = 0,
    max_address: int | None = None,
    region_filter: str = "private_heap",
) -> dict:
    """Find aligned integer slots holding caller-supplied values.

    The values come from the operator's own rekordbox database — a track id, a
    file size — so a hit says "this slot holds the id of the track the operator
    named", which is a label, not disclosed memory. Only addresses, widths and
    counts are returned.

    This is how a *live* deck object gets located when its title string cannot
    be followed: the title record turned out to sit in a static library
    structure, but a database id is the kind of field a deck keeps.
    """
    named = {str(name): int(value) for name, value in targets.items()}
    if not named or len(named) > INTEGER_VALUE_TARGET_MAX:
        raise ValueError(f"targets must contain 1 to {INTEGER_VALUE_TARGET_MAX} entries")
    if any(value < 0 for value in named.values()):
        raise ValueError("target values must be non-negative")
    chosen = tuple(dict.fromkeys(widths))
    if not chosen or any(width not in INTEGER_VALUE_WIDTHS for width in chosen):
        raise ValueError(f"widths must be chosen from {tuple(INTEGER_VALUE_WIDTHS)}")
    if region_filter not in REGION_FILTERS:
        raise ValueError(f"region_filter must be one of {REGION_FILTERS}")

    budget = min(max(int(max_bytes), 0), SCAN_BYTES_CEILING)
    start, end = _clamp_window(start_address, max_address)
    retain_limit = max(int(max_matches), 0)

    matches: dict[str, dict[str, list[str]]] = {
        name: {width: [] for width in chosen} for name in named
    }
    counts: dict[str, dict[str, int]] = {
        name: {width: 0 for width in chosen} for name in named
    }
    hit_regions: list[dict] = []
    started = time.monotonic()

    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        window = _ScanWindow(process, start, end, region_filter)
        for region, base, size in window.regions():
            if window.bytes_scanned >= budget:
                window.truncated = True
                break
            aligned_base = base + (-base % POINTER_SIZE)
            aligned_size = size - (aligned_base - base)
            if aligned_size < POINTER_SIZE:
                continue
            region_hits = 0
            for chunk_base, data in window.chunks(
                aligned_base, aligned_size, budget, align=POINTER_SIZE
            ):
                for width in chosen:
                    dtype, item = INTEGER_VALUE_WIDTHS[width]
                    fitting = [
                        name for name, value in named.items() if value < (1 << (item * 8))
                    ]
                    if not fitting:
                        continue
                    values = np.frombuffer(data, dtype=dtype)
                    wanted = np.array([named[name] for name in fitting], dtype=dtype)
                    hits = np.nonzero(np.isin(values, wanted))[0]
                    for index in hits:
                        value = int(values[index])
                        name = next(name for name in fitting if named[name] == value)
                        counts[name][width] += 1
                        region_hits += 1
                        if len(matches[name][width]) < retain_limit:
                            address = chunk_base + int(index) * item
                            matches[name][width].append(f"0x{address:X}")
            if region_hits:
                hit_regions.append({**region.as_dict(), "matches": region_hits})
        header = _header(process, started)

    return {
        **header,
        "widths": list(chosen),
        "targets": list(named),
        "scan": window.as_dict(),
        "match_regions": hit_regions,
        "matches": matches,
        "values_found": counts,
        "values_reported": {
            name: {width: len(addresses) for width, addresses in by_width.items()}
            for name, by_width in matches.items()
        },
        "results_truncated": {
            name: {
                width: counts[name][width] > len(addresses)
                for width, addresses in by_width.items()
            }
            for name, by_width in matches.items()
        },
    }


SELF_REFERENCE_DELTA_MAX = 0x10000
SELF_REFERENCE_BASE_MAX = 4096
SELF_REFERENCE_HIT_MAX = 4096


def find_self_referential_slots(
    *,
    expected_version: str | None = None,
    deltas: list[int],
    known_bases: dict[str, int] | None = None,
    max_delta: int = 0x1000,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_matches: int = 256,
    histogram_limit: int = 64,
    start_address: int = 0,
    max_address: int | None = None,
    region_filter: str = "private_heap",
) -> dict:
    """Find slots holding a pointer back to a fixed offset before themselves.

    A slot at ``A`` holding the value ``A - delta`` is a field pointing at the
    base of its own object. Unlike the transport rule
    (``frames / sample_rate == seconds``), this pattern does not depend on the
    values the object currently holds, so it can anchor an object whose play
    position is zero — the case that leaves the startup candidate set
    incomplete.

    The delta histogram says whether a given offset is distinctive or merely a
    common container shape, which is what keeps two observed instances from
    being mistaken for a rule. Only addresses, deltas and counts are returned.
    """
    requested = sorted({int(delta) for delta in deltas})
    if not requested:
        raise ValueError("at least one delta is required")
    if any(delta < 0 or delta % POINTER_SIZE for delta in requested):
        raise ValueError("deltas must be non-negative multiples of the pointer size")
    if not POINTER_SIZE <= max_delta <= SELF_REFERENCE_DELTA_MAX or max_delta % POINTER_SIZE:
        raise ValueError(
            f"max_delta must be a pointer-size multiple up to {SELF_REFERENCE_DELTA_MAX}"
        )
    if any(delta > max_delta for delta in requested):
        raise ValueError("every requested delta must be within max_delta")
    if region_filter not in REGION_FILTERS:
        raise ValueError(f"region_filter must be one of {REGION_FILTERS}")
    bases = {str(name): int(value) for name, value in (known_bases or {}).items()}
    if len(bases) > SELF_REFERENCE_BASE_MAX:
        raise ValueError(f"at most {SELF_REFERENCE_BASE_MAX} known bases per observation")
    if any(value <= 0 for value in bases.values()):
        raise ValueError("known bases must be positive addresses")

    budget = min(max(int(max_bytes), 0), SCAN_BYTES_CEILING)
    start, end = _clamp_window(start_address, max_address)
    retain_limit = max(int(max_matches), 0)

    buckets = max_delta // POINTER_SIZE + 1
    histogram = np.zeros(buckets, dtype=np.int64)
    requested_set = np.array(requested, dtype="<u8")
    base_values = np.fromiter(bases.values(), dtype="<u8", count=len(bases))
    label_of_base = {value: name for name, value in bases.items()}
    retained: dict[int, list[str]] = {delta: [] for delta in requested}
    found: dict[int, int] = {delta: 0 for delta in requested}
    known_hits: list[dict] = []
    known_found = 0
    hit_regions: list[dict] = []
    started = time.monotonic()

    step = np.uint64(POINTER_SIZE)
    limit = np.uint64(max_delta)
    mask_bits = np.uint64(POINTER_SIZE - 1)
    shift = np.uint64(3)

    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        if expected_version is not None and product_version(process.image_path()) != expected_version:
            raise RuntimeError("rekordbox executable version mismatch")
        window = _ScanWindow(process, start, end, region_filter)
        for region, base, size in window.regions():
            if window.bytes_scanned >= budget:
                window.truncated = True
                break
            aligned_base = base + (-base % POINTER_SIZE)
            aligned_size = size - (aligned_base - base)
            if aligned_size < POINTER_SIZE:
                continue
            region_hits = 0
            for chunk_base, data in window.chunks(
                aligned_base, aligned_size, budget, align=POINTER_SIZE
            ):
                values = np.frombuffer(data, dtype="<u8")
                addresses = np.uint64(chunk_base) + np.arange(
                    len(values), dtype=np.uint64
                ) * step
                # Unsigned arithmetic wraps when the value is above the slot, so a
                # forward pointer lands far outside the window and is filtered out.
                delta = addresses - values
                near = (delta <= limit) & ((delta & mask_bits) == 0) & (values != 0)
                if not near.any():
                    continue
                histogram += np.bincount(
                    (delta[near] >> shift).astype(np.int64), minlength=buckets
                )
                wanted = near & np.isin(delta, requested_set)
                for index in np.nonzero(wanted)[0]:
                    slot = chunk_base + int(index) * POINTER_SIZE
                    slot_delta = int(delta[index])
                    found[slot_delta] += 1
                    region_hits += 1
                    if len(retained[slot_delta]) < retain_limit:
                        retained[slot_delta].append(f"0x{slot:X}")
                if len(bases):
                    # Cross-check every near hit, not only the requested deltas:
                    # a known object may carry its self-pointer at some other
                    # offset, and that is exactly what we do not want to assume.
                    known = near & np.isin(values, base_values)
                    for index in np.nonzero(known)[0]:
                        known_found += 1
                        if len(known_hits) >= SELF_REFERENCE_HIT_MAX:
                            continue
                        target = int(values[index])
                        known_hits.append(
                            {
                                "label": label_of_base[target],
                                "base": f"0x{target:X}",
                                "slot_address": f"0x{chunk_base + int(index) * POINTER_SIZE:X}",
                                "delta": int(delta[index]),
                            }
                        )
            if region_hits:
                hit_regions.append({**region.as_dict(), "matches": region_hits})
        header = _header(process, started)

    ranked = [
        {
            "delta": index * POINTER_SIZE,
            "delta_hex": f"0x{index * POINTER_SIZE:X}",
            "slots": int(count),
            "requested": index * POINTER_SIZE in found,
        }
        for index, count in enumerate(histogram)
        if count
    ]
    ranked.sort(key=lambda row: (-row["slots"], row["delta"]))
    top = ranked[:histogram_limit]
    top_deltas = {row["delta"] for row in top}
    top.extend(row for row in ranked if row["requested"] and row["delta"] not in top_deltas)

    return {
        **header,
        "pointer_size": POINTER_SIZE,
        "max_delta": max_delta,
        "requested_deltas": [f"0x{delta:X}" for delta in requested],
        "scan": window.as_dict(),
        "match_regions": hit_regions,
        "self_referential_slots_total": int(histogram.sum()),
        "delta_histogram": top,
        "delta_histogram_distinct_deltas": len(ranked),
        "slots_found": {f"0x{delta:X}": count for delta, count in found.items()},
        "slots_reported": {
            f"0x{delta:X}": len(addresses) for delta, addresses in retained.items()
        },
        "results_truncated": {
            f"0x{delta:X}": found[delta] > len(addresses)
            for delta, addresses in retained.items()
        },
        "known_bases_tested": len(bases),
        "known_bases_matched": len({hit["base"] for hit in known_hits}),
        "known_base_hits_found": known_found,
        "known_base_hits_truncated": known_found > len(known_hits),
        "known_base_hits": known_hits,
        "matches": {f"0x{delta:X}": addresses for delta, addresses in retained.items()},
    }


def find_pointer_references(
    targets: list[int],
    *,
    expected_pid: int | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_matches: int = 128,
    start_address: int = 0,
    max_address: int | None = None,
    region_filter: str = "private_heap",
) -> dict:
    """Find aligned 64-bit little-endian pointers to the given addresses.

    Only referencing addresses and region attributes are returned; the pointed-to
    bytes are never read back into the result.
    """
    if not targets:
        raise ValueError("at least one target address is required")
    if len(targets) > POINTER_TARGET_MAX:
        raise ValueError(
            f"at most {POINTER_TARGET_MAX} target addresses per observation"
        )
    if region_filter not in REGION_FILTERS:
        raise ValueError(f"region_filter must be one of {REGION_FILTERS}")
    for target in targets:
        if not 0 < int(target) <= USER_ADDRESS_LIMIT:
            raise ValueError(f"target 0x{int(target):X} is outside user address space")
    budget = min(max(int(max_bytes), 0), SCAN_BYTES_CEILING)
    start, end = _clamp_window(start_address, max_address)

    needles = {int(t): int(t).to_bytes(POINTER_SIZE, "little") for t in targets}
    target_values = np.fromiter(needles, dtype="<u8")
    retain_limit = max(int(max_matches), 0)
    matches: dict[str, list[str]] = {f"0x{t:X}": [] for t in needles}
    match_counts: dict[str, int] = {f"0x{t:X}": 0 for t in needles}
    hit_regions: list[dict] = []
    started = time.monotonic()

    with ReadOnlyWindowsProcess(PROCESS_NAME) as process:
        if expected_pid is not None and process.pid != expected_pid:
            raise RuntimeError("rekordbox restarted during discovery")
        window = _ScanWindow(process, start, end, region_filter)
        for region, base, size in window.regions():
            if window.bytes_scanned >= budget:
                window.truncated = True
                break
            # Region bases are page aligned, so 8-byte aligned chunks never split a
            # pointer and no overlap window is needed.
            aligned_base = base + (-base % POINTER_SIZE)
            aligned_size = size - (aligned_base - base)
            if aligned_size < POINTER_SIZE:
                continue
            region_hits = 0
            for chunk_base, data in window.chunks(
                aligned_base, aligned_size, budget, align=POINTER_SIZE
            ):
                values = np.frombuffer(data, dtype="<u8")
                indexes = np.nonzero(np.isin(values, target_values))[0]
                for index in indexes:
                    target = int(values[index])
                    key = f"0x{target:X}"
                    address = chunk_base + int(index) * POINTER_SIZE
                    match_counts[key] += 1
                    region_hits += 1
                    if len(matches[key]) < retain_limit:
                        matches[key].append(f"0x{address:X}")
            if region_hits:
                hit_regions.append({**region.as_dict(), "matches": region_hits})
        header = _header(process, started)

    return {
        **header,
        "targets": [f"0x{t:X}" for t in needles],
        "pointer_size": POINTER_SIZE,
        "scan": window.as_dict(),
        "match_regions": hit_regions,
        "matches": matches,
        "referrers_found": match_counts,
        "referrers_reported": {
            key: len(addresses) for key, addresses in matches.items()
        },
        "results_truncated": {
            key: match_counts[key] > len(addresses)
            for key, addresses in matches.items()
        },
    }
