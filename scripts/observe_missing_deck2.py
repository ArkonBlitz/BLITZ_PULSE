"""Focused clean-room follow-up for a Deck 2 false negative.

The normal attribution pass deliberately retained a small candidate union for
static topology analysis.  This follow-up watches every transport-shaped match
so we can determine whether the real Deck 2 block was filtered out.  Reports
contain addresses, counters and movement labels only, never sampled values.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    import winsound
except ImportError:  # pragma: no cover - Windows observation host only
    winsound = None

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bridge.observation import find_transport_blocks, watch_transport_candidates  # noqa: E402


PHASES = [
    ("stopped_0", "stopped", "【両方停止】Deck 1 と Deck 2 を両方停止してください"),
    ("deck2_1", "deck2", "【Deck 2だけ再生】Deck 1は停止したままにしてください"),
    ("stopped_1", "stopped", "【両方停止】Deck 1 と Deck 2 を両方停止してください"),
    ("deck2_2", "deck2", "【Deck 2だけ再生】Deck 1は停止したままにしてください"),
    ("stopped_2", "stopped", "【両方停止】Deck 1 と Deck 2 を両方停止してください"),
    ("deck2_3", "deck2", "【Deck 2だけ再生】Deck 1は停止したままにしてください"),
    ("stopped_3", "stopped", "【両方停止】Deck 1 と Deck 2 を両方停止してください"),
]


def _write(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def _beep(frequency: int, duration: int) -> None:
    if winsound is not None:
        winsound.Beep(frequency, duration)


def _countdown(instruction: str, seconds: int) -> None:
    print("", flush=True)
    print("=" * 72, flush=True)
    print(instruction, flush=True)
    print("EJECT・再LOAD・rekordbox再起動はしないでください。", flush=True)
    _beep(700, 250)
    input("表示どおりの状態になったことを確認して、Enterを押してください: ")
    for remaining in range(seconds, 0, -1):
        print(f"状態安定待ち：測定開始まで {remaining:2d} 秒", end="\r", flush=True)
        time.sleep(1)
    print("測定中です。この状態を維持してください。          ", flush=True)
    _beep(1100, 300)


def _summarize(phases: list[dict], candidates: list[dict]) -> dict:
    stopped = [phase for phase in phases if phase["expected_state"] == "stopped"]
    active = [phase for phase in phases if phase["expected_state"] == "deck2"]
    rows = []
    for candidate_id, candidate in enumerate(candidates, 1):
        address = candidate["frames_address"]

        def hits(bucket: list[dict]) -> int:
            return sum(
                1
                for phase in bucket
                for item in phase["observation"]["candidates"]
                if item["frames_address"] == address and item["rising_position"]
            )

        stopped_hits = hits(stopped)
        deck2_hits = hits(active)
        if stopped_hits == 0 and deck2_hits == len(active):
            rows.append(
                {
                    "candidate_id": candidate_id,
                    "frames_address": address,
                    "region_base": candidate["region_base"],
                    "region_matches": candidate["region_matches"],
                    "nearest_neighbour": candidate["nearest_neighbour"],
                    "stopped_hits": stopped_hits,
                    "deck2_hits": deck2_hits,
                    "attribution": "DECK_2",
                }
            )
    return {
        "deck2_attributed": len(rows),
        "attribution_complete": len(rows) == 1,
        "attributed_candidates": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--interval", type=float, default=0.25)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    args = parser.parse_args()

    report = {
        "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "discovering",
        "protocol": {"focus": "deck2", "phase_count": len(PHASES)},
        "phases": [],
    }
    _write(args.output, report)

    print("全private heapからフィルタ前のtransport候補を探索しています…", flush=True)
    discovery = find_transport_blocks(
        max_bytes=args.max_bytes,
        max_matches=4096,
        min_neighbour_distance=0,
        max_sparse_region_matches=None,
    )
    report["discovery"] = discovery
    if discovery["scan"]["truncated"] or discovery["results_truncated"]:
        report["status"] = "invalid_incomplete_discovery"
        _write(args.output, report)
        raise RuntimeError("transport discovery did not complete")

    # One address is one observation target.  Deduplication is exhaustive and
    # happens only after the full discovery scan has completed.
    candidates_by_address = {}
    for candidate in discovery["matches"]:
        candidates_by_address.setdefault(candidate["frames_address"], candidate)
    candidates = list(candidates_by_address.values())
    if not candidates or len(candidates) > 512:
        report["status"] = "invalid_candidate_count"
        report["unique_candidates"] = len(candidates)
        _write(args.output, report)
        raise RuntimeError(f"cannot watch {len(candidates)} unique candidates")

    report["unique_candidates"] = len(candidates)
    report["status"] = "observing"
    _write(args.output, report)
    print(f"全候補 {len(candidates)} 件を観測します。PID={discovery['pid']}", flush=True)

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
            {"label": label, "expected_state": expected_state, "observation": observation}
        )
        _write(args.output, report)
        print(f"この段階は完了しました。上昇候補={observation['rising_candidates']}", flush=True)
        _beep(850, 150)

    report["summary"] = _summarize(report["phases"], candidates)
    report["status"] = (
        "complete" if report["summary"]["attribution_complete"] else "complete_unresolved"
    )
    report["completed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write(args.output, report)
    print(f"追試が完了しました -> {args.output}", flush=True)
    print(f"Deck2={report['summary']['deck2_attributed']}", flush=True)
    _beep(1300, 500)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
