"""Does the audio side hold the loaded file's name near the deck's transport?

Identity at *load* time is what the main workflow needs: load a track, make that
deck master, then play. History cannot serve it — a load writes nothing to the
database, measured twice, and rekordbox has no setting to change that. The six
routes closed in §4.11 do not serve it either.

But none of those six looked for a **file name**. A title and a database id are
library concepts, which is exactly why they turned out to live in the library
cache 450 MB from the decks. A file name is different: the audio engine has to
open the file to decode it, and it opens it when the track is *loaded*.

So this asks a question that has not been asked: are the loaded tracks' file
names in memory, and is any copy of one near a deck's transport block? A hit at
the same offset from both deck blocks would be identity available the instant a
track is loaded, which is the whole gap.

Unattended: administrator rights, no operator action. Load a different track on
each deck first so the two decks can be told apart.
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

from bridge.observation import find_texts  # noqa: E402
from bridge.providers.direct_memory import DirectMemoryProvider  # noqa: E402

NEEDLE_MAX = 8
NEAR_BYTES = 1 << 20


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
    parser.add_argument("--filenames", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    parser.add_argument("--near", type=lambda value: int(value, 0), default=NEAR_BYTES)
    args = parser.parse_args()

    catalogue = json.loads(args.filenames.read_text(encoding="utf-8"))
    names: list[str] = []
    labels: list[dict] = []
    for track in catalogue["tracks"]:
        name = track.get("file_name")
        if isinstance(name, str) and len(name) >= 4 and name not in names:
            names.append(name)
            labels.append(track)
        if len(names) >= NEEDLE_MAX:
            break
    if not names:
        raise RuntimeError("no usable file names in the catalogue")

    class _NullSink:
        async def observe_provider_packet(self, *a, **k): ...
        async def observe_master_position(self, *a, **k): ...
        async def observe_deck_position(self, *a, **k): ...
        async def observe_tempo_master(self, *a, **k): ...
        async def set_provider_connected(self, *a, **k): ...

    layout = json.loads(
        (_ROOT / "bridge" / "layouts" / "7.2.18.json").read_text(encoding="utf-8")
    )
    provider = DirectMemoryProvider(_NullSink(), rekordbox_version="7.2.18", root=_ROOT)
    provider._layout = layout

    report = {
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "status": "discovering",
        "question": "is the loaded file's name near the deck's transport block",
        "needles": len(names),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("デッキを特定しています（操作不要）…", flush=True)
    state = _run_with_heartbeat("探索", provider._discover)
    if state is None:
        report["status"] = "invalid_discovery_failed"
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        raise RuntimeError("discovery failed")
    deck_blocks = {index + 1: base for index, base in enumerate(state.deck_blocks)}
    report["source_pid"] = state.pid
    report["deck_blocks"] = {str(k): f"0x{v:X}" for k, v in deck_blocks.items()}
    print(f"  デッキ: {report['deck_blocks']}", flush=True)

    print(f"ファイル名を全private heapから探索しています（{len(names)} 件）…", flush=True)
    found = _run_with_heartbeat(
        "ファイル名走査", lambda: find_texts(names, max_bytes=args.max_bytes)
    )
    if found["pid"] != state.pid:
        raise RuntimeError("rekordbox restarted during the scan")

    rows = []
    for index, entry in enumerate(found["needles"]):
        addresses = sorted(
            {int(value, 16) for encoding in ("utf8", "utf16le") for value in entry["matches"][encoding]}
        )
        near = []
        for deck, base in deck_blocks.items():
            for address in addresses:
                if abs(address - base) <= args.near:
                    near.append(
                        {
                            "deck": deck,
                            "address": f"0x{address:X}",
                            "offset": ("-" if address < base else "")
                            + f"0x{abs(address - base):X}",
                        }
                    )
        rows.append(
            {
                "file_name": labels[index]["file_name"],
                "title": labels[index]["title"],
                "matches": entry["matches_found"],
                "sites": len(addresses),
                "near_a_deck": near,
                "region_spread": sorted({f"0x{a >> 22 << 22:X}" for a in addresses}),
            }
        )
    report["results"] = rows
    report["names_found_anywhere"] = sum(1 for row in rows if row["sites"])
    report["names_near_a_deck"] = sum(1 for row in rows if row["near_a_deck"])
    report["status"] = (
        "complete_filename_near_deck" if report["names_near_a_deck"] else "complete_no_filename_near_deck"
    )
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("", flush=True)
    for row in rows:
        print(
            f"  {row['sites']:4d} 箇所  近傍{len(row['near_a_deck'])}  {row['file_name']}",
            flush=True,
        )
        for hit in row["near_a_deck"][:4]:
            print(f"        deck {hit['deck']} {hit['offset']} @ {hit['address']}", flush=True)
    print(
        f"\nメモリ上に存在: {report['names_found_anywhere']}/{len(rows)}  "
        f"デッキ近傍: {report['names_near_a_deck']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
