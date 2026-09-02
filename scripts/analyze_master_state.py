"""Offline reduction of a MASTER-state observation report.

Reads only reports already written by ``observe_master_state.py``; it never
touches the rekordbox process, so it needs no elevation. Output stays within the
clean-room rule: addresses, offsets and counts only.

Three reductions are applied to the raw signature matches:

1. **Width de-duplication.** ``watch_state_signatures`` tests u8/u16/u32/u64 at
   every alignment, so one changing byte is reported up to four times. Matches
   are merged into byte spans; a span whose bytes are covered by u8 witnesses is
   the same finding seen at several widths, not independent evidence.
2. **Referrer coincidence.** Every window was centred on a pointer slot that
   references a behaviour-confirmed transport block. If a u64 match sits exactly
   on such a referrer address, the pointer *itself* re-targets with MASTER —
   a Deck 1/Deck 2 relation rather than a neighbourhood correlation.
3. **Repeated shape.** Offsets that recur at the same distance from a referrer
   across several windows indicate a field of a repeated structure.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

WIDTH_BYTES = {"u8": 1, "u16": 2, "u32": 4, "u64": 8}


def _address(text: str) -> int:
    return int(text, 16)


def _referrer_index(pointer_topology: dict) -> dict[int, list[int]]:
    """referrer address -> transport block bases it points at."""
    index: dict[int, list[int]] = defaultdict(list)
    for target, addresses in pointer_topology["matches"].items():
        for address in addresses:
            index[_address(address)].append(_address(target))
    return index


def _spans(matches: list[dict]) -> list[dict]:
    """Merge overlapping matches into byte spans."""
    items = sorted(
        (_address(row["address"]), WIDTH_BYTES[row["width"]], row) for row in matches
    )
    spans: list[dict] = []
    for start, size, row in items:
        end = start + size
        if spans and start < spans[-1]["end"]:
            span = spans[-1]
            span["end"] = max(span["end"], end)
            span["members"].append(row)
        else:
            spans.append(
                {
                    "start": start,
                    "end": end,
                    "window_base": _address(row["window_base"]),
                    "members": [row],
                }
            )
    return spans


def _analyse(report: dict, deck_of: dict[int, int]) -> dict:
    comparison = report["master_state_comparison"]
    matches = comparison["matches"]
    referrers = _referrer_index(report["pointer_topology"])

    width_histogram = Counter(row["width"] for row in matches)
    spans = _spans(matches)

    byte_witnesses: set[int] = set()
    for row in matches:
        if row["width"] == "u8":
            byte_witnesses.add(_address(row["address"]))

    span_rows: list[dict] = []
    for span in spans:
        widths = sorted({row["width"] for row in span["members"]}, key=lambda w: WIDTH_BYTES[w])
        u8_bytes = sorted(byte_witnesses & set(range(span["start"], span["end"])))
        nearest = None
        for address, targets in referrers.items():
            distance = span["start"] - address
            if nearest is None or abs(distance) < abs(nearest["distance"]):
                nearest = {
                    "referrer": address,
                    "distance": distance,
                    "targets": targets,
                }
        exact = referrers.get(span["start"])
        span_rows.append(
            {
                "span_base": f"0x{span['start']:X}",
                "span_bytes": span["end"] - span["start"],
                "window_base": f"0x{span['window_base']:X}",
                "window_offset": span["start"] - span["window_base"],
                "widths": widths,
                "match_count": len(span["members"]),
                "u8_witness_count": len(u8_bytes),
                "on_referrer_slot": exact is not None,
                "referrer_targets": [f"0x{value:X}" for value in exact] if exact else [],
                "referrer_target_decks": sorted({deck_of[value] for value in exact}) if exact else [],
                "nearest_referrer": f"0x{nearest['referrer']:X}" if nearest else None,
                "nearest_referrer_distance": nearest["distance"] if nearest else None,
                "nearest_referrer_decks": (
                    sorted({deck_of[value] for value in nearest["targets"]}) if nearest else []
                ),
            }
        )

    span_rows.sort(key=lambda row: _address(row["span_base"]))

    # A wider match whose bytes carry no u8 witness would mean the reduction is
    # unsound; report it rather than assume it cannot happen.
    spans_without_u8 = [row for row in span_rows if row["u8_witness_count"] == 0]

    distance_histogram = Counter(
        row["nearest_referrer_distance"]
        for row in span_rows
        if row["nearest_referrer_distance"] is not None
    )
    repeated_distances = [
        {
            "distance": distance,
            "distance_hex": f"{'-' if distance < 0 else ''}0x{abs(distance):X}",
            "spans": count,
            "windows": len(
                {
                    row["window_base"]
                    for row in span_rows
                    if row["nearest_referrer_distance"] == distance
                }
            ),
        }
        for distance, count in distance_histogram.most_common()
        if count > 1
    ]
    repeated_distances.sort(key=lambda row: (-row["windows"], -row["spans"]))

    pointer_slot_spans = [row for row in span_rows if row["on_referrer_slot"]]
    u64_spans = [row for row in span_rows if "u64" in row["widths"]]

    return {
        "source_pid": report["source_pid"],
        "phase_states": comparison["phase_states"],
        "raw_matches": len(matches),
        "raw_matches_by_width": dict(width_histogram),
        "expected_signature_matches": comparison["expected_signature_matches"],
        "enrichment_ratio": comparison["enrichment_ratio"],
        "results_truncated": comparison["results_truncated"],
        "distinct_spans": len(span_rows),
        "spans_without_u8_witness": len(spans_without_u8),
        "referrers_total": sum(
            len(addresses) for addresses in report["pointer_topology"]["matches"].values()
        ),
        "referrer_slots_switching_with_master": len(pointer_slot_spans),
        "spans_containing_a_u64_match": len(u64_spans),
        "repeated_referrer_distances": repeated_distances[:20],
        "pointer_slot_spans": pointer_slot_spans,
        "spans": span_rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = json.loads(args.report.read_text(encoding="utf-8"))
    deck_of = {
        _address(candidate["frames_address"]) - 0x10: candidate["deck"]
        for candidate in report["transport_candidates"]
    }
    result = _analyse(report, deck_of)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    print(f"raw matches            : {result['raw_matches']} {result['raw_matches_by_width']}")
    print(f"distinct byte spans    : {result['distinct_spans']}")
    print(f"spans without u8       : {result['spans_without_u8_witness']}")
    print(f"referrer slots flipping: {result['referrer_slots_switching_with_master']}"
          f" / {result['referrers_total']}")
    print(f"spans with a u64 match : {result['spans_containing_a_u64_match']}")
    print("repeated referrer distances (distance, spans, windows):")
    for row in result["repeated_referrer_distances"][:10]:
        print(f"  {row['distance_hex']:>10} spans={row['spans']:3d} windows={row['windows']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
