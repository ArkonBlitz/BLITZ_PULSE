"""Clean-room READ ONLY heap-wide monotonic slot scan.

Finds every aligned slot in the rekordbox heap that only ever rises across a
short burst of samples -- the shape a play position has. Regions are processed
in batches and discarded, so peak memory stays bounded and no snapshot of the
process is ever written to disk.

Run it WHILE a deck is playing. Values are compared in-process and never
appear in the report.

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

from bridge.observation import REGION_FILTERS, find_monotonic_slots  # noqa: E402


def _address(value: str) -> int:
    return int(value, 16 if value.lower().startswith("0x") else 10)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=int, default=6)
    parser.add_argument("--interval", type=float, default=0.12)
    parser.add_argument("--batch-mb", type=int, default=192)
    parser.add_argument("--max-results", type=int, default=200000)
    parser.add_argument("--steady-tolerance", type=float, default=1.5)
    parser.add_argument(
        "--allow-uneven-rate",
        action="store_true",
        help="keep rising slots whose step sizes are inconsistent",
    )
    parser.add_argument(
        "--require-position-rate",
        action="store_true",
        help="keep only slots advancing at a plausible transport clock "
        "(seconds / ms / us / 44100 / 48000 per second)",
    )
    parser.add_argument("--start-address", type=_address, default=0)
    parser.add_argument("--max-address", type=_address, default=None)
    parser.add_argument("--region-filter", choices=REGION_FILTERS, default="private_heap")
    parser.add_argument("--note", default="")
    parser.add_argument("--countdown", type=int, default=0)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    for remaining in range(args.countdown, 0, -1):
        print(f"starting in {remaining}s ...", flush=True)
        time.sleep(1)

    print("scanning the heap; keep the deck playing until this finishes", flush=True)
    report = find_monotonic_slots(
        samples=args.samples,
        interval=args.interval,
        batch_bytes=args.batch_mb * 1024**2,
        max_results=args.max_results,
        steady_tolerance=args.steady_tolerance,
        require_steady_rate=not args.allow_uneven_rate,
        require_position_rate=args.require_position_rate,
        start_address=args.start_address,
        max_address=args.max_address,
        region_filter=args.region_filter,
    )
    report["note"] = args.note
    report["observed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"candidates: {report['candidates_found']} "
        f"(reported {report['candidates_reported']}) over "
        f"{report['scan']['bytes_examined'] / 1024**3:.2f} GiB / "
        f"{report['scan']['regions_examined']} regions "
        f"in {report['scan']['batches']} batches -> {args.output}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
