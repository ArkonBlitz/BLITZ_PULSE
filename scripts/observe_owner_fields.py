"""Enumerate static field relations around a statically selected transport pair.

The input pair and anchors come only from the pre-behaviour topology report.
Known Deck labels are deliberately not read. Output contains addresses, offsets,
counters, region attributes and relational classifications, never memory values.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bridge.observation import compare_static_windows  # noqa: E402


def select_anchors(static_prediction: dict, topology: dict) -> dict:
    pair = tuple(int(value) for value in static_prediction["candidate_pair"])
    if len(pair) != 2:
        raise ValueError("static prediction must name exactly two candidates")
    candidates = {int(row["candidate_id"]): row for row in topology["candidates"]}
    shared_regions = {
        row["source_region_base"]
        for row in static_prediction["shared_regions"]
        if set(int(value) for value in row["candidate_ids"]) == set(pair)
    }
    cross_pairs = []
    for region in shared_regions:
        sides = []
        for candidate_id in pair:
            refs = [
                int(referrer["address"], 16)
                for referrer in candidates[candidate_id]["referrers"]
                if referrer["source_region_base"] == region
                and abs(int(referrer["offset_from_frames"])) >= 0x1000
            ]
            sides.append(refs)
        for first in sides[0]:
            for second in sides[1]:
                cross_pairs.append(
                    {
                        "source_region_base": region,
                        "anchor_1": first,
                        "anchor_2": second,
                        "distance": abs(first - second),
                    }
                )
    if not cross_pairs:
        raise ValueError("no external cross-candidate anchor pair was found")
    cross_pairs.sort(key=lambda item: (item["distance"], item["anchor_1"], item["anchor_2"]))
    chosen = cross_pairs[0]
    return {
        "candidate_ids": list(pair),
        "source_region_base": chosen["source_region_base"],
        "anchors": [f"0x{chosen['anchor_1']:X}", f"0x{chosen['anchor_2']:X}"],
        "cross_pairs_enumerated": len(cross_pairs),
        "selection_rule": "minimum distance after enumerating every external cross-candidate pair",
    }


def enumerate_pair_predictions(static_prediction: dict) -> list[dict]:
    if static_prediction["status"] in {
        "PREDICTED",  # compatibility with archived observation reports
        "HYPOTHESIS_ONLY_INCOMPLETE_CANDIDATE_SET",
    }:
        return [static_prediction]
    if static_prediction["status"] == "UNRESOLVED_TIED_PAIRS":
        return [
            {
                "candidate_pair": [int(value) for value in key.split(",")],
                "shared_regions": static_prediction["shared_regions"],
            }
            for key in sorted(static_prediction["pair_support"])
        ]
    return []


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--radius", type=lambda value: int(value, 0), default=0x400)
    args = parser.parse_args()

    source = json.loads(args.source.read_text(encoding="utf-8"))
    static_prediction = source["static_prediction_before_behaviour"]
    pair_predictions = enumerate_pair_predictions(static_prediction)
    if not pair_predictions:
        raise RuntimeError("source report has no enumerable static candidate pairs")

    comparisons = []
    topology_by_id = {
        int(row["candidate_id"]): row for row in source["static_topology"]["candidates"]
    }
    for pair_prediction in pair_predictions:
        selection = select_anchors(pair_prediction, source["static_topology"])
        comparison = compare_static_windows(
            [int(value, 16) for value in selection["anchors"]],
            radius=args.radius,
            samples=3,
            interval=0.1,
            max_results=8192,
            expected_pid=int(source["discovery"]["pid"]),
        )
        transport_anchors = [
            int(topology_by_id[candidate_id]["frames_address"], 16)
            for candidate_id in selection["candidate_ids"]
        ]
        transport_comparison = compare_static_windows(
            transport_anchors,
            radius=args.radius,
            samples=3,
            interval=0.1,
            max_results=8192,
            expected_pid=int(source["discovery"]["pid"]),
        )
        comparisons.append(
            {
                "selection": selection,
                "comparison": comparison,
                "transport_comparison": transport_comparison,
            }
        )
    report = {
        "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "source_report": str(args.source),
        "pair_hypotheses_enumerated": len(comparisons),
        "comparisons": comparisons,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"{len(comparisons)}組の静的差分を列挙しました -> {args.output}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
