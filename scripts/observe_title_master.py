"""Look for a pointer that selects the MASTER deck's title record.

The transport side is settled: 19 slots hold the master deck's transport block
and re-target when MASTER moves. The audio-side objects around them carry no
pointer to the display side — the slots that switch alongside them are scalars,
not addresses — so identity cannot be reached from there.

This is the mirror experiment on the display side. rekordbox's own UI shows
which deck is master, so something on the display side must select between the
two decks' title records. The method is the one that worked for transport:
enumerate every pointer to a known title record, then see which of those slots
re-targets when MASTER moves.

If it exists, that pointer is zero-lag track identity: read it, follow it to the
title record, and the master deck's track is known the moment it changes —
without waiting for the History database.

Both halves run under one elevation: the referrer scan is unattended, and the
MASTER phases only start once the scan has produced a workable slot count.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge.observation import (  # noqa: E402
    CLASSIFY_SLOT_MAX,
    classify_pointer_state_targets,
    find_pointers_into_range,
)
from observe_master_identity import IDENTITY_PHASES  # noqa: E402
from observe_master_state import _beep, _prompt, _write  # noqa: E402


POINTER_STEP = 8


def _address(text: str) -> int:
    return int(text, 16)


def _run_with_heartbeat(label: str, call):
    started = time.monotonic()
    outcome: dict[str, object] = {}

    def work() -> None:
        try:
            outcome["value"] = call()
        except BaseException as error:  # noqa: BLE001 - re-raised on the main thread
            outcome["error"] = error

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    while worker.is_alive():
        worker.join(2.0)
        if worker.is_alive():
            print(f"  {label}… {round(time.monotonic() - started, 1)} 秒経過", flush=True)
    if "error" in outcome:
        raise outcome["error"]
    print(f"{label}完了: {round(time.monotonic() - started, 1)} 秒", flush=True)
    return outcome["value"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--identity-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    parser.add_argument("--radius", type=lambda value: int(value, 0), default=0x400)
    args = parser.parse_args()

    identity = json.loads(args.identity_report.read_text(encoding="utf-8"))
    pid = int(identity["source_pid"])

    titles: dict[str, int] = {}
    for site in identity["title_records"]["sites"]:
        for order, address in enumerate(site["signature_sites"]):
            titles[f"title{site['index']}_record_{order:02d}"] = _address(address)
    if len(titles) < 2:
        raise RuntimeError("two distinct title records are required to see a selection")

    known_addresses: dict[str, int] = dict(titles)
    for label, value in identity["classification"]["known_addresses"].items():
        if label.startswith("deck") and _address(value) not in set(known_addresses.values()):
            known_addresses[label] = _address(value)

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "scanning_referrers",
        "source_pid": pid,
        "question": "does a pointer select the MASTER deck's title record",
        "title_records": {label: f"0x{value:X}" for label, value in titles.items()},
        "phase_states": IDENTITY_PHASES,
    }
    _write(args.output, report)

    # Nothing points at the title string itself: it is stored inline in a larger
    # object, so the pointers to look for target that object's base, somewhere
    # before the string. Keep the window tight - a loose one pulled in 59
    # spurious referrers where the true count was 2.
    print(
        f"タイトルレコードの手前 0x{args.radius:X} を指すポインタを列挙しています…",
        flush=True,
    )
    known_addresses = dict(known_addresses)
    slots: set[int] = set()
    owner_offsets: dict[str, list[int]] = {}
    scans: dict[str, dict] = {}
    truncated = False
    for label, title_address in sorted(titles.items(), key=lambda item: item[1]):
        low = title_address - args.radius
        scan = _run_with_heartbeat(
            f"{label} 参照元走査",
            lambda low=low, title_address=title_address: find_pointers_into_range(
                low, title_address + POINTER_STEP, max_bytes=args.max_bytes,
                max_matches=CLASSIFY_SLOT_MAX,
            ),
        )
        if scan["pid"] != pid:
            raise RuntimeError("rekordbox restarted after the source observations")
        if scan["scan"]["truncated"]:
            report["status"] = "invalid_incomplete_pointer_scan"
            report["pointer_topology"] = scans
            _write(args.output, report)
            raise RuntimeError("pointer scan did not complete")
        scans[label] = {
            key: scan[key]
            for key in ("target_range", "scan", "referrers_found", "referrers_reported",
                        "results_truncated")
        }
        truncated = truncated or bool(scan["results_truncated"])
        offsets = []
        for match in scan["matches"]:
            address = _address(match["address"])
            if address % POINTER_STEP:
                continue
            slots.add(address)
            target = low + int(match["target_offset"])
            offset = title_address - target
            offsets.append(offset)
            owner_label = f"{label}_owner_m{offset:X}"
            if target not in set(known_addresses.values()):
                known_addresses[owner_label] = target
        owner_offsets[label] = sorted(set(offsets))
        print(f"  {label}: 参照元 {scan['referrers_found']} 件, "
              f"距離 {[hex(value) for value in owner_offsets[label][:12]]}", flush=True)

    report["pointer_topology"] = scans
    report["owner_offsets"] = {
        label: [f"0x{value:X}" for value in values] for label, values in owner_offsets.items()
    }
    shared = set.intersection(*(set(values) for values in owner_offsets.values())) if owner_offsets else set()
    report["shared_owner_offsets"] = sorted(f"0x{value:X}" for value in shared)
    slots = sorted(slots)
    report["slots_tested"] = len(slots)
    _write(args.output, report)

    print(f"両タイトルに共通する距離: {report['shared_owner_offsets']}", flush=True)
    if not slots:
        report["status"] = "complete_no_referrers"
        _write(args.output, report)
        print(
            f"手前 0x{args.radius:X} を指すポインタが0件でした。"
            "窓を広げるか、別の階層を探す必要があります。",
            flush=True,
        )
        return 0
    if truncated:
        # A truncated list still classifies, but the negative case would be
        # unsound: the selecting slot could be one of the ones not retained.
        print(
            f"警告: 参照元が {CLASSIFY_SLOT_MAX} 件の保持上限を超えました。"
            "陰性結果は結論になりません。",
            flush=True,
        )

    report["status"] = "observing"
    _write(args.output, report)

    def prepare_phase(index: int, state: str) -> None:
        deck = 1 if state == "master_1" else 2
        repeated = index > 0 and IDENTITY_PHASES[index - 1] == state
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
        _prompt(f"{instruction} ({index + 1}/{len(IDENTITY_PHASES)})", args.countdown)

    classification = classify_pointer_state_targets(
        slots,
        known_addresses,
        {},
        IDENTITY_PHASES,
        prepare_phase,
        samples_per_phase=3,
        interval=0.1,
        resolve_regions=True,
        expected_pid=pid,
    )
    report["classification"] = classification

    def title_group(label: str | None) -> str | None:
        """Which deck's title a label belongs to, record or containing object."""
        if not label or not label.startswith("title"):
            return None
        return label.split("_", 1)[0]

    selecting = []
    for row in classification["results"]:
        if not row["selects_a_distinct_label_per_state"]:
            continue
        groups = [title_group(label) for label in row["state_labels"].values()]
        # The point is not that the slot changed, but that it moved between the
        # two decks' titles.
        if all(groups) and len(set(groups)) == len(groups):
            selecting.append(row)
    report["slots_selecting_a_title_per_state"] = selecting
    report["slots_switching_at_all"] = [
        row for row in classification["results"] if row["distinct_values"] > 1
    ]
    report["status"] = (
        "complete_title_pointer_found" if selecting else "complete_no_title_pointer"
    )
    _write(args.output, report)

    print("", flush=True)
    print(f"検査したスロット: {len(slots)}", flush=True)
    print(f"MASTERでタイトルを切り替えるスロット: {len(selecting)}", flush=True)
    for row in selecting:
        print(f"  {row['slot_address']}: {row['state_labels']}", flush=True)
    print(f"何らかの2値を往復したスロット: {len(report['slots_switching_at_all'])}", flush=True)
    for row in report["slots_switching_at_all"][:15]:
        print(f"  {row['slot_address']}: {row['state_labels']}", flush=True)
    _beep(1300, 500)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
