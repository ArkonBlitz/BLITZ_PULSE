"""Find the field holding the track a deck currently has loaded.

The previous run tested 82 slots that hold one of the two loaded tracks' ids and
found all 82 constant. That was the wrong conclusion to draw a negative from:
the only thing varied was MASTER, and a field meaning "the track Deck 1 has
loaded" does not move when MASTER moves. Being far from the transport block
does not rule it out either — the id would live on the display side, which is
where every track-naming structure has turned out to be.

So vary the load instead. Loading a different track separates the two things
that look alike at one instant:

* a **database row cache** entry for track A keeps holding A's id forever; the
  newly loaded track gets a *different* address.
* a **deck field** keeps its address and starts holding the new track's id.

"Same address, value changed from one known track to another" is therefore the
signature of the field this project actually needs. Once it is found, choosing a
video needs no MASTER pointer and no title string: read the id, look it up in
the local database, done — with none of History's write lag.

Every recently used track's id is supplied as a known value, so the operator can
load whichever track is convenient and the report still names it.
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
    CLASSIFY_SLOT_MAX,
    classify_scalar_state_targets,
    find_integer_values,
)
from observe_master_state import _beep, _prompt, _write  # noqa: E402

# One load, with a repeat either side so a slot that merely drifts during the
# operation cannot pass as a selection.
LOAD_PHASES = ["before", "before", "after", "after"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fingerprints", type=Path, required=True)
    parser.add_argument("--track-id-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--deck", type=int, default=1)
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    args = parser.parse_args()

    fingerprints = json.loads(args.fingerprints.read_text(encoding="utf-8"))
    previous = json.loads(args.track_id_report.read_text(encoding="utf-8"))
    pid = int(previous["source_pid"])

    known_values: dict[str, int] = {}
    titles: dict[str, str] = {}
    for track in fingerprints["tracks"]:
        value = track.get("track_id")
        if isinstance(value, int) and value > 0 and value not in known_values.values():
            known_values[f"{track['label']}_track_id"] = value
            titles[f"{track['label']}_track_id"] = track["title"]
    if len(known_values) < 2:
        raise RuntimeError("at least two distinct track ids are required")

    slots: list[dict] = []
    seen: set[tuple[int, str]] = set()
    for name, by_width in previous["scan_report"]["matches"].items():
        if not name.endswith("_track_id"):
            continue
        for width, addresses in by_width.items():
            for address in addresses:
                key = (int(address, 16), width)
                if key in seen:
                    continue
                seen.add(key)
                slots.append({"address": address, "width": width})
    if not slots:
        raise RuntimeError("the source report contains no track-id slots")
    if len(slots) > CLASSIFY_SLOT_MAX:
        slots = slots[:CLASSIFY_SLOT_MAX]

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "observing",
        "source_pid": pid,
        "question": "which slot holds the track a deck currently has loaded",
        "deck": args.deck,
        "known_tracks": {label: titles[label] for label in known_values},
        "slots_tested": len(slots),
        "phase_states": LOAD_PHASES,
    }
    _write(args.output, report)

    def prepare_phase(index: int, state: str) -> None:
        if index == 0:
            text = (
                "【何も操作しない】現在のまま、Enterだけ押してください。"
                "これが基準の読み取りです"
            )
        elif state == "before":
            text = "【何も操作しない】まだ曲を差し替えないでください。Enterだけ押してください"
        elif LOAD_PHASES[index - 1] == "before":
            text = (
                f"【Deck {args.deck} に別の曲をロード】直近で使った曲のどれかを "
                f"Deck {args.deck} にロードしてください。"
                "再生はしなくて構いません。ロードし終えたらEnterを押してください"
            )
        else:
            text = "【何も操作しない】ロードした状態のまま、Enterだけ押してください"
        _prompt(f"{text} ({index + 1}/{len(LOAD_PHASES)})", args.countdown)

    classification = classify_scalar_state_targets(
        slots,
        known_values,
        LOAD_PHASES,
        prepare_phase,
        samples_per_phase=3,
        interval=0.1,
        expected_pid=pid,
    )
    report["classification"] = classification

    changed = [
        row
        for row in classification["results"]
        if row["selects_known_values_per_state"]
    ]
    report["slots_following_the_loaded_track"] = [
        {
            **row,
            "titles": {
                state: titles.get(label) for state, label in row["state_labels"].items()
            },
        }
        for row in changed
    ]
    report["slots_that_moved_at_all"] = [
        row for row in classification["results"] if row["distinct_values"] > 1
    ]
    _write(args.output, report)

    # Where did the newly loaded track's id appear? If no existing slot switched,
    # this says whether the id reached memory at all and how many fresh sites it
    # took, which decides whether to widen the slot set or change approach.
    print("", flush=True)
    print("ロード後の指紋分布を確認しています…", flush=True)
    scan = find_integer_values(
        known_values, widths=("u32", "u64"), max_bytes=args.max_bytes, max_matches=512
    )
    if scan["pid"] == pid:
        report["post_load_scan"] = {
            key: scan[key] for key in ("scan", "values_found", "results_truncated")
        }
        before = {
            name: sum(previous["scan_report"]["values_found"].get(name, {}).values())
            for name in known_values
        }
        report["site_count_change"] = {
            name: {
                "before": before.get(name),
                "after": sum(scan["values_found"][name].values()),
            }
            for name in known_values
        }
    report["status"] = (
        "complete_loaded_track_field_found" if changed else "complete_no_field_switched"
    )
    _write(args.output, report)

    print("", flush=True)
    print(f"検査したスロット: {len(slots)}", flush=True)
    print(f"ロードに追従したスロット: {len(changed)}", flush=True)
    for row in report["slots_following_the_loaded_track"]:
        print(f"  {row['slot_address']} ({row['width']}): {row['state_labels']}", flush=True)
        print(f"      {row['titles']}", flush=True)
    print(f"何らかの変化があったスロット: {len(report['slots_that_moved_at_all'])}", flush=True)
    for row in report["slots_that_moved_at_all"][:12]:
        print(f"  {row['slot_address']} ({row['width']}): {row['phase_labels']}", flush=True)
    if "site_count_change" in report:
        print("指紋の出現数 before → after:", flush=True)
        for name, counts in report["site_count_change"].items():
            if counts["before"] != counts["after"]:
                print(f"  {name}: {counts['before']} → {counts['after']}", flush=True)
    _beep(1300, 500)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
