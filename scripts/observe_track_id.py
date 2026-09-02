"""Find the deck's track identity by its database fingerprint, not its title.

Three routes to zero-lag identity are closed. The scalars that switch beside the
master transport pointer are not addresses. The 22 pointers into the title
objects never moved with MASTER. And the whole 16 KiB around both title records
was frozen across eight phases — 31,170 slots, not one of them took a second
value — so those records live in a static library structure, not in a deck.

A title string is therefore the wrong handle. A database id is the kind of field
a live deck object does keep, and it is also the ideal answer: an id resolves
against the local database instantly, with none of History's write lag.

Two questions, one elevation:

1. Where in memory do the two loaded tracks' ids and file sizes appear? Hits
   locate the live deck objects that the title route could not reach.
2. Does any of those slots hold the *master* deck's id — track A's id under
   MASTER 1 and track B's under MASTER 2? That is identity that follows MASTER,
   which is exactly what the video trigger needs.

Fingerprints come from the operator's own rekordbox database, so a hit is a
label ("this slot holds the id of the track you named"), never disclosed memory.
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
    classify_scalar_state_targets,
    find_integer_values,
)
from observe_master_state import CONFIRMATION_PHASES, _beep, _prompt, _write  # noqa: E402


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
    parser.add_argument("--fingerprints", type=Path, required=True)
    parser.add_argument("--identity-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    args = parser.parse_args()

    fingerprints = json.loads(args.fingerprints.read_text(encoding="utf-8"))
    identity = json.loads(args.identity_report.read_text(encoding="utf-8"))
    pid = int(identity["source_pid"])

    targets: dict[str, int] = {}
    for track in fingerprints["tracks"]:
        for field in fingerprints["scan_targets"]:
            value = track.get(field)
            if isinstance(value, int) and value > 0:
                targets[f"{track['label']}_{field}"] = value
    if len(targets) < 2:
        raise RuntimeError("at least two distinct fingerprints are required")
    if len(set(targets.values())) != len(targets):
        raise RuntimeError("fingerprints collide; the two tracks cannot be told apart")

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "scanning",
        "source_pid": pid,
        "question": "does a slot hold the MASTER deck's database track id",
        "fingerprint_source": fingerprints["source"],
        "targets": list(targets),
        "phase_states": CONFIRMATION_PHASES,
    }
    _write(args.output, report)

    print("DB指紋（track_id / file_size）を全private heapから探索しています…", flush=True)
    scan = _run_with_heartbeat(
        "指紋走査",
        lambda: find_integer_values(
            targets, widths=("u32", "u64"), max_bytes=args.max_bytes,
            max_matches=CLASSIFY_SLOT_MAX,
        ),
    )
    if scan["pid"] != pid:
        raise RuntimeError("rekordbox restarted after the source observations")
    report["scan_report"] = scan
    if scan["scan"]["truncated"]:
        report["status"] = "invalid_incomplete_scan"
        _write(args.output, report)
        raise RuntimeError("fingerprint scan did not complete")

    slots: list[dict] = []
    seen: set[tuple[int, str]] = set()
    for name, by_width in scan["matches"].items():
        for width, addresses in by_width.items():
            for address in addresses:
                key = (int(address, 16), width)
                if key in seen:
                    continue
                seen.add(key)
                slots.append({"address": address, "width": width})
    report["slots_tested"] = len(slots)
    _write(args.output, report)

    for name, by_width in scan["values_found"].items():
        print(f"  {name}: {by_width}", flush=True)
    if not slots:
        report["status"] = "complete_no_fingerprint_in_memory"
        _write(args.output, report)
        print(
            "指紋がメモリ上に1件も見つかりませんでした。"
            "rekordboxはこれらの値をこの形では保持していません。",
            flush=True,
        )
        return 0
    if len(slots) > CLASSIFY_SLOT_MAX:
        slots = slots[:CLASSIFY_SLOT_MAX]
        report["slots_truncated"] = True
        print(f"警告: スロットを {CLASSIFY_SLOT_MAX} 件に制限しました。", flush=True)

    report["status"] = "observing"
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

    classification = classify_scalar_state_targets(
        slots,
        targets,
        CONFIRMATION_PHASES,
        prepare_phase,
        samples_per_phase=3,
        interval=0.1,
        expected_pid=pid,
    )
    report["classification"] = classification

    def track_of(label: str | None) -> str | None:
        return label.split("_", 1)[0] if label and label.startswith("title") else None

    following = []
    for row in classification["results"]:
        if not row["selects_known_values_per_state"]:
            continue
        tracks = [track_of(label) for label in row["state_labels"].values()]
        if all(tracks) and len(set(tracks)) == len(tracks):
            following.append(row)
    report["slots_following_the_master_track"] = following
    report["slots_holding_a_fixed_track"] = [
        row for row in classification["results"] if row["constant"]
    ]
    report["status"] = (
        "complete_master_track_id_found" if following else "complete_no_master_track_id"
    )
    _write(args.output, report)

    print("", flush=True)
    print(f"検査したスロット: {len(slots)}", flush=True)
    print(f"MASTERデッキの曲を指すスロット: {len(following)}", flush=True)
    for row in following:
        print(f"  {row['slot_address']} ({row['width']}): {row['state_labels']}", flush=True)
    print(
        f"常に同じ曲を保持していたスロット: {len(report['slots_holding_a_fixed_track'])}"
        "（デッキ固有のフィールドはこちらに出ます）",
        flush=True,
    )
    _beep(1300, 500)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
