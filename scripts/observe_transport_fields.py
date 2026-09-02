"""Look for the loaded track's length and tempo inside the deck's transport block.

Four routes to identity are closed, and they failed for one consistent reason:
everything that names a track — the title record, the database id, the file size
— lives in the library/database cache around 0x279C8-0x279CC, roughly 450 MB
away from the transport blocks, in structures that never move when MASTER moves.
The display side knows *what*; the audio side knows *which deck* and *where in
the track*. Nothing observed so far joins them.

A track id is a database concept, so the audio engine has no reason to hold one.
Its **length** and **tempo** are different: playback cannot work without them.
If the transport block carries them, the join stops needing a pointer at all —
read the master deck's length and BPM, look the pair up in the local database,
and identity arrives with no History write to wait for.

The test is self-validating. Both decks must show the *same offset* from their
block base, each holding *its own* track's value. One offset matching one deck
is a coincidence; the same offset matching both decks with different values,
one each, is a field. It also reveals which deck holds which track, which is
not otherwise known here.

Unattended: administrator rights, but no operator action and no MASTER phases —
length and tempo belong to the loaded track, not to the master state.
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bridge.observation import find_integer_values  # noqa: E402

SAMPLE_RATES = (44100, 48000)


def _encodings(track: dict) -> dict[str, int]:
    """Every plausible in-memory form of a length or tempo, as a bit pattern.

    Floats are searched as their bit patterns, so one integer scan covers f32
    and f64 without a second pass.
    """
    values: dict[str, int] = {}
    seconds = track.get("length_seconds")
    if isinstance(seconds, int) and seconds > 0:
        values["length_seconds"] = seconds
        values["length_ms"] = seconds * 1000
        for rate in SAMPLE_RATES:
            values[f"length_frames_{rate}"] = seconds * rate
        values["length_f32"] = struct.unpack("<I", struct.pack("<f", float(seconds)))[0]
        values["length_f64"] = struct.unpack("<Q", struct.pack("<d", float(seconds)))[0]
    bpm = track.get("bpm_x100")
    if isinstance(bpm, int) and bpm > 0:
        values["bpm_x100"] = bpm
        values["bpm_f32"] = struct.unpack("<I", struct.pack("<f", bpm / 100.0))[0]
        values["bpm_f64"] = struct.unpack("<Q", struct.pack("<d", bpm / 100.0))[0]
    return values


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fingerprints", type=Path, required=True)
    parser.add_argument("--master-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--before", type=lambda value: int(value, 0), default=0x1000)
    parser.add_argument("--after", type=lambda value: int(value, 0), default=0x4000)
    parser.add_argument(
        "--whole-heap",
        action="store_true",
        help="scan every private heap region instead of the deck windows, to settle "
             "whether these values exist anywhere at all and on which side they live",
    )
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    args = parser.parse_args()

    fingerprints = json.loads(args.fingerprints.read_text(encoding="utf-8"))
    master = json.loads(args.master_report.read_text(encoding="utf-8"))
    pid = int(master["source_pid"])

    decks = {
        f"deck{candidate['deck']}": int(candidate["frames_address"], 16) - 0x10
        for candidate in master["transport_candidates"]
    }
    targets: dict[str, int] = {}
    for track in fingerprints["tracks"]:
        for field, value in _encodings(track).items():
            targets[f"{track['label']}_{field}"] = value
    if len(set(targets.values())) != len(targets):
        # Two tracks sharing an encoding cannot be told apart by that field.
        collisions = {}
        for name, value in targets.items():
            collisions.setdefault(value, []).append(name)
        targets = {
            names[0]: value
            for value, names in collisions.items()
            if len(names) == 1
            for names in (names,)
        }

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "scanning",
        "source_pid": pid,
        "question": "does the transport block carry the loaded track's length or tempo",
        "deck_blocks": {label: f"0x{base:X}" for label, base in decks.items()},
        "window": {"before": args.before, "after": args.after},
        "targets": sorted(targets),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.whole_heap:
        # The narrow windows found nothing. Before concluding the audio side does
        # not carry these values, check whether they exist anywhere, and where.
        # Small integers (a raw second count, a BPM times 100) match all over a
        # heap, so the heap pass keeps only the distinctive encodings.
        distinctive = {
            name: value
            for name, value in targets.items()
            if not name.endswith(("_length_seconds", "_length_ms", "_bpm_x100"))
        }
        print(f"全private heapを走査しています（{len(distinctive)} 指紋）…", flush=True)
        started = time.monotonic()
        scan = find_integer_values(
            distinctive, widths=("u32", "u64"), max_bytes=args.max_bytes, max_matches=2048
        )
        if scan["pid"] != pid:
            raise RuntimeError("rekordbox restarted after the source observations")
        report["heap_scan"] = {
            key: scan[key] for key in ("scan", "values_found", "values_reported", "results_truncated")
        }
        buckets: dict[str, dict[str, int]] = {}
        near: list[dict] = []
        for name, by_width in scan["matches"].items():
            for width, addresses in by_width.items():
                for text in addresses:
                    address = int(text, 16)
                    key = f"0x{address >> 22 << 22:X}"
                    buckets.setdefault(key, {})
                    buckets[key][name] = buckets[key].get(name, 0) + 1
                    for label, base in decks.items():
                        if abs(address - base) <= 1 << 20:
                            near.append(
                                {
                                    "deck": label,
                                    "target": name,
                                    "width": width,
                                    "offset": f"{address - base:+#x}",
                                }
                            )
        report["heap_region_histogram"] = dict(
            sorted(buckets.items(), key=lambda item: -sum(item[1].values()))
        )
        report["hits_within_1mib_of_a_deck_block"] = near
        report["status"] = (
            "complete_values_near_a_deck" if near else "complete_values_absent_from_the_audio_side"
        )
        args.output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"走査完了: {round(time.monotonic() - started, 1)} 秒", flush=True)
        for name, by_width in scan["values_found"].items():
            print(f"  {name}: {by_width}", flush=True)
        print(f"デッキblockから1MiB以内のヒット: {len(near)} 件", flush=True)
        for row in near[:20]:
            print(f"  {row['deck']} {row['offset']} {row['target']}:{row['width']}", flush=True)
        print("4MiB領域別のヒット分布（上位8件）:", flush=True)
        for key, names in list(report["heap_region_histogram"].items())[:8]:
            print(f"  {key}: {sum(names.values())} 件 {sorted(names)[:4]}", flush=True)
        return 0

    hits: dict[str, dict[int, list[str]]] = {}
    scans: dict[str, dict] = {}
    for label, base in sorted(decks.items()):
        started = time.monotonic()
        print(f"{label} ({hex(base)}) 周辺を走査しています…", flush=True)
        scan = find_integer_values(
            targets,
            widths=("u32", "u64"),
            start_address=base - args.before,
            max_address=base + args.after,
            max_matches=256,
        )
        if scan["pid"] != pid:
            raise RuntimeError("rekordbox restarted after the source observations")
        scans[label] = {key: scan[key] for key in ("scan", "values_found", "results_truncated")}
        found: dict[int, list[str]] = {}
        for name, by_width in scan["matches"].items():
            for width, addresses in by_width.items():
                for address in addresses:
                    offset = int(address, 16) - base
                    found.setdefault(offset, []).append(f"{name}:{width}")
        hits[label] = found
        print(
            f"  {label}: ヒット {sum(len(names) for names in found.values())} 件 "
            f"({round(time.monotonic() - started, 1)} 秒)",
            flush=True,
        )

    report["scans"] = scans
    report["hits_per_deck"] = {
        label: {f"{offset:+#x}": names for offset, names in sorted(found.items())}
        for label, found in hits.items()
    }

    # The find: one offset, both decks, each naming its own track.
    structural = []
    labels = sorted(hits)
    if len(labels) == 2:
        left, right = labels
        for offset in sorted(set(hits[left]) & set(hits[right])):
            left_tracks = {name.split("_", 1)[0] for name in hits[left][offset]}
            right_tracks = {name.split("_", 1)[0] for name in hits[right][offset]}
            left_fields = {name.split(":")[0].split("_", 1)[1] for name in hits[left][offset]}
            right_fields = {name.split(":")[0].split("_", 1)[1] for name in hits[right][offset]}
            if left_tracks & right_tracks or not (left_fields & right_fields):
                continue
            structural.append(
                {
                    "offset": f"{offset:+#x}",
                    "fields": sorted(left_fields & right_fields),
                    left: sorted(hits[left][offset]),
                    right: sorted(hits[right][offset]),
                }
            )
    report["structural_offsets"] = structural
    report["status"] = (
        "complete_field_found" if structural else "complete_no_shared_offset"
    )
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("", flush=True)
    for label in labels:
        print(f"{label} ヒットoffset: {sorted(f'{o:+#x}' for o in hits[label])[:16]}", flush=True)
    print(f"両デッキ共通・別トラックのoffset: {len(structural)} 件", flush=True)
    for row in structural:
        print(f"  {row['offset']} fields={row['fields']}", flush=True)
        for label in labels:
            print(f"      {label}: {row[label]}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
