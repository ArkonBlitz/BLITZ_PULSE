"""Clean-room READ ONLY deck observation driver.

One pass locates every needle in the rekordbox process, then a second pass
locates the aligned 64-bit pointers that reference the addresses found. The
combined report holds addresses, region attributes and counters only -- never
memory content.

Needles are passed base64-encoded so the console code page can never corrupt a
non-ASCII title.

Requires an elevated shell; rekordbox refuses READ ONLY OpenProcess otherwise.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bridge.observation import (  # noqa: E402
    REGION_FILTERS,
    find_pointer_references,
    find_texts,
    survey_regions,
)

MAX_POINTER_TARGETS = 16


def _address(value: str) -> int:
    return int(value, 16 if value.lower().startswith("0x") else 10)


def _region_spans(entry: dict) -> list[tuple[int, int]]:
    return [(_address(r["base"]), _address(r["base"]) + r["size"]) for r in entry["match_regions"]]


def _addresses(entry: dict) -> list[int]:
    return sorted(_address(v) for values in entry["matches"].values() for v in values)


def _rank_targets(entries: list[dict]) -> tuple[list[int], list[str]]:
    """Prefer addresses in regions that more than one needle hit.

    A region holding every deck's title is where per-deck state most plausibly
    lives; a region holding only one is more likely library or history text.
    """
    per_needle_regions = [set(_region_spans(entry)) for entry in entries]
    shared = {span for span in set().union(*per_needle_regions)
              if sum(span in regions for regions in per_needle_regions) > 1}

    preferred: list[int] = []
    remainder: list[int] = []
    for entry in entries:
        for address in _addresses(entry):
            bucket = preferred if any(lo <= address < hi for lo, hi in shared) else remainder
            bucket.append(address)
    ordered = sorted(dict.fromkeys(preferred)) + sorted(dict.fromkeys(remainder))
    notes = [f"0x{lo:X}" for lo, _ in sorted(shared)]
    return ordered, notes


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--needle-base64",
        action="append",
        default=[],
        metavar="B64",
        help="base64 of a UTF-8 needle; repeat once per deck title",
    )
    parser.add_argument("--label", action="append", default=[], help="label per needle, in order")
    parser.add_argument(
        "--pointer-target",
        action="append",
        default=[],
        metavar="ADDRESS",
        help="explicit pointer target; overrides automatic target selection",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-bytes", type=int, default=4 * 1024**3)
    parser.add_argument("--max-matches", type=int, default=128)
    parser.add_argument("--start-address", type=_address, default=0)
    parser.add_argument("--max-address", type=_address, default=None)
    parser.add_argument("--region-filter", choices=REGION_FILTERS, default="private_heap")
    parser.add_argument("--no-pointers", action="store_true", help="skip the pointer pass")
    parser.add_argument(
        "--survey-only",
        action="store_true",
        help="only size the address space (VirtualQueryEx, no reads)",
    )
    args = parser.parse_args()

    window = dict(
        start_address=args.start_address,
        max_address=args.max_address,
        region_filter=args.region_filter,
    )
    scan = dict(max_bytes=args.max_bytes, max_matches=args.max_matches, **window)
    started = time.monotonic()

    report: dict = {
        "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "scan_request": scan,
        "survey": survey_regions(**window),
    }

    if not args.survey_only:
        if not args.needle_base64:
            parser.error("--needle-base64 is required unless --survey-only is given")
        needles = [base64.b64decode(value).decode("utf-8") for value in args.needle_base64]
        text = find_texts(needles, **scan)
        for index, entry in enumerate(text["needles"]):
            entry["label"] = args.label[index] if index < len(args.label) else f"needle_{index + 1}"
        report["text"] = text

        if args.pointer_target:
            targets = [_address(value) for value in args.pointer_target]
            shared_regions = ["explicit"]
        else:
            targets, shared_regions = _rank_targets(text["needles"])
        report["shared_match_regions"] = shared_regions
        report["pointer_targets"] = [f"0x{value:X}" for value in targets]
        report["pointer_targets_truncated"] = len(targets) > MAX_POINTER_TARGETS
        report["pointers"] = (
            None
            if args.no_pointers or not targets
            else find_pointer_references(targets[:MAX_POINTER_TARGETS], **scan)
        )

    report["total_seconds"] = round(time.monotonic() - started, 3)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
