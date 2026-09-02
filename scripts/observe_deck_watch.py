"""Clean-room READ ONLY behavioural watch.

Samples a bounded address window over time and reports which aligned slots move
and how -- a play position candidate only ever increases, a master flag flips
between two values. Slot values are compared in-process and never leave it, so
the report stays a behavioural description rather than a copy of the data.

Run it while performing one deck operation (stop -> PLAY -> stop, or MASTER
1 -> 2 -> 1) so the movement can be attributed to that operation.

Requires an elevated shell.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bridge.observation import WATCH_WINDOW_MAX, watch_window  # noqa: E402


def _address(value: str) -> int:
    return int(value, 16 if value.lower().startswith("0x") else 10)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=_address, required=True, help="window base address")
    parser.add_argument("--size", type=int, default=WATCH_WINDOW_MAX)
    parser.add_argument("--samples", type=int, default=16)
    parser.add_argument("--interval", type=float, default=0.5)
    parser.add_argument("--max-slots", type=int, default=256)
    parser.add_argument("--note", default="", help="what was done during the watch")
    parser.add_argument("--countdown", type=int, default=0, help="seconds to wait before sampling")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    for remaining in range(args.countdown, 0, -1):
        print(f"starting in {remaining}s ...", flush=True)
        time.sleep(1)

    duration = round(args.samples * args.interval, 2)
    print(f"sampling {args.size} bytes at 0x{args.base:X} for ~{duration}s", flush=True)
    report = watch_window(
        args.base,
        args.size,
        samples=args.samples,
        interval=args.interval,
        max_slots=args.max_slots,
    )
    report["note"] = args.note
    report["observed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"slots changed: {report['slots_changed']} "
        f"(increasing: {sum(1 for s in report['slots'] if s['strictly_increasing'])}) "
        f"-> {args.output}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
