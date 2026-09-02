"""Passive probe for a Pro DJ Link broadcast on this machine.

Listens on the DJ Link UDP ports and reports what arrives: per-port packet
counts, distinct payload sizes, source addresses, and a short hex prefix so the
protocol can be identified. Nothing is sent, and no process memory is touched --
this needs no elevation at all.

Run it with rekordbox open. If nothing arrives, PRO DJ LINK is not broadcasting
in this configuration and the memory route stays the only option.
"""

from __future__ import annotations

import argparse
import json
import socket
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

# Discovery/announcement, beat, and player status.
DJLINK_PORTS = (50000, 50001, 50002)


def probe(ports: tuple[int, ...], seconds: float, bind_address: str = "") -> dict:
    """Listen on the given ports.

    rekordbox holds these ports itself when PRO DJ LINK is on, so binding
    0.0.0.0 fails with WSAEACCES on the same machine. Binding the subnet
    broadcast address instead can still pick up the broadcast datagrams.
    """
    sockets = {}
    for port in ports:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((bind_address, port))
        except OSError as exc:
            sockets[port] = exc
            continue
        sock.setblocking(False)
        sockets[port] = sock

    stats: dict[int, dict] = {
        port: {"packets": 0, "sizes": defaultdict(int), "sources": defaultdict(int),
               "prefixes": {}, "error": None}
        for port in ports
    }
    for port, sock in sockets.items():
        if isinstance(sock, OSError):
            stats[port]["error"] = f"bind failed: {sock}"

    live = {p: s for p, s in sockets.items() if not isinstance(s, OSError)}
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and live:
        for port, sock in live.items():
            try:
                data, addr = sock.recvfrom(65535)
            except BlockingIOError:
                continue
            except OSError:
                continue
            entry = stats[port]
            entry["packets"] += 1
            entry["sizes"][len(data)] += 1
            entry["sources"][addr[0]] += 1
            # First bytes only, enough to recognise the protocol.
            entry["prefixes"].setdefault(len(data), data[:16].hex())
        time.sleep(0.002)

    for sock in live.values():
        sock.close()

    return {
        "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "listen_seconds": seconds,
        "bind_address": bind_address or "0.0.0.0",
        "ports": {
            str(port): {
                "packets": e["packets"],
                "sizes": dict(sorted(e["sizes"].items())),
                "sources": dict(e["sources"]),
                "prefix_by_size": e["prefixes"],
                "error": e["error"],
            }
            for port, e in stats.items()
        },
        "any_traffic": any(e["packets"] for e in stats.values()),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=20.0)
    parser.add_argument("--port", type=int, action="append", default=[])
    parser.add_argument(
        "--bind",
        default="",
        help="address to bind (default 0.0.0.0). Try the subnet broadcast "
        "address when rekordbox already holds the ports.",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    ports = tuple(args.port) if args.port else DJLINK_PORTS
    print(
        f"listening on {args.bind or '0.0.0.0'} {ports} for {args.seconds}s "
        "(passive; nothing is sent) ...",
        flush=True,
    )
    report = probe(ports, args.seconds, args.bind)

    for port, entry in report["ports"].items():
        if entry["error"]:
            print(f"  port {port}: {entry['error']}")
            continue
        print(f"  port {port}: {entry['packets']} packet(s)")
        for size, count in entry["sizes"].items():
            print(f"      size {size:5} x{count:<5} prefix {entry['prefix_by_size'][size]}")
        for source, count in entry["sources"].items():
            print(f"      from {source} x{count}")
    print(f"\nany traffic: {report['any_traffic']}")

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"written: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
