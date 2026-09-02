"""Clean-room READ ONLY transport block discovery.

Finds deck transport blocks by the self-consistency of their own fields
(``frames / sample_rate == seconds`` in adjacent 8-byte slots) rather than by
watching them move. Works with every deck stopped and needs a single pass.

Reports addresses and the matched sample rate only.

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

from bridge.observation import REGION_FILTERS, find_transport_blocks  # noqa: E402


def _address(value: str) -> int:
    return int(value, 16 if value.lower().startswith("0x") else 10)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample-rate", type=float, action="append", default=[])
    parser.add_argument("--relative-tolerance", type=float, default=1e-3)
    parser.add_argument("--min-seconds", type=float, default=0.05)
    parser.add_argument("--max-seconds", type=float, default=86400.0)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024**3)
    parser.add_argument("--max-matches", type=int, default=512)
    parser.add_argument(
        "--min-neighbour-distance",
        type=lambda v: int(v, 0),
        default=0,
        help="drop matches packed close together in one region "
        "(cue points and beat grids); try 0x1000",
    )
    parser.add_argument("--start-address", type=_address, default=0)
    parser.add_argument("--max-address", type=_address, default=None)
    parser.add_argument("--region-filter", choices=REGION_FILTERS, default="private_heap")
    parser.add_argument("--note", default="")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    rates = tuple(args.sample_rate) if args.sample_rate else (44100.0, 48000.0)
    print(f"searching for transport blocks at {rates} ...", flush=True)
    report = find_transport_blocks(
        sample_rates=rates,
        relative_tolerance=args.relative_tolerance,
        min_seconds=args.min_seconds,
        max_seconds=args.max_seconds,
        max_bytes=args.max_bytes,
        max_matches=args.max_matches,
        min_neighbour_distance=args.min_neighbour_distance,
        start_address=args.start_address,
        max_address=args.max_address,
        region_filter=args.region_filter,
    )
    report["note"] = args.note
    report["observed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"transport blocks: {len(report['matches'])} "
        f"(of {report['matches_before_isolation']} before isolation) in "
        f"{len(report['match_regions'])} region(s) over "
        f"{report['scan']['bytes_scanned'] / 1024**3:.2f} GiB "
        f"(truncated={report['scan']['truncated']}) -> {args.output}",
        flush=True,
    )
    for m in report["matches"][:20]:
        print(f"   {m['frames_address']} / {m['seconds_address']}  @{m['sample_rate']:.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
