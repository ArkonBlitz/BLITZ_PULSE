"""Clean-room READ ONLY observation CLI.

Wraps bridge.observation so the CLI and the Bridge endpoint always scan with
exactly the same rules. Output contains addresses and region attributes only.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bridge.observation import (  # noqa: E402
    DEFAULT_MAX_BYTES,
    REGION_FILTERS,
    find_pointer_references,
    find_text_addresses,
)


def _address(value: str) -> int:
    return int(value, 16 if value.lower().startswith("0x") else 10)


def main() -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--needle")
    group.add_argument("--needle-base64")
    group.add_argument(
        "--pointers-to",
        nargs="+",
        metavar="ADDRESS",
        help="find aligned 64-bit pointers referencing these addresses",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--max-matches", type=int, default=128)
    parser.add_argument("--start-address", type=_address, default=0)
    parser.add_argument("--max-address", type=_address, default=None)
    parser.add_argument("--region-filter", choices=REGION_FILTERS, default="private_heap")
    args = parser.parse_args()

    scan = dict(
        max_bytes=args.max_bytes,
        max_matches=args.max_matches,
        start_address=args.start_address,
        max_address=args.max_address,
        region_filter=args.region_filter,
    )
    if args.pointers_to:
        report = find_pointer_references([_address(v) for v in args.pointers_to], **scan)
    else:
        needle = args.needle
        if args.needle_base64:
            needle = base64.b64decode(args.needle_base64).decode("utf-8")
        report = find_text_addresses(needle, **scan)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
