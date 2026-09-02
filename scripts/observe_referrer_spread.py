"""Characterise *where* each transport candidate's referrers live.

The three-pass run settled the signal: the two deck blocks swapped referrer
counts with MASTER in exact anti-phase (23/2/22 against 2/23/2) while every
other candidate held its count across all three passes. So the count carries
MASTER. What it cannot do on its own is pick the deck out of one observation,
which is all a startup gets: an unrelated object sat on 62 referrers the whole
time, and several more held a steady 15-17.

Counts alone are therefore not enough, but counts are not all there is. The ~20
extra referrers of a master deck are MASTER pointers, and those were spread
across eleven separate neighbourhoods when they were last enumerated. A cache or
container holding a steady seventeen has no reason to be scattered that way.

So this records, for every candidate, not how many referrers it has but how
widely they are spread — distinct 64 KiB allocation granules, distinct 4 MiB
neighbourhoods, and the address span. The deck whose block is master is known
here from the previous run, so the rule can be judged against an answer rather
than invented to fit one.

Unattended: administrator rights, no operator action.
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
    count_pointer_references,
    find_pointer_references,
    find_self_referential_slots,
    probe_transport_candidates,
)

SELF_POINTER_DELTA = 0xA0
GRANULE_SHIFT = 16
NEIGHBOURHOOD_SHIFT = 22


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
    print(f"  {label}完了: {round(time.monotonic() - started, 1)} 秒", flush=True)
    return outcome["value"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    parser.add_argument("--delta", type=lambda value: int(value, 0), default=SELF_POINTER_DELTA)
    parser.add_argument("--min-referrers", type=int, default=1)
    parser.add_argument("--max-retained", type=int, default=128)
    args = parser.parse_args()

    known: dict[str, str] = {}
    if args.previous and args.previous.is_file():
        previous = json.loads(args.previous.read_text(encoding="utf-8"))
        passes = previous.get("passes", [])
        # The deck blocks are the candidates present in every pass whose count
        # moved between them; everything else held its count throughout.
        per_pass = [
            {row["base"]: row["referrers"] for row in pass_["ranking"]} for pass_ in passes
        ]
        for base in set().union(*per_pass) if per_pass else set():
            values = [seen.get(base) for seen in per_pass]
            if all(value is not None for value in values) and len(set(values)) > 1:
                known[base] = "deck_block_by_count_swap"
        known_pid = previous.get("source_pid")
    else:
        known_pid = None

    print("自己参照でオブジェクトを列挙しています…", flush=True)
    self_scan = _run_with_heartbeat(
        "自己参照走査",
        lambda: find_self_referential_slots(
            deltas=[args.delta], max_delta=0x2000, max_bytes=args.max_bytes, max_matches=8192
        ),
    )
    pid = self_scan["pid"]
    if known_pid is not None and pid != known_pid:
        raise RuntimeError(
            f"rekordbox is now PID {pid}, not {known_pid}; the known answer no longer applies"
        )
    key = f"0x{args.delta:X}"
    if self_scan["results_truncated"][key]:
        raise RuntimeError("self-pointer list was truncated; raise max_matches")
    bases = sorted(int(address, 16) - args.delta for address in self_scan["matches"][key])

    probe = probe_transport_candidates(bases, expected_pid=pid)
    candidates = [int(row["base"], 16) for row in probe["candidates"]]
    if not candidates:
        raise RuntimeError("no transport candidate survived the self-consistency rule")

    counts = _run_with_heartbeat(
        "参照元計数", lambda: count_pointer_references(candidates, max_bytes=args.max_bytes)
    )
    if counts["scan"]["truncated"]:
        raise RuntimeError("referrer count scan did not complete")

    wanted = [
        base
        for base in candidates
        if counts["counts"][f"0x{base:X}"] >= args.min_referrers
    ]
    print(f"参照元アドレスを取得します（{len(wanted)} 候補）…", flush=True)
    referrers: dict[str, list[str]] = {}
    for index in range(0, len(wanted), POINTER_TARGET_MAX):
        batch = wanted[index : index + POINTER_TARGET_MAX]
        scan = _run_with_heartbeat(
            f"参照元走査 {index // POINTER_TARGET_MAX + 1}",
            lambda batch=batch: find_pointer_references(
                batch, max_bytes=args.max_bytes, max_matches=args.max_retained
            ),
        )
        if scan["pid"] != pid:
            raise RuntimeError("rekordbox restarted during the referrer scan")
        if scan["scan"]["truncated"]:
            raise RuntimeError("referrer scan did not complete")
        referrers.update(scan["matches"])

    at_zero = {row["base"]: row["at_zero"] for row in probe["candidates"]}
    rows = []
    for base in candidates:
        label = f"0x{base:X}"
        addresses = [int(value, 16) for value in referrers.get(label, [])]
        external = [value for value in addresses if value != base + args.delta]
        rows.append(
            {
                "base": label,
                "referrers": counts["counts"][label],
                "referrers_retained": len(addresses),
                "retained_truncated": len(addresses) >= args.max_retained,
                "self_pointer_among_referrers": (base + args.delta) in addresses,
                "external_referrers": len(external),
                "distinct_granules": len({value >> GRANULE_SHIFT for value in external}),
                "distinct_neighbourhoods": len(
                    {value >> NEIGHBOURHOOD_SHIFT for value in external}
                ),
                "span": (max(external) - min(external)) if len(external) > 1 else 0,
                "at_zero": at_zero.get(label, False),
                "known": known.get(label),
                "referrer_addresses": [f"0x{value:X}" for value in sorted(addresses)],
            }
        )
    rows.sort(key=lambda row: (-row["distinct_granules"], -row["referrers"]))

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "complete",
        "source_pid": pid,
        "question": "does referrer spread identify the master deck from one observation",
        "self_pointer_delta": key,
        "objects_enumerated": len(bases),
        "transport_candidates": len(candidates),
        "candidates_at_zero": probe["candidates_at_zero"],
        "known_deck_blocks": known,
        "granule_shift": GRANULE_SHIFT,
        "neighbourhood_shift": NEIGHBOURHOOD_SHIFT,
        "candidates": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("", flush=True)
    print(f"候補 {len(candidates)} 件（位置0が {probe['candidates_at_zero']} 件）", flush=True)
    print("散らばり上位12件 (granules=64KiB粒度の別箇所数):", flush=True)
    print(f"  {'base':>15} {'refs':>5} {'ext':>5} {'gran':>5} {'nbhd':>5} {'zero':>5}  known", flush=True)
    for row in rows[:12]:
        print(
            f"  {row['base']:>15} {row['referrers']:>5} {row['external_referrers']:>5} "
            f"{row['distinct_granules']:>5} {row['distinct_neighbourhoods']:>5} "
            f"{str(row['at_zero']):>5}  {row['known'] or ''}",
            flush=True,
        )
    for label in known:
        row = next((item for item in rows if item["base"] == label), None)
        if row:
            print(
                f"既知のデッキblock {label}: 順位 {rows.index(row) + 1}/{len(rows)} "
                f"refs={row['referrers']} granules={row['distinct_granules']}",
                flush=True,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
