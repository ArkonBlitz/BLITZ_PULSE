"""Clean-room MASTER-state observation anchored by behaviour-confirmed transports."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

try:
    import winsound
except ImportError:  # pragma: no cover
    winsound = None

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bridge.observation import (  # noqa: E402
    STATE_WATCH_BYTES_MAX,
    find_pointer_references,
    watch_state_signatures,
    watch_transport_candidates,
)


MASTER_PHASES = ["master_1", "master_2", "master_1", "master_2", "master_1"]
CONFIRMATION_PHASES = [
    "master_2",
    "master_2",
    "master_1",
    "master_2",
    "master_1",
    "master_1",
    "master_2",
    "master_1",
]


def _write(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def _beep(frequency: int, duration: int) -> None:
    if winsound is not None:
        winsound.Beep(frequency, duration)


def _prompt(text: str, countdown: int) -> None:
    print("", flush=True)
    print("=" * 72, flush=True)
    print(text, flush=True)
    print("EJECT・再LOAD・rekordbox再起動はしないでください。", flush=True)
    _beep(700, 250)
    input("状態を確認してEnterを押してください: ")
    for remaining in range(countdown, 0, -1):
        print(f"状態安定待ち：測定開始まで {remaining:2d} 秒", end="\r", flush=True)
        time.sleep(1)
    print("測定中です。この状態を維持してください。          ", flush=True)
    _beep(1100, 300)


def _load_actual_transports(deck_report: Path, deck2_report: Path) -> tuple[int, list[dict]]:
    attribution = json.loads(deck_report.read_text(encoding="utf-8"))
    followup = json.loads(deck2_report.read_text(encoding="utf-8"))
    pid = int(attribution["discovery"]["pid"])
    if int(followup["discovery"]["pid"]) != pid:
        raise RuntimeError("source reports belong to different rekordbox processes")
    deck1_rows = [
        row for row in attribution["summary"]["candidates"] if row["attribution"] == "DECK_1"
    ]
    deck2_rows = list(followup["summary"]["attributed_candidates"])
    if len(deck1_rows) != 1 or len(deck2_rows) != 1:
        raise RuntimeError("source reports do not contain exactly one behavioural candidate per deck")
    discovery_by_address = {
        row["frames_address"]: row
        for row in attribution["discovery"]["matches"] + followup["discovery"]["matches"]
    }
    candidates = []
    for deck, row in ((1, deck1_rows[0]), (2, deck2_rows[0])):
        candidate = dict(discovery_by_address[row["frames_address"]])
        candidate["deck"] = deck
        candidates.append(candidate)
    return pid, candidates


def _containing_region(address: int, regions: list[dict]) -> dict | None:
    return next(
        (
            region
            for region in regions
            if int(region["base"], 16) <= address < int(region["base"], 16) + int(region["size"])
        ),
        None,
    )


def _merge_windows(windows: list[tuple[int, int]]) -> list[tuple[int, int]]:
    spans = sorted((base, base + size) for base, size in windows if size > 0)
    merged: list[list[int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end - start) for start, end in merged]


def _windows_around_referrers(pointer_report: dict, radius: int) -> list[tuple[int, int]]:
    regions = pointer_report["match_regions"]
    windows = []
    for addresses in pointer_report["matches"].values():
        for address_text in addresses:
            address = int(address_text, 16)
            region = _containing_region(address, regions)
            if region is None:
                continue
            region_start = int(region["base"], 16)
            region_end = region_start + int(region["size"])
            start = max(region_start, address - radius)
            end = min(region_end, address + radius)
            start -= start % 8
            end -= end % 8
            if end > start:
                windows.append((start, end - start))
    return _merge_windows(windows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--deck-report", type=Path, required=True)
    parser.add_argument("--deck2-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--confirmation-source", type=Path)
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--radius", type=lambda value: int(value, 0), default=0x2000)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    args = parser.parse_args()

    pid, transports = _load_actual_transports(args.deck_report, args.deck2_report)
    confirmation = (
        json.loads(args.confirmation_source.read_text(encoding="utf-8"))
        if args.confirmation_source
        else None
    )
    phases = CONFIRMATION_PHASES if confirmation else MASTER_PHASES
    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "discovering_referrers",
        "source_pid": pid,
        "transport_candidates": [
            {key: value for key, value in candidate.items() if key != "sample_rate"}
            for candidate in transports
        ],
        "prospective_confirmation": bool(confirmation),
    }
    _write(args.output, report)

    if confirmation:
        if int(confirmation["source_pid"]) != pid:
            raise RuntimeError("confirmation source belongs to a different rekordbox process")
        windows = [
            (int(window["base"], 16), int(window["size"]))
            for window in confirmation["watch_windows"]
        ]
        report["prospective_targets"] = list(
            confirmation["master_state_comparison"]["matches"]
        )
        report["pointer_topology"] = confirmation["pointer_topology"]
    else:
        block_bases = [int(candidate["frames_address"], 16) - 0x10 for candidate in transports]
        print("実Deck transportへの参照元を全private heapから列挙しています…", flush=True)
        pointers = find_pointer_references(block_bases, max_bytes=args.max_bytes, max_matches=256)
        report["pointer_topology"] = pointers
        if pointers["pid"] != pid:
            raise RuntimeError("rekordbox restarted after the source observations")
        if pointers["scan"]["truncated"] or any(pointers["results_truncated"].values()):
            report["status"] = "invalid_incomplete_pointer_scan"
            _write(args.output, report)
            raise RuntimeError("pointer scan did not complete")
        windows = _windows_around_referrers(pointers, args.radius)
    report["watch_windows"] = [
        {"base": f"0x{base:X}", "size": size} for base, size in windows
    ]
    if not windows:
        report["status"] = "invalid_no_referrer_windows"
        _write(args.output, report)
        raise RuntimeError("no external referrer windows found")
    total_window_bytes = sum(size for _, size in windows)
    report["total_watch_window_bytes"] = total_window_bytes
    if total_window_bytes > STATE_WATCH_BYTES_MAX:
        report["status"] = "invalid_watch_windows_too_large"
        _write(args.output, report)
        raise RuntimeError(
            f"referrer windows total {total_window_bytes} bytes; "
            f"limit is {STATE_WATCH_BYTES_MAX}"
        )

    print("最初にDeck 1 transportを陽性対照で確認します。", flush=True)
    _prompt("【Deck 1だけ再生】Deck 2は停止したままにしてください", args.countdown)
    control_play = watch_transport_candidates(
        transports, samples=12, interval=0.25, expected_pid=pid
    )
    _prompt("【両方停止】Deck 1 と Deck 2を停止してください", args.countdown)
    control_stop = watch_transport_candidates(
        transports, samples=12, interval=0.25, expected_pid=pid
    )
    report["instrument_control"] = {"deck1_play": control_play, "stopped": control_stop}
    play_rows = control_play["candidates"]
    stop_rows = control_stop["candidates"]
    control_valid = (
        play_rows[0]["rising_position"]
        and not play_rows[1]["rising_position"]
        and not any(row["rising_position"] for row in stop_rows)
    )
    report["instrument_control_valid"] = control_valid
    if not control_valid:
        report["status"] = "invalid_control_failed"
        _write(args.output, report)
        raise RuntimeError("Deck 1 positive control failed")

    def prepare_phase(index: int, state: str) -> None:
        deck = 1 if state == "master_1" else 2
        repeated = index > 0 and phases[index - 1] == state
        if repeated:
            instruction = (
                f"【何も操作しない】Deck {deck} のMASTER表示を維持してください。"
                "MASTERボタンもフェーダー類も触らず、Enterだけ押してください"
            )
        else:
            instruction = (
                f"【MASTERボタンだけ操作】Deck {deck} をMASTERにしてください。"
                "縦フェーダー・クロスフェーダー・その他の操作はしないでください"
            )
        _prompt(f"{instruction} ({index + 1}/{len(phases)})", args.countdown)

    report["status"] = "observing_master"
    _write(args.output, report)
    comparison = watch_state_signatures(
        windows,
        phases,
        prepare_phase,
        samples_per_phase=3,
        interval=0.1,
        max_results=8192,
        expected_pid=pid,
    )
    report["master_state_comparison"] = comparison
    if confirmation:
        observed = {
            (item["address"], item["width"], item["window_base"])
            for item in comparison["matches"]
        }
        targets = {
            (item["address"], item["width"], item["window_base"])
            for item in report["prospective_targets"]
        }
        report["prospective_targets_confirmed"] = len(observed & targets)
        report["prospective_targets_total"] = len(targets)
        report["status"] = (
            "complete_confirmed" if targets and targets <= observed else "complete_not_confirmed"
        )
    else:
        report["status"] = "complete" if comparison["signature_matches_found"] else "complete_null"
    _write(args.output, report)
    print(
        "MASTER観測完了: "
        f"候補={comparison['signature_matches_found']} "
        f"期待={comparison['expected_signature_matches']} "
        f"濃縮={comparison['enrichment_ratio']}",
        flush=True,
    )
    _beep(1300, 500)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
