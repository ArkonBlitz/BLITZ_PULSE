"""Look for a MASTER flag inside the object that holds each deck's title.

Two routes to zero-lag identity are now closed. The slots that switch alongside
the master transport pointer are scalars, not addresses. And on the display
side, the 22 pointers aimed into the two title objects are completely static —
none of them moved when MASTER moved, and none took a second value at all.

Static pointers with a moving state means the state is not selected by
re-pointing; it is a field. rekordbox's own UI marks the master deck, so each
deck's panel most likely carries a flag saying "I am master". If that flag sits
in the same object as the title, identity and MASTER come from one place:
enumerate the deck objects, read each one's flag, and the deck holding it names
the track — no History write to wait for.

The window is deliberately wide here. Unlike a pointer hunt, where a loose
window invents referrers, ``watch_state_signatures`` computes the chance
baseline from the partitionable slots it actually saw, so a wide window is
accounted for rather than believed. What makes a find structural is the same
offset appearing relative to *both* titles.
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

from bridge.observation import watch_state_signatures  # noqa: E402
from observe_master_state import CONFIRMATION_PHASES, _beep, _prompt, _write  # noqa: E402


def _address(text: str) -> int:
    return int(text, 16)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--identity-report", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--countdown", type=int, default=3)
    parser.add_argument("--before", type=lambda value: int(value, 0), default=0x2000)
    parser.add_argument("--after", type=lambda value: int(value, 0), default=0x800)
    args = parser.parse_args()

    identity = json.loads(args.identity_report.read_text(encoding="utf-8"))
    pid = int(identity["source_pid"])

    titles: dict[str, int] = {}
    for site in identity["title_records"]["sites"]:
        for order, address in enumerate(site["signature_sites"]):
            titles[f"title{site['index']}_record_{order:02d}"] = _address(address)
    if len(titles) < 2:
        raise RuntimeError("two distinct title records are required to compare offsets")

    # The two titles sit 0x18F0 apart, so per-title windows overlap. Merge them
    # and take each match's offset relative to every title instead; a match is
    # attributed by distance, not by which window it landed in.
    spans = sorted(
        ((address - args.before) & ~0x7, address + args.after) for address in titles.values()
    )
    merged: list[list[int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    windows = [(start, end - start) for start, end in merged]

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "observing",
        "source_pid": pid,
        "question": "is MASTER a flag inside the object that holds the deck's title",
        "title_records": {label: f"0x{value:X}" for label, value in titles.items()},
        "windows": [{"base": f"0x{base:X}", "size": size} for base, size in windows],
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

    comparison = watch_state_signatures(
        windows,
        CONFIRMATION_PHASES,
        prepare_phase,
        samples_per_phase=3,
        interval=0.1,
        max_results=8192,
        expected_pid=pid,
    )
    report["state_comparison"] = comparison

    # A match is only structural if the same distance from the title string
    # appears for both decks. One deck alone is a coincidence with a name.
    by_title: dict[str, dict[int, list[dict]]] = {label: {} for label in titles}
    for match in comparison["matches"]:
        address = _address(match["address"])
        for label, title_address in titles.items():
            offset = title_address - address
            if -args.after <= offset <= args.before:
                by_title[label].setdefault(offset, []).append(match)

    offsets_per_title = {label: set(rows) for label, rows in by_title.items()}
    shared = set.intersection(*offsets_per_title.values()) if offsets_per_title else set()
    report["matches_per_title"] = {
        label: len(rows) for label, rows in offsets_per_title.items()
    }
    report["shared_offsets"] = [
        {
            "offset_before_title": ("-" if offset < 0 else "") + f"0x{abs(offset):X}",
            "widths": sorted(
                {match["width"] for label in by_title for match in by_title[label].get(offset, [])}
            ),
            "slots": {
                label: [match["address"] for match in by_title[label][offset]]
                for label in by_title
                if offset in by_title[label]
            },
        }
        for offset in sorted(shared)
    ]
    report["status"] = (
        "complete_shared_flag_offset" if shared else "complete_no_shared_offset"
    )
    _write(args.output, report)

    print("", flush=True)
    print(
        f"候補={comparison['signature_matches_found']} "
        f"期待={round(comparison['expected_signature_matches'], 2)} "
        f"濃縮={comparison['enrichment_ratio']} "
        f"打切り={comparison['results_truncated']}",
        flush=True,
    )
    print(f"タイトル別マッチ距離数: {report['matches_per_title']}", flush=True)
    print(f"両デッキ共通の距離: {len(report['shared_offsets'])} 件", flush=True)
    for row in report["shared_offsets"][:20]:
        print(f"  -{row['offset_before_title']} widths={row['widths']} {row['slots']}", flush=True)
    _beep(1300, 500)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
