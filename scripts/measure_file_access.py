"""Measure how fast a load shows up as a file access time.

Seven routes to load-time identity are closed, and they failed for one reason:
what names a track lives in the library cache, while what knows the decks lives
in the audio engine, and nothing joins them. This route sidesteps that entirely.

rekordbox must open the audio file to decode it, and it opens it when the track
is *loaded* — not when it is played, which is what the History database waits
for. NTFS records that open as the file's last access time. Last access updates
are enabled on this machine ("System Managed"), and the times already line up
with tonight's session.

So the file system answers the question the process would not. It needs no
process rights at all — not the PROCESS_DUP_HANDLE that handle enumeration would
have required, and not the memory reads the clean-room rules constrain — and it
cannot be broken by a rekordbox update.

What is unknown is the delay: NTFS may defer the on-disk write. This polls the
known track files and prints the moment one moves.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--filenames", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=180.0)
    parser.add_argument("--interval", type=float, default=0.25)
    args = parser.parse_args()

    catalogue = json.loads(args.filenames.read_text(encoding="utf-8"))
    tracks = {}
    for track in catalogue["tracks"]:
        path = track.get("folder_path")
        if path and os.path.exists(path):
            tracks[path] = track

    if not tracks:
        raise RuntimeError("none of the catalogued files exist on disk")

    baseline = {path: os.path.getatime(path) for path in tracks}
    print(f"監視開始 {datetime.now():%H:%M:%S.%f}  対象 {len(tracks)} ファイル", flush=True)
    print("  rekordboxで曲をロードしてください（再生は不要）。", flush=True)

    started = time.monotonic()
    while time.monotonic() - started < args.seconds:
        time.sleep(args.interval)
        for path, track in tracks.items():
            try:
                current = os.path.getatime(path)
            except OSError:
                continue
            if current > baseline[path] + 0.5:
                baseline[path] = current
                print(
                    f"アクセス検出 {datetime.now():%H:%M:%S.%f}\n"
                    f"  曲    : {track['title']}\n"
                    f"  ファイル: {track['file_name']}\n"
                    f"  atime : {datetime.fromtimestamp(current):%H:%M:%S.%f}",
                    flush=True,
                )
    print("監視終了", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
