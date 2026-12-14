#!/usr/bin/env python3
"""Per-endpoint upload/download totals from a sentinel capture.

Answers "did something just ship a lot of data somewhere, and where to" -
which the packet-by-packet views don't, since a big upload looks like
hundreds of ordinary-sized frames.

Endpoints are named from TLS SNI / HTTP Host / HTTP2 :authority where
available, falling back to the bare IP. Loopback traffic is skipped: with the
transparent proxy every request appears twice (client -> glassgate over
127.0.0.1, then glassgate -> origin), and only the second leg is real
external egress - counting both would roughly double every number.

Usage:
    traffic-stats.py <pcap> [--keylog FILE] [--top N] [--bytes]
"""

from __future__ import annotations

import argparse
import collections
import subprocess
import sys

FIELDS = [
    "tcp.stream",
    "ip.src",
    "ip.dst",
    "tcp.len",
    "tls.handshake.extensions_server_name",
    "http.host",
    "http2.headers.authority",
]


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def is_loopback(ip: str) -> bool:
    return ip.startswith("127.")


def run_tshark(pcap: str, keylog: str | None) -> list[list[str]]:
    cmd = ["tshark", "-r", pcap]
    if keylog:
        cmd += ["-o", f"tls.keylog_file:{keylog}"]
    cmd += ["-T", "fields", "-E", "separator=|"]
    for f in FIELDS:
        cmd += ["-e", f]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=300, check=False)
    except FileNotFoundError:
        sys.exit("Error: tshark not found on PATH")
    except subprocess.TimeoutExpired:
        sys.exit("Error: tshark timed out reading the capture")
    return [line.split("|") for line in out.stdout.decode(errors="replace").splitlines()]


def first_value(raw: str) -> str:
    """tshark joins repeated occurrences of a field with commas."""
    return raw.split(",")[0].strip() if raw else ""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pcap")
    ap.add_argument("--keylog")
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--bytes", action="store_true", help="raw byte counts instead of human-readable")
    args = ap.parse_args()

    rows = run_tshark(args.pcap, args.keylog)
    if not rows:
        sys.exit("No packets read - is the capture empty?")

    # The local endpoint is whichever non-loopback address shows up in the most
    # packets; everything in the capture has the container at one end.
    freq: collections.Counter = collections.Counter()
    for r in rows:
        if len(r) < 4:
            continue
        for ip in (r[1], r[2]):
            if ip and not is_loopback(ip):
                freq[ip] += 1
    if not freq:
        sys.exit("No non-loopback traffic in this capture.")
    local_ip = freq.most_common(1)[0][0]

    stream_name: dict[str, str] = {}
    stream_peer: dict[str, str] = {}
    up: collections.Counter = collections.Counter()
    down: collections.Counter = collections.Counter()

    for r in rows:
        if len(r) < 7:
            continue
        stream, src, dst, length, sni, host, authority = r[:7]
        if not stream or is_loopback(src) or is_loopback(dst):
            continue
        name = first_value(authority) or first_value(host) or first_value(sni)
        if name and stream not in stream_name:
            stream_name[stream] = name
        peer = dst if src == local_ip else src
        if peer:
            stream_peer.setdefault(stream, peer)
        try:
            nbytes = int(length) if length else 0
        except ValueError:
            nbytes = 0
        if src == local_ip:
            up[stream] += nbytes
        elif dst == local_ip:
            down[stream] += nbytes

    totals_up: collections.Counter = collections.Counter()
    totals_down: collections.Counter = collections.Counter()
    streams_per: collections.Counter = collections.Counter()
    for stream in set(up) | set(down):
        label = stream_name.get(stream) or stream_peer.get(stream, "unknown")
        totals_up[label] += up[stream]
        totals_down[label] += down[stream]
        streams_per[label] += 1

    if not totals_up and not totals_down:
        sys.exit("No external traffic found (only loopback?).")

    fmt = (lambda n: str(n)) if args.bytes else human
    ranked = sorted(
        totals_up.keys() | totals_down.keys(),
        key=lambda k: totals_up[k] + totals_down[k],
        reverse=True,
    )

    print(f"Local endpoint: {local_ip}   (loopback/proxy-internal legs excluded)\n")
    print(f"{'ENDPOINT':<44} {'CONNS':>5} {'UP':>11} {'DOWN':>11} {'TOTAL':>11}")
    print("-" * 86)
    for label in ranked[: args.top]:
        u, d = totals_up[label], totals_down[label]
        shown = label if len(label) <= 44 else label[:41] + "..."
        print(f"{shown:<44} {streams_per[label]:>5} {fmt(u):>11} {fmt(d):>11} {fmt(u + d):>11}")

    gu, gd = sum(totals_up.values()), sum(totals_down.values())
    print("-" * 86)
    print(f"{'TOTAL':<44} {sum(streams_per.values()):>5} {fmt(gu):>11} {fmt(gd):>11} {fmt(gu + gd):>11}")
    if len(ranked) > args.top:
        print(f"\n({len(ranked) - args.top} more endpoints - raise --top to see them)")


if __name__ == "__main__":
    main()
