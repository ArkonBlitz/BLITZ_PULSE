"""One-elevation clean-room experiment for transport-to-deck attribution.

The candidate set is rediscovered from its internal frames/seconds relation.
The operator then follows timed PLAY/STOP cues. Sampled values remain inside the
process; JSON contains addresses, counters, region attributes and movement
classification only.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

try:
    import winsound
except ImportError:  # pragma: no cover - Windows production path always has it
    winsound = None

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bridge.observation import (  # noqa: E402
    compare_static_windows,
    find_pointer_references,
    find_transport_blocks,
    watch_transport_candidates,
)
from scripts.observe_owner_fields import (  # noqa: E402
    enumerate_pair_predictions,
    select_anchors,
)


PHASES = [
    ("stopped_0", "stopped", "【両方停止】Deck 1 と Deck 2 を両方停止してください"),
    ("deck1_1", "deck1", "【Deck 1だけ再生】Deck 2は停止したままにしてください"),
    ("stopped_1", "stopped", "【両方停止】Deck 1 と Deck 2 を両方停止してください"),
    ("deck2_1", "deck2", "【Deck 2だけ再生】Deck 1は停止したままにしてください"),
    ("stopped_2", "stopped", "【両方停止】Deck 1 と Deck 2 を両方停止してください"),
    ("deck1_2", "deck1", "【Deck 1だけ再生】Deck 2は停止したままにしてください"),
    ("stopped_3", "stopped", "【両方停止】Deck 1 と Deck 2 を両方停止してください"),
    ("deck2_2", "deck2", "【Deck 2だけ再生】Deck 1は停止したままにしてください"),
    ("stopped_4", "stopped", "【両方停止】Deck 1 と Deck 2 を両方停止してください"),
    ("deck1_3", "deck1", "【Deck 1だけ再生】Deck 2は停止したままにしてください"),
    ("stopped_5", "stopped", "【両方停止】Deck 1 と Deck 2 を両方停止してください"),
    ("deck2_3", "deck2", "【Deck 2だけ再生】Deck 1は停止したままにしてください"),
    ("stopped_6", "stopped", "【両方停止】Deck 1 と Deck 2 を両方停止してください"),
]


def _beep(frequency: int, duration: int) -> None:
    if winsound is not None:
        try:
            winsound.Beep(frequency, duration)
        except RuntimeError:
            pass


def _write(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(report, indent=2), encoding="utf-8")
    temporary.replace(path)


def _countdown(instruction: str, seconds: int) -> None:
    print("", flush=True)
    print("=" * 72, flush=True)
    print(instruction, flush=True)
    print("EJECT・再LOAD・rekordbox再起動はしないでください。", flush=True)
    _beep(700, 180)
    input("表示どおりの状態になったことを確認して、Enterを押してください: ")
    for remaining in range(seconds, 0, -1):
        print(f"状態安定待ち：測定開始まで {remaining:2d} 秒", end="\r", flush=True)
        time.sleep(1)
    print("測定中です。この状態を維持してください。          ", flush=True)
    _beep(1100, 300)


def summarize(phases: list[dict], candidates: list[dict]) -> dict:
    addresses = [candidate["frames_address"] for candidate in candidates]
    buckets = {"stopped": [], "deck1": [], "deck2": []}
    for phase in phases:
        buckets[phase["expected_state"]].append(phase)

    rows = []
    for candidate_id, address in enumerate(addresses, 1):
        hits = {
            state: sum(
                1
                for phase in bucket
                for item in phase["observation"]["candidates"]
                if item["frames_address"] == address and item["rising_position"]
            )
            for state, bucket in buckets.items()
        }
        readable = all(
            item["readable_samples"] == phase["observation"]["samples"]
            for phase in phases
            for item in phase["observation"]["candidates"]
            if item["frames_address"] == address
        )
        consistent = all(
            item["consistent_samples"] == phase["observation"]["samples"]
            for phase in phases
            for item in phase["observation"]["candidates"]
            if item["frames_address"] == address
        )
        if hits == {"stopped": 0, "deck1": 3, "deck2": 0}:
            attribution = "DECK_1"
        elif hits == {"stopped": 0, "deck1": 0, "deck2": 3}:
            attribution = "DECK_2"
        else:
            attribution = "UNRESOLVED"
        rows.append(
            {
                "candidate_id": candidate_id,
                "frames_address": address,
                "stopped_hits": hits["stopped"],
                "deck1_hits": hits["deck1"],
                "deck2_hits": hits["deck2"],
                "all_samples_readable": readable,
                "all_samples_consistent": consistent,
                "attribution": attribution,
            }
        )

    stopped_trials = len(candidates) * len(buckets["stopped"])
    stopped_hits = sum(row["stopped_hits"] for row in rows)
    empirical_false_rate = stopped_hits / stopped_trials if stopped_trials else None
    rule_of_three_upper = (
        min(1.0, 3 / stopped_trials) if stopped_trials and stopped_hits == 0 else None
    )
    uniform_expected = 1 / (len(candidates) ** 2) if candidates else None
    attributed_rows = [row for row in rows if row["attribution"] != "UNRESOLVED"]
    instrument_valid = (
        bool(rows)
        and all(row["all_samples_readable"] for row in rows)
        and all(row["all_samples_consistent"] for row in attributed_rows)
    )
    attribution_complete = (
        sum(row["attribution"] == "DECK_1" for row in rows) == 1
        and sum(row["attribution"] == "DECK_2" for row in rows) == 1
    )
    return {
        "required_active_repetitions": 3,
        "stopped_control_phases": len(buckets["stopped"]),
        "stopped_control_trials": stopped_trials,
        "stopped_false_positive_hits": stopped_hits,
        "empirical_stopped_false_positive_rate": empirical_false_rate,
        "zero_hit_rule_of_three_rate_upper_bound": rule_of_three_upper,
        "uniform_null_expected_candidates_surviving_three_repetitions_per_deck": uniform_expected,
        "deck1_attributed": sum(row["attribution"] == "DECK_1" for row in rows),
        "deck2_attributed": sum(row["attribution"] == "DECK_2" for row in rows),
        # Background clocks and transient arithmetic coincidences among the
        # isolated candidates are differential decoys, not an instrument
        # failure. Every address must remain readable; strict frames/seconds
        # consistency is required for the candidates actually attributed.
        "series_valid": instrument_valid,
        "attribution_complete": attribution_complete,
        "candidates": rows,
    }


def build_static_topology(candidates: list[dict], pointer_report: dict) -> dict:
    """Attach source-region attributes to a pre-behaviour pointer census."""
    regions = pointer_report["match_regions"]
    rows = []
    for candidate_id, candidate in enumerate(candidates, 1):
        frames = int(candidate["frames_address"], 16)
        block_base = frames - 0x10
        key = f"0x{block_base:X}"
        referrers = []
        for address_text in pointer_report["matches"].get(key, []):
            address = int(address_text, 16)
            source = next(
                (
                    region
                    for region in regions
                    if int(region["base"], 16)
                    <= address
                    < int(region["base"], 16) + int(region["size"])
                ),
                None,
            )
            referrers.append(
                {
                    "address": address_text,
                    "source_region_base": source["base"] if source else None,
                    "source_region_size": source["size"] if source else None,
                    "offset_from_frames": address - frames,
                }
            )
        rows.append(
            {
                "candidate_id": candidate_id,
                "frames_address": candidate["frames_address"],
                "block_base": key,
                "transport_region_base": candidate.get("region_base"),
                "transport_region_matches": candidate.get("region_matches"),
                "nearest_neighbour": candidate.get("nearest_neighbour"),
                "referrers_found": pointer_report["referrers_found"].get(key, 0),
                "referrers": referrers,
            }
        )
    return {
        "scan": pointer_report["scan"],
        "candidate_count": len(rows),
        "results_truncated": any(pointer_report["results_truncated"].values()),
        "candidates": rows,
    }


def predict_from_static_topology(topology: dict) -> dict:
    """Make a pre-behaviour deck prediction from enumerated static topology.

    No fixed stride, fixed address, referrer-count threshold or known deck label
    participates. Shared-source support selects the pair. If top support ties, a
    pair may win only when it exactly exhausts its two-candidate transport region.
    Deck numbering uses the separately tracked transport-allocation-order
    hypothesis, never source-referrer order (which was prospectively refuted).
    """
    by_region: dict[str, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    frames_by_id = {}
    transport_region_by_id = {}
    transport_region_members: dict[str, set[int]] = defaultdict(set)
    for candidate in topology["candidates"]:
        candidate_id = candidate["candidate_id"]
        frames_by_id[candidate_id] = candidate["frames_address"]
        transport_region = candidate.get("transport_region_base")
        transport_region_by_id[candidate_id] = transport_region
        if transport_region is not None:
            transport_region_members[transport_region].add(candidate_id)
        for referrer in candidate["referrers"]:
            offset = referrer.get("offset_from_frames")
            if offset is None:
                offset = int(referrer["address"], 16) - int(candidate["frames_address"], 16)
            # A recurring +0x90 self/local reference belongs to the transport
            # block's own immediate neighbourhood. It does not connect two
            # independently allocated blocks, so exclude the surrounding page
            # before looking for a third-level shared owner region.
            if abs(offset) < 0x1000:
                continue
            region = referrer["source_region_base"]
            if region is not None:
                by_region[region][candidate_id].append(int(referrer["address"], 16))

    shared = []
    pair_counts: Counter[tuple[int, int]] = Counter()
    for region, targets in by_region.items():
        if len(targets) < 2:
            continue
        ids = tuple(sorted(targets))
        shared.append(
            {
                "source_region_base": region,
                "candidate_ids": list(ids),
                "distinct_candidates": len(ids),
                "referrer_counts": {str(key): len(targets[key]) for key in ids},
            }
        )
        if len(ids) == 2:
            pair_counts[ids] += 1

    if not pair_counts:
        return {"status": "UNRESOLVED", "shared_regions": shared}
    ranked = pair_counts.most_common()
    support = ranked[0][1]
    top_pairs = [pair for pair, count in ranked if count == support]
    tie_breaker = None
    if len(top_pairs) == 1:
        pair = top_pairs[0]
    else:
        exhaustive_pairs = []
        for candidate_pair in top_pairs:
            first_region = transport_region_by_id[candidate_pair[0]]
            second_region = transport_region_by_id[candidate_pair[1]]
            if (
                first_region is not None
                and first_region == second_region
                and transport_region_members[first_region] == set(candidate_pair)
            ):
                exhaustive_pairs.append(candidate_pair)
        if len(exhaustive_pairs) != 1:
            return {
                "status": "UNRESOLVED_TIED_PAIRS",
                "shared_regions": shared,
                "pair_support": {f"{a},{b}": count for (a, b), count in ranked},
                "two_candidate_region_tie_break_candidates": [
                    list(candidate_pair) for candidate_pair in exhaustive_pairs
                ],
            }
        pair = exhaustive_pairs[0]
        tie_breaker = "pair exactly exhausts one two-candidate transport region"

    lower, higher = sorted(pair, key=lambda candidate_id: int(frames_by_id[candidate_id], 16))
    return {
        # A zero-position deck block does not satisfy the discovery predicate
        # and can therefore be absent from this candidate set. This result is
        # useful for ranking experiments, but is not a complete startup result.
        "status": "HYPOTHESIS_ONLY_INCOMPLETE_CANDIDATE_SET",
        "candidate_set_complete": False,
        "incompleteness_reason": "zero-position transport blocks can be absent",
        "candidate_pair": list(pair),
        "pair_support": support,
        "pair_tie_breaker": tie_breaker,
        "numbering_hypothesis": "lower transport frames address is Deck 1",
        "validated": False,
        "prediction": {
            "deck1_candidate_id": lower,
            "deck1_frames_address": frames_by_id[lower],
            "deck2_candidate_id": higher,
            "deck2_frames_address": frames_by_id[higher],
        },
        "shared_regions": shared,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--interval", type=float, default=0.25)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    args = parser.parse_args()

    report: dict = {
        "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "discovering",
        "protocol": {
            "active_repetitions_per_deck": 3,
            "phase_count": len(PHASES),
            "countdown_seconds": args.countdown,
            "samples_per_phase": args.samples,
            "interval_seconds": args.interval,
        },
        "phases": [],
    }
    _write(args.output, report)

    print("全private heapからtransport候補を探索しています…", flush=True)
    discovery = find_transport_blocks(
        max_bytes=args.max_bytes,
        max_matches=4096,
        min_neighbour_distance=0x1000,
        max_sparse_region_matches=8,
    )
    report["discovery"] = discovery
    if discovery["scan"]["truncated"] or discovery["results_truncated"]:
        report["status"] = "invalid_incomplete_discovery"
        _write(args.output, report)
        raise RuntimeError("transport discovery did not complete")
    candidates = discovery["matches"]
    if not candidates:
        report["status"] = "invalid_no_candidates"
        _write(args.output, report)
        raise RuntimeError("no isolated transport candidates found")
    if len(candidates) > 64:
        report["status"] = "invalid_too_many_candidates"
        _write(args.output, report)
        raise RuntimeError(
            f"candidate union has {len(candidates)} entries; refusing to truncate the 64-candidate watch"
        )
    print(f"孤立候補を {len(candidates)} 件検出しました。PID={discovery['pid']}", flush=True)
    print("挙動を見る前に、全候補の静的な参照関係を列挙しています…", flush=True)
    block_bases = [int(candidate["frames_address"], 16) - 0x10 for candidate in candidates]
    pointer_report = find_pointer_references(
        block_bases,
        max_bytes=args.max_bytes,
        max_matches=256,
    )
    if pointer_report["pid"] != discovery["pid"]:
        report["status"] = "invalid_process_restarted"
        _write(args.output, report)
        raise RuntimeError("rekordbox restarted during static topology discovery")
    topology = build_static_topology(candidates, pointer_report)
    report["static_topology"] = topology
    report["static_prediction_before_behaviour"] = predict_from_static_topology(topology)
    print(
        "静的予測: " + report["static_prediction_before_behaviour"]["status"],
        flush=True,
    )
    static_pair_predictions = enumerate_pair_predictions(
        report["static_prediction_before_behaviour"]
    )
    if static_pair_predictions:
        print("PLAY前に全候補ペアのowner offsetを列挙しています…", flush=True)
        owner_comparisons = []
        for pair_prediction in static_pair_predictions:
            owner_selection = select_anchors(pair_prediction, topology)
            owner_comparison = compare_static_windows(
                [int(value, 16) for value in owner_selection["anchors"]],
                radius=0x400,
                samples=3,
                interval=0.1,
                max_results=8192,
                expected_pid=discovery["pid"],
            )
            topology_by_id = {
                int(row["candidate_id"]): row for row in topology["candidates"]
            }
            transport_comparison = compare_static_windows(
                [
                    int(topology_by_id[candidate_id]["frames_address"], 16)
                    for candidate_id in owner_selection["candidate_ids"]
                ],
                radius=0x400,
                samples=3,
                interval=0.1,
                max_results=8192,
                expected_pid=discovery["pid"],
            )
            owner_comparisons.append(
                {
                    "selection": owner_selection,
                    "comparison": owner_comparison,
                    "transport_comparison": transport_comparison,
                }
            )
        report["static_owner_fields_before_behaviour"] = {
            "pair_hypotheses_enumerated": len(owner_comparisons),
            "comparisons": owner_comparisons,
        }
    report["status"] = "observing"
    _write(args.output, report)

    for phase_index, (label, expected_state, instruction) in enumerate(PHASES, 1):
        print(f"段階 {phase_index}/{len(PHASES)}: {label}", flush=True)
        _countdown(instruction, args.countdown)
        observation = watch_transport_candidates(
            candidates,
            samples=args.samples,
            interval=args.interval,
            expected_pid=discovery["pid"],
        )
        report["phases"].append(
            {
                "label": label,
                "expected_state": expected_state,
                "observation": observation,
            }
        )
        _write(args.output, report)
        print(
            f"この段階は完了しました。上昇候補={observation['rising_candidates']}",
            flush=True,
        )
        _beep(850, 150)

    report["summary"] = summarize(report["phases"], candidates)
    report["status"] = (
        "complete"
        if report["summary"]["series_valid"]
        and report["summary"]["attribution_complete"]
        else "complete_unresolved"
        if report["summary"]["series_valid"]
        else "complete_invalid"
    )
    report["completed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write(args.output, report)
    print("", flush=True)
    print(f"全測定が完了しました -> {args.output}", flush=True)
    print(
        f"Deck1={report['summary']['deck1_attributed']} "
        f"Deck2={report['summary']['deck2_attributed']} "
        f"valid={report['summary']['series_valid']}",
        flush=True,
    )
    _beep(1300, 500)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
