"""Clean-room READ ONLY search for pointers into an address range.

Locates whatever holds a pointer into an object whose base is unknown -- used to
link a deck's identity record to its transport block. Reports referencing
addresses and region attributes only.

Requires an elevated shell.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bridge.observation import REGION_FILTERS, find_pointers_into_range  # noqa: E402


def _address(value: str) -> int:
    return int(value, 16 if value.lower().startswith("0x") else 10)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--low", type=_address, required=True)
    parser.add_argument("--high", type=_address, required=True)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    parser.add_argument("--max-matches", type=int, default=512)
    parser.add_argument("--region-filter", choices=REGION_FILTERS, default="private_heap")
    parser.add_argument("--note", default="")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    print(f"searching for pointers into 0x{args.low:X}..0x{args.high:X}", flush=True)
    report = find_pointers_into_range(
        args.low,
        args.high,
        max_bytes=args.max_bytes,
        max_matches=args.max_matches,
        region_filter=args.region_filter,
    )
    report["note"] = args.note
    report["observed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"referrers: {report['referrers_found']} "
        f"(reported {report['referrers_reported']}) in "
        f"{len(report['match_regions'])} region(s) over "
        f"{report['scan']['bytes_scanned'] / 1024**3:.2f} GiB "
        f"(scan truncated={report['scan']['truncated']}, "
        f"results truncated={report['results_truncated']}) -> {args.output}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
