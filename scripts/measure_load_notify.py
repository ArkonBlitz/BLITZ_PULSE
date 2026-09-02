"""Prove the load is detectable in real time, and time it.

The access-time scan already showed a load stamps the file within seconds. What
it could not show is whether the change arrives as a *push*: scanning 8,656
files on a timer is not something the bridge can do at the rate a VJ needs.

This runs whichever load watcher the platform has and prints the moment
rekordbox touches a file, resolved against the database so it names the track.
Say "now" when the track is loaded; the gap to the printed line is the latency
the video trigger would inherit.

On Windows the kernel pushes the open through the directory notifier. On macOS
there is no access notification at all, so rekordbox's open-file table is polled
instead — which is why running this on a Mac is worth doing before trusting the
feature there: it shows directly whether rekordbox keeps the audio file open
when a deck loads it.

No administrator rights and no process memory access on either platform.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from sqlalchemy import text  # noqa: E402

from bridge.load_watch import create_load_watchers, needs_roots, platform_supported  # noqa: E402
from bridge.providers.file_access import (  # noqa: E402
    AUDIO_SUFFIXES,
    ROOT_DEPTH,
    ROOT_MIN_TRACKS,
    path_key,
)
from server.detection.rekordbox_history import _import_pyrekordbox  # noqa: E402


def _derive_roots(by_path: dict[str, str]) -> list[Path]:
    from collections import Counter

    separator = "\\" if sys.platform == "win32" else "/"
    depth = ROOT_DEPTH if sys.platform == "win32" else ROOT_DEPTH + 1
    counter: Counter[str] = Counter()
    for key in by_path:
        parts = key.split(separator)
        if len(parts) > depth:
            counter[separator.join(parts[:depth])] += 1
    return [
        Path(root)
        for root, count in counter.most_common()
        if count >= ROOT_MIN_TRACKS and Path(root).is_dir()
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    # Derived from the library by default: a hard-coded path is wrong on every
    # machine but the one it was written on.
    parser.add_argument("--root", default=None)
    parser.add_argument("--seconds", type=float, default=180.0)
    args = parser.parse_args()

    if not platform_supported():
        print(f"{sys.platform} 用のロード検知は実装されていません。", flush=True)
        return 1

    db_class, _models = _import_pyrekordbox()
    db = db_class()
    by_path: dict[str, str] = {}
    for path, title in db.session.execute(
        text("SELECT FolderPath, Title FROM djmdContent WHERE FolderPath IS NOT NULL")
    ).fetchall():
        by_path[path_key(path)] = title
    print(f"ライブラリ {len(by_path)} 曲を索引しました", flush=True)

    seen: dict[str, float] = {}

    def on_access(path: Path) -> None:
        if path.suffix.lower() not in AUDIO_SUFFIXES:
            return
        key = path_key(path)
        now = time.monotonic()
        # The watcher can report the same file several times for one open.
        if now - seen.get(key, 0.0) < 2.0:
            return
        seen[key] = now
        title = by_path.get(key)
        print(
            f"アクセス検出 {datetime.now():%H:%M:%S.%f}\n"
            f"  曲    : {title or '(DBに該当なし)'}\n"
            f"  ファイル: {path.name}",
            flush=True,
        )

    roots = [Path(args.root)] if args.root else _derive_roots(by_path)
    if needs_roots() and not roots:
        raise RuntimeError("could not work out where the library lives")

    watchers = create_load_watchers(roots, on_access)
    started = []
    for watcher in watchers:
        watcher.start()
        started.append(watcher)
        print(f"監視開始 {datetime.now():%H:%M:%S.%f}  {watcher.description}", flush=True)
    if not started:
        raise RuntimeError("no load watcher could be started")
    print("  rekordboxで曲をロードしてください（再生は不要）。", flush=True)
    try:
        time.sleep(args.seconds)
    finally:
        for watcher in started:
            watcher.stop()
    print("監視終了", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
