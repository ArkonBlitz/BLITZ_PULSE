"""Measure how long a load takes to reach the History database.

The premise that History is too slow to drive video came from one observation:
a track loaded at 04:12 was still absent at 04:14. But a later load wrote a
djmdSongHistory row within seconds, so the real latency was never measured —
only bounded, once, badly.

This watches the row count at 0.5 s and prints the wall-clock moment a new row
appears, with the track it names. Say "now" when the track is loaded and the
gap to the printed time is the latency the video trigger would inherit.

No administrator rights needed.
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

from server.detection.rekordbox_history import _import_pyrekordbox  # noqa: E402

QUERY = text(
    """
    SELECT sh.ID, sh.created_at, c.Title
    FROM djmdSongHistory sh LEFT JOIN djmdContent c ON c.ID = sh.ContentID
    ORDER BY sh.created_at DESC LIMIT 1
    """
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=120.0)
    parser.add_argument("--interval", type=float, default=0.5)
    args = parser.parse_args()

    db_class, _models = _import_pyrekordbox()
    db = db_class()

    def newest():
        db.session.expire_all()  # rekordbox writes from another process
        row = db.session.execute(QUERY).fetchone()
        return (row[0], row[1], row[2]) if row else None

    baseline = newest()
    print(f"監視開始 {datetime.now():%H:%M:%S.%f}", flush=True)
    print(f"  基準: {baseline[2] if baseline else 'なし'} ({baseline[1] if baseline else '-'})", flush=True)
    print("  rekordboxで曲をロードしてください。", flush=True)

    started = time.monotonic()
    while time.monotonic() - started < args.seconds:
        time.sleep(args.interval)
        try:
            current = newest()
        except Exception as error:  # noqa: BLE001 - keep watching across transient errors
            print(f"  poll error: {type(error).__name__}", flush=True)
            db = db_class()
            continue
        if current and (baseline is None or current[0] != baseline[0]):
            print(
                f"新しい行を検出 {datetime.now():%H:%M:%S.%f}\n"
                f"  曲    : {current[2]}\n"
                f"  DB記録: {current[1]}",
                flush=True,
            )
            baseline = current
    print("監視終了", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
