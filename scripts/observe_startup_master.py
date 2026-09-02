"""Find the MASTER deck from nothing but rules, then prove it by moving MASTER.

Everything observed before this ran on addresses from one process. Production
cannot use any of them, so the only thing that carries over is the procedure.
This is that procedure, end to end, with no address supplied from outside:

1. **Enumerate objects by self-reference.** A slot holding ``A - 0xA0`` is a
   field pointing at its own object's base. Every transport candidate that
   carried a self-pointer used exactly this offset, and the pattern does not
   depend on any value the object currently holds.
2. **Keep the ones that behave like a transport.** ``frames / rate == seconds``
   at +0x10 / +0x18. The heap-wide form of this rule has to discard a deck
   resting at position zero, because zeroed pairs satisfy it everywhere; on a
   set already narrowed by step 1 the zero case is affordable to keep, which is
   what closes the startup gap.
3. **Count referrers, then measure how they are spread.** A deck's transport
   block is referenced twice when it is not master and around twenty-three
   times when it is; the roughly twenty extra referrers are the MASTER
   pointers. The count alone does not pick it out of one observation — an
   unrelated object sat on a steady 62 referrers, and several more on 15-17 —
   but those referrers are clustered, while MASTER pointers are scattered. So
   candidates are ranked by the number of distinct 64 KiB allocation granules
   their referrers occupy. Against a known answer this put the master deck
   first of 140 (13 granules from 23 referrers) ahead of the 62-referrer object
   (8 granules from 61).

The prediction is then tested the only way that means anything: MASTER is moved
and the whole discovery is re-run from scratch. If the rule is real, the top
candidate changes to a different address and changes back. If the same address
stays on top, the rule is wrong — and that is the outcome this script is built
to be able to report.

Note that a referrer count was explicitly retracted as a *structural*
discriminator in AGENTS.md: it does not tell Deck 1 from Deck 2. MASTER is not
structure but state, which is precisely what a count can carry.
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
from observe_master_state import _beep, _prompt, _write  # noqa: E402

SELF_POINTER_DELTA = 0xA0
GRANULE_SHIFT = 16
MIN_REFERRERS = 10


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


def discover(pid: int | None, max_bytes: int, delta: int, min_referrers: int) -> dict:
    """One full pass: self-pointers -> transport rule -> referrer counts."""
    self_scan = _run_with_heartbeat(
        "自己参照走査",
        lambda: find_self_referential_slots(
            deltas=[delta], max_delta=0x2000, max_bytes=max_bytes, max_matches=8192
        ),
    )
    if pid is not None and self_scan["pid"] != pid:
        raise RuntimeError("rekordbox restarted during the discovery series")
    key = f"0x{delta:X}"
    if self_scan["results_truncated"][key]:
        raise RuntimeError("self-pointer list was truncated; raise max_matches")
    bases = sorted(
        int(address, 16) - delta for address in self_scan["matches"][key]
    )

    probe = probe_transport_candidates(bases, expected_pid=pid or self_scan["pid"])
    candidates = [int(row["base"], 16) for row in probe["candidates"]]
    if not candidates:
        return {
            "pid": self_scan["pid"],
            "self_pointer_slots": self_scan["slots_found"][key],
            "objects_enumerated": len(bases),
            "transport_candidates": 0,
            "probe": {k: probe[k] for k in ("bases_tested", "candidates_found", "candidates_at_zero")},
            "ranking": [],
        }

    counts = _run_with_heartbeat(
        "参照元計数",
        lambda: count_pointer_references(candidates, max_bytes=max_bytes),
    )
    if counts["scan"]["truncated"]:
        raise RuntimeError("referrer count scan did not complete")

    # Only a candidate with many referrers can be the master deck, so the
    # expensive address-level pass runs on that shortlist rather than all 140.
    shortlist = [
        base for base in candidates if counts["counts"][f"0x{base:X}"] >= min_referrers
    ]
    referrers: dict[str, list[str]] = {}
    for index in range(0, len(shortlist), POINTER_TARGET_MAX):
        batch = shortlist[index : index + POINTER_TARGET_MAX]
        scan = _run_with_heartbeat(
            f"参照元走査 {index // POINTER_TARGET_MAX + 1}",
            lambda batch=batch: find_pointer_references(
                batch, max_bytes=max_bytes, max_matches=128
            ),
        )
        if scan["scan"]["truncated"]:
            raise RuntimeError("referrer scan did not complete")
        referrers.update(scan["matches"])

    at_zero = {row["base"]: row["at_zero"] for row in probe["candidates"]}
    ranking = []
    for base, count in counts["counts"].items():
        external = [
            int(value, 16)
            for value in referrers.get(base, [])
            if int(value, 16) != int(base, 16) + delta
        ]
        ranking.append(
            {
                "base": base,
                "referrers": count,
                "external_referrers": len(external),
                # Addresses only: permitted observation output.  Keeping the
                # exact slots lets the 1 -> 2 -> 1 confirmation distinguish a
                # slot that re-targets with MASTER from a deck-specific slot
                # that merely happened to reference the startup master.
                "external_referrer_addresses": [
                    f"0x{address:X}" for address in sorted(external)
                ],
                "distinct_granules": len({value >> GRANULE_SHIFT for value in external}),
                "at_zero": at_zero.get(base, False),
            }
        )
    ranking.sort(key=lambda row: (-row["distinct_granules"], -row["referrers"], row["base"]))
    return {
        "pid": self_scan["pid"],
        "self_pointer_slots": self_scan["slots_found"][key],
        "objects_enumerated": len(bases),
        "transport_candidates": len(candidates),
        "probe": {k: probe[k] for k in ("bases_tested", "candidates_found", "candidates_at_zero")},
        "scan": {"self": self_scan["scan"], "counts": counts["scan"]},
        "shortlisted": len(shortlist),
        "ranking": ranking[:64],
        "predicted_master": ranking[0]["base"] if ranking else None,
        "predicted_master_granules": ranking[0]["distinct_granules"] if ranking else None,
        "predicted_master_referrers": ranking[0]["referrers"] if ranking else None,
        "runner_up_granules": ranking[1]["distinct_granules"] if len(ranking) > 1 else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    parser.add_argument("--delta", type=lambda value: int(value, 0), default=SELF_POINTER_DELTA)
    parser.add_argument("--min-referrers", type=int, default=MIN_REFERRERS)
    args = parser.parse_args()

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "discovering",
        "question": "can the MASTER deck be found at startup from rules alone",
        "rule": [
            "self-pointer at base+0xA0 enumerates objects without using any value",
            "frames/rate == seconds at +0x10/+0x18 keeps transports, zero included",
            "referrers spread over the most 64KiB granules is the MASTER deck",
        ],
        "self_pointer_delta": f"0x{args.delta:X}",
        "passes": [],
    }
    _write(args.output, report)

    pid: int | None = None
    for index, deck in enumerate((1, 2, 1)):
        _prompt(
            f"【Deck {deck} をMASTERにしてください】"
            "MASTERボタンだけ操作し、他は触らないでください。"
            f"両デッキに曲がロードされている状態にしてください ({index + 1}/3)",
            args.countdown,
        )
        print(f"パス {index + 1}: ルールのみで探索します（アドレス指定なし）", flush=True)
        result = discover(pid, args.max_bytes, args.delta, args.min_referrers)
        result["operator_says_master_is_deck"] = deck
        report["passes"].append(result)
        _write(args.output, report)
        print(
            f"  自己参照={result['self_pointer_slots']} "
            f"transport候補={result['transport_candidates']} "
            f"予測MASTER={result['predicted_master']} "
            f"散らばり={result['predicted_master_granules']} "
            f"参照元={result['predicted_master_referrers']} "
            f"(次点の散らばり {result['runner_up_granules']})",
            flush=True,
        )
        # Pin the process on the first pass; every later pass must be the same
        # one or the addresses being compared are meaningless.
        pid = result["pid"]
        report["source_pid"] = pid

    predictions = [pass_["predicted_master"] for pass_ in report["passes"]]
    decks = [pass_["operator_says_master_is_deck"] for pass_ in report["passes"]]
    # The rule is only meaningful if the prediction tracks the operator's action:
    # same deck -> same address, different deck -> different address.
    consistent = all(
        (predictions[i] == predictions[j]) == (decks[i] == decks[j])
        for i in range(len(predictions))
        for j in range(i + 1, len(predictions))
    )
    report["predictions"] = predictions
    report["operator_decks"] = decks
    report["prediction_tracks_master"] = bool(consistent and len(set(predictions)) == 2)

    # A genuine runtime MASTER slot is present in the exact-referrer set in
    # all three states while changing its target Deck 1 -> Deck 2 -> Deck 1.
    # Static references to either deck disappear from at least one set.  Report
    # chance as well as the raw count: a shared-address claim without a density
    # baseline is precisely the mistake called out in AGENTS.md.
    referrer_sets = [
        set(pass_["ranking"][0].get("external_referrer_addresses", []))
        if pass_["ranking"] else set()
        for pass_ in report["passes"]
    ]
    shared = set.intersection(*referrer_sets) if referrer_sets else set()
    universe = set.union(*referrer_sets) if referrer_sets else set()
    if universe and referrer_sets:
        expected_shared = 1.0
        for values in referrer_sets:
            expected_shared *= len(values)
        expected_shared /= len(universe) ** (len(referrer_sets) - 1)
    else:
        expected_shared = 0.0
    report["master_following_referrer_analysis"] = {
        "set_sizes": [len(values) for values in referrer_sets],
        "union_size": len(universe),
        "shared_all_three": sorted(shared),
        "shared_count": len(shared),
        "chance_model": "independent uniform membership within the observed union",
        "expected_shared_count": expected_shared,
        "enrichment_ratio": (
            len(shared) / expected_shared if expected_shared > 0.0 else None
        ),
    }
    report["status"] = (
        "complete_rule_holds" if report["prediction_tracks_master"] else "complete_rule_failed"
    )
    _write(args.output, report)

    print("", flush=True)
    for index, pass_ in enumerate(report["passes"]):
        print(
            f"パス{index + 1} Deck {pass_['operator_says_master_is_deck']} MASTER -> "
            f"{pass_['predicted_master']} (散らばり {pass_['predicted_master_granules']}, "
            f"参照元 {pass_['predicted_master_referrers']})",
            flush=True,
        )
    print(f"予測がMASTERに追従した: {report['prediction_tracks_master']}", flush=True)
    analysis = report["master_following_referrer_analysis"]
    print(
        "3状態すべてで同じ参照元アドレス: "
        f"{analysis['shared_count']}（偶然期待 {analysis['expected_shared_count']:.3f}, "
        f"濃縮比 {analysis['enrichment_ratio']}）",
        flush=True,
    )
    _beep(1300, 500)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
