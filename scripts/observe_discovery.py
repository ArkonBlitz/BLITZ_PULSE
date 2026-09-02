"""Clean-room READ ONLY end-to-end deck discovery.

Runs the established clean-room rule chain with no hardcoded addresses:

  1. title records   -- UTF-8 + NUL + pad4 + UTF-16LE adjacency signature
  2. identity slots  -- signature sites ranked by aligned-pointer referrer count
  3. transport blocks-- frames / sample_rate == seconds, isolated in their region

The former engine-array stages were removed after their structural claim was
retracted. Static transport topology is observed separately without a fixed
stride or owner offset.

Every step reports addresses and counts only; no memory content is returned.

Titles are passed base64-encoded so the console code page cannot corrupt them.
Requires an elevated shell.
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
    POINTER_TARGET_MAX,
    find_pointer_references,
    find_title_records,
    find_transport_blocks,
    survey_regions,
)

def _address(value: str) -> int:
    return int(value, 16 if value.lower().startswith("0x") else 10)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--title-base64", action="append", default=[], metavar="B64")
    parser.add_argument(
        "--titles-file",
        type=Path,
        help="UTF-8 text file, one title per line (blank lines and # comments ignored)",
    )
    parser.add_argument("--label", action="append", default=[])
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    parser.add_argument("--max-matches", type=int, default=512)
    parser.add_argument("--min-neighbour-distance", type=lambda v: int(v, 0), default=0x1000)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    titles = [base64.b64decode(v).decode("utf-8") for v in args.title_base64]
    if args.titles_file:
        for line in args.titles_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                titles.append(line)
    if not titles:
        parser.error("give at least one --title-base64 or a --titles-file")
    if len(titles) > 8:
        parser.error("at most 8 titles per run")
    labels = [
        args.label[i] if i < len(args.label) else f"title_{i + 1}" for i in range(len(titles))
    ]
    scan = dict(max_bytes=args.max_bytes, max_matches=args.max_matches)
    started = time.monotonic()
    report: dict = {
        "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": "READ_ONLY_CLEAN_ROOM_OBSERVATION",
        "survey": survey_regions(),
    }

    # --- 1) title records -------------------------------------------------
    print("[1/3] title records ...", flush=True)
    records = find_title_records(titles, **scan)
    for index, entry in enumerate(records["needles"]):
        entry["label"] = labels[index]
        print(
            f"      {labels[index]}: utf8={len(entry['matches']['utf8'])} "
            f"signature_sites={entry['signature_site_count']}",
            flush=True,
        )
    report["title_records"] = records

    # --- 2) identity slots ------------------------------------------------
    print("[2/3] identity slots ...", flush=True)
    sites = [
        _address(site) for entry in records["needles"] for site in entry["signature_sites"]
    ]
    if len(sites) > POINTER_TARGET_MAX:
        raise RuntimeError(
            f"{len(sites)} identity targets exceed the complete-scan limit "
            f"of {POINTER_TARGET_MAX}; refusing a partial result"
        )
    identity = find_pointer_references(sites, **scan) if sites else None
    identity_slots: dict[str, list[str]] = {}
    if identity:
        for target, referrers in identity["matches"].items():
            identity_slots[target] = referrers
            print(f"      {target}: {len(referrers)} referrer(s)", flush=True)
    report["identity"] = identity
    # "exactly one referrer" held for the first two decks observed but not for a
    # later one, so the count is reported and ranked rather than used as a filter.
    report["identity_by_referrer_count"] = sorted(
        (
            {
                "site": target,
                "referrers": referrers,
                "count": identity["referrers_found"][target],
                "results_truncated": identity["results_truncated"][target],
            }
            for target, referrers in identity_slots.items()
        ),
        key=lambda e: e["count"],
    )

    # --- 3) transport blocks ----------------------------------------------
    print("[3/3] transport blocks ...", flush=True)
    transport = find_transport_blocks(
        min_neighbour_distance=args.min_neighbour_distance, **scan
    )
    print(
        f"      {len(transport['matches'])} isolated "
        f"(of {transport['matches_before_isolation']} raw)",
        flush=True,
    )
    report["transport"] = transport

    report["total_seconds"] = round(time.monotonic() - started, 3)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nwritten: {args.output}  ({report['total_seconds']}s)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
