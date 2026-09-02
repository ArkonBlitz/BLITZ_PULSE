"""Chase the MASTER-following slots that do not point at a transport block.

The MASTER pointer is settled: 19 slots select the master deck's transport
block. But 17 further slots switch on the same 8-phase MASTER signature while
pointing at something the transport vocabulary cannot name, all sharing the
identity shape ``[0,0,1,0,1,1,0,1]``.

That matters for the product, not just the map. History has too much lag to
drive video, so track identity has to come from memory — and the display side
and the audio side have no direct pointer path between them (ruled out by a
full-heap scan in both directions). These 17 slots are a third route that scan
never covered: they belong to whatever object *holds* the master pointer, which
may reach the title side even though the transport block does not.

So this run asks two questions in one pass:

1. Does any MASTER-following slot point at a title record, or into the region a
   title record lives in? That would give zero-lag identity.
2. For the rest, *where* do they point? Values are resolved against the process
   region map, so an unknown target is reported as the address it is and the
   next hop is known. A value outside every mapped region is not an address and
   is never disclosed.

Titles must be passed exactly as rekordbox displays them, via ``--titles-file``
(UTF-8). A truncated title silently yields zero signature sites.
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
    POINTER_TARGET_MAX,
    classify_pointer_state_targets,
    find_title_records,
)
from analyze_master_state import _analyse  # noqa: E402
from observe_master_state import _beep, _prompt, _write  # noqa: E402

# Six phases with one adjacent repeat. The slots under test already survived the
# eight-phase screen, so this only has to confirm the same partition on a
# pre-specified set - and it costs the operator two fewer prompts.
IDENTITY_PHASES = ["master_1", "master_2", "master_2", "master_1", "master_2", "master_1"]


def _address(text: str) -> int:
    return int(text, 16)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--master-report", type=Path, required=True)
    parser.add_argument("--pointer-report", type=Path, required=True)
    parser.add_argument("--titles-file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    args = parser.parse_args()

    master = json.loads(args.master_report.read_text(encoding="utf-8"))
    pointer = json.loads(args.pointer_report.read_text(encoding="utf-8"))
    pid = int(master["source_pid"])
    if int(pointer["source_pid"]) != pid:
        raise RuntimeError("source reports belong to different rekordbox processes")

    titles = [
        line.strip()
        for line in args.titles_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not titles:
        raise RuntimeError("--titles-file contained no titles")

    deck_of = {
        _address(candidate["frames_address"]) - 0x10: candidate["deck"]
        for candidate in master["transport_candidates"]
    }
    analysis = _analyse(master, deck_of)

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "locating_titles",
        "source_pid": pid,
        "question": "does a MASTER-following slot reach the title side",
        "titles_supplied": len(titles),
        "phase_states": IDENTITY_PHASES,
    }
    _write(args.output, report)

    print(
        f"タイトルレコードを探索しています（{len(titles)}件 × 2エンコーディング、"
        "数分かかることがあります）…",
        flush=True,
    )
    started = time.monotonic()
    # The scan is one long call with no output of its own. Run it on a worker so
    # the console keeps ticking: a silent window invites being closed, and
    # closing it kills the process without running any handler.
    outcome: dict[str, object] = {}

    def work() -> None:
        try:
            outcome["records"] = find_title_records(titles, max_bytes=args.max_bytes)
        except BaseException as error:  # noqa: BLE001 - re-raised on the main thread
            outcome["error"] = error

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    while worker.is_alive():
        worker.join(2.0)
        if worker.is_alive():
            print(f"  走査中… {round(time.monotonic() - started, 1)} 秒経過", flush=True)
    try:
        if "error" in outcome:
            raise outcome["error"]
        records = outcome["records"]
    except BaseException as error:
        # An elevated window can be closed before anyone reads the traceback, so
        # the failure has to survive in the report. Exception text from these
        # helpers carries addresses and counters, never memory content.
        report["status"] = "invalid_title_scan_failed"
        report["failure"] = {
            "stage": "find_title_records",
            "exception": type(error).__name__,
            "message": str(error)[:500],
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        _write(args.output, report)
        raise
    print(f"探索完了: {round(time.monotonic() - started, 1)} 秒", flush=True)
    if records["pid"] != pid:
        raise RuntimeError("rekordbox restarted after the source observations")
    report["title_records"] = {
        "rule": records["rule"],
        "scan": records["scan"],
        "sites": [
            {
                "index": index,
                "signature_site_count": entry["signature_site_count"],
                "signature_sites": entry["signature_sites"],
                "utf16_offset": entry["utf16_offset"],
            }
            for index, entry in enumerate(records["needles"])
        ],
    }
    site_total = sum(entry["signature_site_count"] for entry in records["needles"])
    # Persist the scan result before anything downstream can fail: it is the
    # expensive half of the run and it must not be lost to a later bug.
    _write(args.output, report)
    print(f"タイトルレコード署名: {site_total} 件", flush=True)
    for index, entry in enumerate(records["needles"]):
        print(f"  title{index}: {entry['signature_site_count']} 件", flush=True)
    if not site_total:
        report["status"] = "invalid_no_title_records"
        _write(args.output, report)
        raise RuntimeError(
            "no title record matched. Check the titles against the rekordbox display; "
            "a missing trailing character produces exactly this result."
        )

    known_addresses: dict[str, int] = {}
    known_ranges: dict[str, tuple[int, int]] = {}
    for block, deck in deck_of.items():
        known_addresses[f"deck{deck}_block"] = block
    taken = set(known_addresses.values())
    # find_texts reports match_regions per needle, not once for the whole scan.
    region_by_base = {
        _address(region["base"]): region
        for entry in records["needles"]
        for region in entry["match_regions"]
    }
    for index, entry in enumerate(records["needles"]):
        for site_index, site in enumerate(entry["signature_sites"]):
            address = _address(site)
            if address in taken:
                continue
            known_addresses[f"title{index}_record_{site_index:02d}"] = address
            taken.add(address)
            for base, region in region_by_base.items():
                if base <= address < base + int(region["size"]):
                    known_ranges.setdefault(f"title{index}_region_{site_index:02d}",
                                            (base, int(region["size"])))
                    break

    # The slots that switch with MASTER but name no transport target, plus the
    # confirmed master pointers as the positive control.
    unknown_slots = sorted(
        _address(row["slot_address"])
        for row in pointer["slots_switching_between_unknown_values"]
        if _address(row["slot_address"]) % 8 == 0
    )
    control_slots = sorted(
        _address(row["slot_address"])
        for row in pointer["slots_selecting_a_named_target_per_state"]
    )
    extra = sorted(
        _address(row["span_base"])
        for row in analysis["spans"]
        if not row["on_referrer_slot"] and "u64" in row["widths"]
    )
    slots = sorted({*unknown_slots, *extra})
    budget = POINTER_TARGET_MAX - len(slots)
    slots = sorted({*slots, *control_slots[: max(budget, 0)]})
    control_used = [address for address in control_slots if address in set(slots)]

    report["slots_tested"] = len(slots)
    report["control_slots"] = [f"0x{address:X}" for address in control_used]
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
        known_ranges,
        IDENTITY_PHASES,
        prepare_phase,
        samples_per_phase=3,
        interval=0.1,
        resolve_regions=True,
        expected_pid=pid,
    )
    report["classification"] = classification

    by_slot = {row["slot_address"]: row for row in classification["results"]}
    control_rows = [by_slot[f"0x{address:X}"] for address in control_used]
    control_valid = bool(control_rows) and all(
        row["selects_known_addresses_per_state"]
        and set(row["state_labels"].values()) == {"deck1_block", "deck2_block"}
        for row in control_rows
    )
    report["instrument_control_valid"] = control_valid

    def touches_title(row: dict) -> bool:
        return any(
            label and (label.startswith("title") or label.startswith("in:title"))
            for label in row["phase_labels"]
        )

    control_set = {f"0x{address:X}" for address in control_used}
    report["slots_reaching_a_title_record"] = [
        row for row in classification["results"] if touches_title(row)
    ]
    report["slots_resolved_to_a_region"] = [
        row
        for row in classification["results"]
        if row["slot_address"] not in control_set
        and not touches_title(row)
        and any(label.startswith("region:") for label in row["phase_labels"])
    ]
    report["status"] = (
        "invalid_control_failed"
        if not control_valid
        else "complete_title_reached"
        if report["slots_reaching_a_title_record"]
        else "complete_no_title_reached"
    )
    _write(args.output, report)

    print("", flush=True)
    print(f"instrument control: {'OK' if control_valid else 'FAILED'}", flush=True)
    print(f"タイトル側に到達したスロット: {len(report['slots_reaching_a_title_record'])}", flush=True)
    for row in report["slots_reaching_a_title_record"]:
        print(f"  {row['slot_address']}: {row['state_labels']}", flush=True)
    print(f"飛び先がregionとして解決したスロット: {len(report['slots_resolved_to_a_region'])}", flush=True)
    for row in report["slots_resolved_to_a_region"][:20]:
        print(f"  {row['slot_address']}: {row['state_labels']}", flush=True)
    _beep(1300, 500)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
