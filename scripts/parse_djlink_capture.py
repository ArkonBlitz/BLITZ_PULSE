"""Summarise UDP traffic from a pcapng capture, with no external dependencies.

Reads the pcapng that `pktmon etl2pcap` produces, extracts UDP datagrams, and
reports who sent what: source and destination addresses, ports, payload sizes,
counts and a hex prefix. Used to find out whether rekordbox actually broadcasts
Pro DJ Link status on this machine -- holding the ports open is not the same as
sending.
"""

from __future__ import annotations

import argparse
import json
import socket
import struct
from collections import defaultdict
from pathlib import Path

SHB = 0x0A0D0D0A
IDB = 0x00000001
EPB = 0x00000006
BYTE_ORDER_MAGIC = 0x1A2B3C4D
LINKTYPE_ETHERNET = 1


def _blocks(data: bytes):
    """Yield (block_type, body, endian) for each pcapng block."""
    offset = 0
    endian = "<"
    total = len(data)
    while offset + 12 <= total:
        block_type = struct.unpack_from(endian + "I", data, offset)[0]
        if block_type == SHB:
            magic = struct.unpack_from("<I", data, offset + 8)[0]
            endian = "<" if magic == BYTE_ORDER_MAGIC else ">"
            block_type = struct.unpack_from(endian + "I", data, offset)[0]
        length = struct.unpack_from(endian + "I", data, offset + 4)[0]
        if length < 12 or offset + length > total:
            break
        yield block_type, data[offset + 8 : offset + length - 4], endian
        offset += length


def _udp_from_ethernet(frame: bytes):
    """Return (src_ip, dst_ip, sport, dport, payload) or None."""
    if len(frame) < 14:
        return None
    ethertype = struct.unpack_from(">H", frame, 12)[0]
    offset = 14
    while ethertype in (0x8100, 0x88A8):  # VLAN tags
        if len(frame) < offset + 4:
            return None
        ethertype = struct.unpack_from(">H", frame, offset + 2)[0]
        offset += 4
    if ethertype != 0x0800:
        return None
    if len(frame) < offset + 20:
        return None
    ihl = (frame[offset] & 0x0F) * 4
    if frame[offset + 9] != 17:  # UDP
        return None
    src = socket.inet_ntoa(frame[offset + 12 : offset + 16])
    dst = socket.inet_ntoa(frame[offset + 16 : offset + 20])
    udp = offset + ihl
    if len(frame) < udp + 8:
        return None
    sport, dport, length = struct.unpack_from(">HHH", frame, udp)
    payload = frame[udp + 8 : udp + max(length, 8)]
    return src, dst, sport, dport, payload


def summarise(path: Path, ports: set[int] | None) -> dict:
    data = path.read_bytes()
    linktypes = []
    flows: dict[tuple, dict] = defaultdict(
        lambda: {"count": 0, "sizes": defaultdict(int), "prefix": {}}
    )
    frames = 0
    udp_seen = 0

    for block_type, body, endian in _blocks(data):
        if block_type == IDB:
            linktypes.append(struct.unpack_from(endian + "H", body, 0)[0])
            continue
        if block_type != EPB:
            continue
        frames += 1
        captured = struct.unpack_from(endian + "I", body, 12)[0]
        frame = body[20 : 20 + captured]
        parsed = _udp_from_ethernet(frame)
        if not parsed:
            continue
        src, dst, sport, dport, payload = parsed
        udp_seen += 1
        if ports and dport not in ports and sport not in ports:
            continue
        key = (src, dst, sport, dport)
        entry = flows[key]
        entry["count"] += 1
        entry["sizes"][len(payload)] += 1
        entry["prefix"].setdefault(len(payload), payload[:32].hex())

    return {
        "file": str(path),
        "link_types": linktypes,
        "frames": frames,
        "udp_datagrams": udp_seen,
        "flows": [
            {
                "src": k[0],
                "dst": k[1],
                "sport": k[2],
                "dport": k[3],
                "count": v["count"],
                "sizes": dict(sorted(v["sizes"].items())),
                "prefix_by_size": v["prefix"],
            }
            for k, v in sorted(flows.items(), key=lambda kv: -kv[1]["count"])
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("capture", type=Path)
    parser.add_argument("--port", type=int, action="append", default=[])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    ports = set(args.port) or None
    report = summarise(args.capture, ports)
    print(f"link types: {report['link_types']}  frames={report['frames']}  "
          f"udp={report['udp_datagrams']}")
    if not report["flows"]:
        print("no matching UDP flows")
    for flow in report["flows"]:
        print(f"\n  {flow['src']}:{flow['sport']} -> {flow['dst']}:{flow['dport']}  "
              f"x{flow['count']}")
        for size, count in flow["sizes"].items():
            print(f"      payload {size:5} x{count:<5} {flow['prefix_by_size'][size]}")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nwritten: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
