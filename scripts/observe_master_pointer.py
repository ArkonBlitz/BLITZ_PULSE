"""Decide what the MASTER-following pointer slots actually select.

``observe_master_state.py`` established *that* 292 slots switch with the MASTER
button (23.3x over chance, positive control passed, no truncation). Reducing
those to byte spans shows 20 of the 25 known transport referrers among them, so
the pointers that reference a transport block appear to re-target with MASTER.

"Appears to" is the whole question. A two-valued slot only proves it holds two
values; it does not prove the other value is the other deck's transport block.
This run reads each candidate slot in every MASTER state and reports the *name*
of what it selects — Deck 1's block, Deck 2's block, an address inside a known
transport region, or nothing known — so one pass separates a genuine
master-deck pointer from a neighbour that merely correlates.

The two slots at block+0xA0 hold a pointer to their own block and are included
as the positive control: if those do not read their own deck in every phase,
the instrument is wrong and the rest of the run means nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge.observation import (  # noqa: E402
    POINTER_TARGET_MAX,
    classify_pointer_state_targets,
)
from analyze_master_state import _analyse  # noqa: E402
from observe_master_state import CONFIRMATION_PHASES, _prompt, _beep, _write  # noqa: E402

SELF_POINTER_OFFSET = 0xA0


def _address(text: str) -> int:
    return int(text, 16)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--master-report", type=Path, required=True)
    parser.add_argument("--deck-report", type=Path, required=True)
    parser.add_argument("--deck2-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--countdown", type=int, default=3)
    args = parser.parse_args()

    master = json.loads(args.master_report.read_text(encoding="utf-8"))
    attribution = json.loads(args.deck_report.read_text(encoding="utf-8"))
    followup = json.loads(args.deck2_report.read_text(encoding="utf-8"))
    pid = int(master["source_pid"])
    discoveries = [attribution["discovery"], followup["discovery"]]
    if any(int(discovery["pid"]) != pid for discovery in discoveries):
        raise RuntimeError("source reports belong to different rekordbox processes")

    deck_of = {
        _address(candidate["frames_address"]) - 0x10: candidate["deck"]
        for candidate in master["transport_candidates"]
    }
    analysis = _analyse(master, deck_of)

    known_addresses: dict[str, int] = {}
    known_ranges: dict[str, tuple[int, int]] = {}
    region_size = {
        _address(region["base"]): int(region["size"])
        for discovery in discoveries
        for region in discovery["match_regions"]
    }
    for candidate in master["transport_candidates"]:
        deck = candidate["deck"]
        block = _address(candidate["frames_address"]) - 0x10
        known_addresses[f"deck{deck}_block"] = block
        known_addresses[f"deck{deck}_frames"] = block + 0x10
        region_base = _address(candidate["region_base"])
        if region_base in region_size:
            known_ranges[f"deck{deck}_region"] = (region_base, region_size[region_base])

    # Every transport block the pre-PLAY discovery pass produced. A pointer that
    # selects one of these rather than a confirmed deck is still a named answer.
    taken = set(known_addresses.values())
    for index, match in enumerate(
        match for discovery in discoveries for match in discovery["matches"]
    ):
        block = _address(match["frames_address"]) - 0x10
        if block in taken:
            continue
        known_addresses[f"discovery_block_{index:03d}"] = block
        taken.add(block)

    # Candidate slots: every transport referrer (the 5 that did not switch act as
    # the negative control) plus the switching spans that are not referrers.
    referrers = sorted(
        {
            _address(address)
            for addresses in master["pointer_topology"]["matches"].values()
            for address in addresses
        }
    )
    extra = sorted(
        _address(row["span_base"])
        for row in analysis["spans"]
        if not row["on_referrer_slot"] and "u64" in row["widths"]
    )
    slots = sorted({address for address in referrers + extra if address % 8 == 0})
    if len(slots) > POINTER_TARGET_MAX:
        slots = sorted(set(referrers)) + [
            address for address in extra if address not in set(referrers)
        ]
        slots = sorted(slots[:POINTER_TARGET_MAX])

    control_slots = {
        block + SELF_POINTER_OFFSET: f"deck{deck}_block" for block, deck in deck_of.items()
    }

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "observing",
        "source_pid": pid,
        "question": "does a transport referrer re-target between Deck 1 and Deck 2 with MASTER",
        "slots_tested": len(slots),
        "referrer_slots": [f"0x{address:X}" for address in referrers],
        "switching_referrer_slots": [row["span_base"] for row in analysis["pointer_slot_spans"]],
        "control_slots": {f"0x{address:X}": label for address, label in control_slots.items()},
        "phase_states": CONFIRMATION_PHASES,
    }
    _write(args.output, report)

    def prepare_phase(index: int, state: str) -> None:
        deck = 1 if state == "master_1" else 2
        repeated = index > 0 and CONFIRMATION_PHASES[index - 1] == state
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
        _prompt(f"{instruction} ({index + 1}/{len(CONFIRMATION_PHASES)})", args.countdown)

    classification = classify_pointer_state_targets(
        slots,
        known_addresses,
        known_ranges,
        CONFIRMATION_PHASES,
        prepare_phase,
        samples_per_phase=3,
        interval=0.1,
        expected_pid=pid,
    )
    report["classification"] = classification

    by_slot = {row["slot_address"]: row for row in classification["results"]}
    control_rows = []
    for address, expected in control_slots.items():
        row = by_slot.get(f"0x{address:X}")
        control_rows.append(
            {
                "slot_address": f"0x{address:X}",
                "expected_label": expected,
                "observed": row["state_labels"] if row else None,
                "holds_expected_in_every_phase": bool(
                    row and all(label == expected for label in row["phase_labels"])
                ),
            }
        )
    report["instrument_control"] = control_rows
    control_valid = bool(control_rows) and all(
        row["holds_expected_in_every_phase"] for row in control_rows
    )
    report["instrument_control_valid"] = control_valid

    following = [
        row for row in classification["results"] if row["selects_known_addresses_per_state"]
    ]
    control_addresses = {f"0x{address:X}" for address in control_slots}
    report["slots_selecting_a_named_target_per_state"] = [
        row for row in following if row["slot_address"] not in control_addresses
    ]
    report["slots_switching_between_unknown_values"] = [
        row
        for row in classification["results"]
        if row["distinct_values"] > 1 and not row["selects_known_addresses_per_state"]
    ]
    if not control_valid:
        report["status"] = "invalid_control_failed"
    elif report["slots_selecting_a_named_target_per_state"]:
        report["status"] = "complete_pointer_follows_master"
    else:
        report["status"] = "complete_no_named_pointer"
    _write(args.output, report)

    print("", flush=True)
    print(f"instrument control: {'OK' if control_valid else 'FAILED'}", flush=True)
    print(
        "MASTERで名前のあるターゲットを選ぶスロット: "
        f"{len(report['slots_selecting_a_named_target_per_state'])} / {len(slots)}",
        flush=True,
    )
    for row in report["slots_selecting_a_named_target_per_state"]:
        print(f"  {row['slot_address']}: {row['state_labels']}", flush=True)
    print(
        "既知でない2値を往復するスロット: "
        f"{len(report['slots_switching_between_unknown_values'])}",
        flush=True,
    )
    _beep(1300, 500)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
