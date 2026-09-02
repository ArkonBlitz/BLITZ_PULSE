"""Test the block+0xA0 self-pointer as a static anchor for transport blocks.

Both behaviour-confirmed transport blocks hold a pointer to themselves at
``base + 0xA0``. Two instances are not a rule — the same reasoning produced the
retracted 0x780 stride — so this scans the whole private heap and asks three
questions the pair alone cannot answer:

1. How many slots anywhere hold a pointer back to a fixed offset before
   themselves, per offset? If 0xA0 is one of thousands of equally common
   container shapes it cannot select transports.
2. Do the transport blocks found by the position rule carry the self-pointer,
   and at which offset? The cross-check runs over every offset within the
   window, so an object whose self-pointer sits elsewhere is not missed.
3. Is the total small enough to enumerate at startup?

This matters because the position rule (``frames / sample_rate == seconds``)
cannot see a deck sitting at position 0 — the gap that leaves the startup
candidate set incomplete. A self-pointer does not depend on any value the
object currently holds, so it can anchor a stopped deck.

Unattended: it needs administrator rights but no operator action.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bridge.observation import (  # noqa: E402
    SELF_REFERENCE_BASE_MAX,
    find_self_referential_slots,
)

SELF_POINTER_DELTA = 0xA0


def _address(text: str) -> int:
    return int(text, 16)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--master-report", type=Path, required=True)
    parser.add_argument("--deck-report", type=Path, required=True)
    parser.add_argument("--deck2-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--delta", type=lambda value: int(value, 0), default=SELF_POINTER_DELTA)
    parser.add_argument("--max-delta", type=lambda value: int(value, 0), default=0x2000)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    args = parser.parse_args()

    master = json.loads(args.master_report.read_text(encoding="utf-8"))
    attribution = json.loads(args.deck_report.read_text(encoding="utf-8"))
    followup = json.loads(args.deck2_report.read_text(encoding="utf-8"))
    pid = int(master["source_pid"])
    discoveries = [attribution["discovery"], followup["discovery"]]
    if any(int(discovery["pid"]) != pid for discovery in discoveries):
        raise RuntimeError("source reports belong to different rekordbox processes")

    known_bases: dict[str, int] = {}
    confirmed: dict[str, int] = {}
    for candidate in master["transport_candidates"]:
        label = f"deck{candidate['deck']}_block"
        block = _address(candidate["frames_address"]) - 0x10
        known_bases[label] = block
        confirmed[label] = block
    taken = set(known_bases.values())
    for index, match in enumerate(
        match for discovery in discoveries for match in discovery["matches"]
    ):
        if len(known_bases) >= SELF_REFERENCE_BASE_MAX:
            break
        block = _address(match["frames_address"]) - 0x10
        if block in taken:
            continue
        known_bases[f"discovery_block_{index:03d}"] = block
        taken.add(block)

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "scanning",
        "source_pid": pid,
        "question": "is a self-pointer at a fixed offset a usable static anchor for transport blocks",
        "confirmed_blocks": {label: f"0x{value:X}" for label, value in confirmed.items()},
        "candidate_blocks_tested": len(known_bases),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    scan = find_self_referential_slots(
        deltas=[args.delta],
        known_bases=known_bases,
        max_delta=args.max_delta,
        max_bytes=args.max_bytes,
        max_matches=4096,
    )
    if scan["pid"] != pid:
        raise RuntimeError("rekordbox restarted after the source observations")
    report["scan_report"] = scan

    delta_key = f"0x{args.delta:X}"
    hits_by_base: dict[str, list[dict]] = {}
    for hit in scan["known_base_hits"]:
        hits_by_base.setdefault(hit["base"], []).append(hit)
    confirmed_rows = []
    for label, block in confirmed.items():
        key = f"0x{block:X}"
        deltas = sorted(hit["delta"] for hit in hits_by_base.get(key, []))
        confirmed_rows.append(
            {
                "label": label,
                "base": key,
                "self_pointer_deltas": [f"0x{value:X}" for value in deltas],
                "has_requested_delta": args.delta in deltas,
            }
        )
    report["confirmed_block_self_pointers"] = confirmed_rows

    candidate_hits = {
        base: sorted({hit["delta"] for hit in hits})
        for base, hits in hits_by_base.items()
    }
    with_requested = [
        base for base, deltas in candidate_hits.items() if args.delta in deltas
    ]
    report["candidate_blocks_with_a_self_pointer"] = len(candidate_hits)
    report["candidate_blocks_with_the_requested_delta"] = len(with_requested)
    report["control_valid"] = all(row["has_requested_delta"] for row in confirmed_rows)
    report["status"] = (
        "complete" if report["control_valid"] else "complete_confirmed_blocks_lack_the_offset"
    )
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("", flush=True)
    print(f"自己参照スロット総数 (delta<=0x{args.max_delta:X}): {scan['self_referential_slots_total']}", flush=True)
    print(f"delta {delta_key} のスロット数: {scan['slots_found'][delta_key]}"
          f" (truncated={scan['results_truncated'][delta_key]})", flush=True)
    print("delta 上位:", flush=True)
    for row in scan["delta_histogram"][:12]:
        mark = " <- requested" if row["requested"] else ""
        print(f"  {row['delta_hex']:>8}: {row['slots']}{mark}", flush=True)
    print(f"実Deck blockの自己ポインタ: ", flush=True)
    for row in confirmed_rows:
        print(f"  {row['label']} {row['base']}: {row['self_pointer_deltas']}", flush=True)
    print(
        f"transport候補 {len(known_bases)} 件のうち自己ポインタ保持 "
        f"{report['candidate_blocks_with_a_self_pointer']} 件 / "
        f"delta {delta_key} 保持 {report['candidate_blocks_with_the_requested_delta']} 件",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
