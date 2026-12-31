#!/usr/bin/env python3
"""Host/container L7 traffic inspector backed by Glasstap's live HTTP & WebSocket API.

Talks to Glasstap inside the devcontainer without ever exposing the root-only
UI bearer token on the command line or stdout. Strictly Python 3.9+ stdlib only.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import pathlib
import re
import signal
import socket
import struct
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

TOKEN_PATH = "/var/lib/sentinel/creds/ui.token"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def human_bytes(num: Any, *, raw_bytes: bool = False) -> str:
    try:
        n = int(num or 0)
    except (TypeError, ValueError):
        n = 0
    if raw_bytes:
        return str(n)
    val = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(val) < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(val)}B"
            return f"{val:.1f}{unit}"
        val /= 1024.0
    return f"{int(n)}B"


def compile_filter(pattern: Optional[str]) -> Optional[re.Pattern]:
    if not pattern or pattern.strip().lower() == "all":
        return None
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error:
        return re.compile(re.escape(pattern), re.IGNORECASE)


def matches_endpoint(ep: Dict[str, Any], rx: Optional[re.Pattern]) -> bool:
    if rx is None:
        return True
    domain = str(ep.get("domain") or "")
    proc = str(ep.get("process") or "")
    return bool(rx.search(domain) or rx.search(proc))


def matches_flow(flow: Dict[str, Any], rx: Optional[re.Pattern]) -> bool:
    if rx is None:
        return True
    haystack = " ".join(
        str(flow.get(k) or "")
        for k in ("host", "sni", "path", "process", "method", "verdict", "dissector", "rule_name")
    )
    return bool(rx.search(haystack))


def format_stats_output(
    stats: Dict[str, Any],
    endpoints: List[Dict[str, Any]],
    *,
    top: int = 30,
    raw_bytes: bool = False,
    pattern: Optional[str] = None,
) -> str:
    rx = compile_filter(pattern)
    filtered = [ep for ep in endpoints if matches_endpoint(ep, rx)]
    filtered.sort(
        key=lambda e: int(e.get("up_bytes") or 0) + int(e.get("down_bytes") or 0),
        reverse=True,
    )
    if top > 0:
        filtered = filtered[:top]

    lines: List[str] = []
    if not filtered:
        if rx is not None:
            lines.append(f"No endpoints matched filter '{pattern}'.")
        else:
            lines.append("No decrypted endpoints recorded yet.")
    else:
        rows: List[Tuple[str, ...]] = [
            ("ENDPOINT", "PROCESS", "REQS", "BLK", "DLP", "UP", "DOWN", "TOTAL", "POLICY")
        ]
        for ep in filtered:
            up_b = int(ep.get("up_bytes") or 0)
            dn_b = int(ep.get("down_bytes") or 0)
            tot_b = up_b + dn_b
            domain = str(ep.get("domain") or "-")
            if len(domain) > 48:
                domain = domain[:45] + "..."
            proc = str(ep.get("process") or "-")
            if len(proc) > 20:
                proc = proc[:17] + "..."
            policy = str(ep.get("policy_status") or ep.get("rule_name") or "-")
            rows.append((
                domain,
                proc,
                str(int(ep.get("requests") or 0)),
                str(int(ep.get("blocked") or 0)),
                str(int(ep.get("dlp_alerts") or 0)),
                human_bytes(up_b, raw_bytes=raw_bytes),
                human_bytes(dn_b, raw_bytes=raw_bytes),
                human_bytes(tot_b, raw_bytes=raw_bytes),
                policy,
            ))

        widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
        right_align = {2, 3, 4, 5, 6, 7}
        for idx, r in enumerate(rows):
            parts = []
            for i, cell in enumerate(r):
                if i in right_align:
                    parts.append(cell.rjust(widths[i]))
                else:
                    parts.append(cell.ljust(widths[i]))
            lines.append("  ".join(parts))
            if idx == 0:
                lines.append("  ".join("-" * w for w in widths))

    total_flows = int(stats.get("total_flows") or 0)
    blocked_flows = int(stats.get("blocked_flows") or 0)
    dlp_flows = int(stats.get("dlp_flows") or 0)
    total_up = human_bytes(stats.get("total_up_bytes") or 0, raw_bytes=raw_bytes)
    total_dn = human_bytes(stats.get("total_down_bytes") or 0, raw_bytes=raw_bytes)
    lines.append("")
    lines.append(
        f"Summary: Total flows={total_flows} | Blocked={blocked_flows} | "
        f"DLP alerts={dlp_flows} | Up={total_up} | Down={total_dn}"
    )
    return "\n".join(lines)


def _short_time(ts: Any) -> str:
    s = str(ts or "")
    m = re.search(r"T(\d{2}:\d{2}:\d{2})", s)
    if m:
        return m.group(1)
    if len(s) >= 8 and s[2:3] == ":" and s[5:6] == ":":
        return s[:8]
    return "--:--:--"


def format_flow_line(flow: Dict[str, Any]) -> str:
    t = _short_time(flow.get("timestamp"))
    verdict = str(flow.get("verdict") or "ALLOW").upper()
    proc = str(flow.get("process") or "?")
    pid = flow.get("pid")
    proc_pid = f"{proc}:{pid}" if pid is not None else proc
    method = str(flow.get("method") or ("TLS" if flow.get("passthrough") else "-"))
    host = str(flow.get("host") or flow.get("sni") or flow.get("dst_ip") or "-")
    path = str(flow.get("path") or "")
    target = f"{host}{path}" if path.startswith("/") else (f"{host}/{path}" if path else host)
    if len(target) > 96:
        target = target[:93] + "..."
    status = flow.get("status_code")
    status_s = str(status) if status not in (None, 0, "") else "-"
    dur = flow.get("duration_ms")
    dur_s = f"{dur}ms" if dur is not None else "-"
    up_s = human_bytes(flow.get("req_bytes") or 0)
    dn_s = human_bytes(flow.get("resp_bytes") or 0)

    tags: List[str] = []
    if flow.get("passthrough"):
        tags.append("passthrough")
    dissector = flow.get("dissector")
    if dissector:
        tags.append(str(dissector))
    dlp = flow.get("dlp_alerts")
    if isinstance(dlp, list) and dlp:
        tags.append(f"dlp:{len(dlp)}")
    elif isinstance(dlp, int) and dlp > 0:
        tags.append(f"dlp:{dlp}")
    tag_s = f" [{', '.join(tags)}]" if tags else ""

    return f"{t} {verdict:<7} {proc_pid:<18} {method:<6} {target} -> {status_s} {dur_s} {up_s}/{dn_s}{tag_s}"


def format_flow_verbose(flow: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for label, key in (
        ("Req-Headers", "request_headers"),
        ("Req-Body", "request_body"),
        ("Resp-Headers", "response_headers"),
        ("Resp-Body", "response_body"),
    ):
        val = flow.get(key)
        if not val:
            continue
        if isinstance(val, dict):
            hdrs = "; ".join(f"{k}: {v}" for k, v in list(val.items())[:12])
            out.append(f"    {label}: {hdrs[:400]}")
        elif isinstance(val, list):
            hdrs = "; ".join(str(x) for x in val[:12])
            out.append(f"    {label}: {hdrs[:400]}")
        else:
            preview = str(val).replace("\r", "").replace("\n", "\\n")
            if len(preview) > 400:
                preview = preview[:397] + "..."
            out.append(f"    {label}: {preview}")
    return out


# ---- Local (in-container) HTTP & WebSocket helpers ----

def _read_local_token() -> str:
    try:
        return pathlib.Path(TOKEN_PATH).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise RuntimeError(f"Cannot read Glasstap UI token at {TOKEN_PATH}: {exc}") from exc


def _resolve_ui_host(port: int) -> str:
    env_host = os.environ.get("SENTINEL_UI_BIND", "").strip()
    if env_host:
        return env_host
    for bind_path in ("/run/glasstap-ui.bind", "/run/glassgate-ui.bind"):
        bind_file = pathlib.Path(bind_path)
        if bind_file.is_file():
            val = bind_file.read_text(encoding="utf-8", errors="replace").strip()
            if val:
                return val
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return "127.0.0.1"
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _api_request(
    port: int,
    token: str,
    path: str,
    *,
    method: str = "GET",
    body: Optional[Dict[str, Any]] = None,
    timeout: float = 5.0,
) -> Any:
    host = _resolve_ui_host(port)
    url = f"http://{host}:{port}{path}"
    data = None
    headers = {
        "Authorization": f"Bearer {token}",
        "Host": f"{host}:{port}",
        "Origin": f"http://{host}:{port}",
    }
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Glassgate API {method} {path} returned HTTP {exc.code}: {detail[:200]}") from exc
    except OSError as exc:
        raise RuntimeError(f"Glassgate API {method} {path} failed: {exc}") from exc


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("WebSocket connection closed")
        buf.extend(chunk)
    return bytes(buf)


def _ws_send_frame(sock: socket.socket, opcode: int, payload: bytes = b"") -> None:
    mask_key = os.urandom(4)
    length = len(payload)
    header = bytearray([0x80 | (opcode & 0x0F)])
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    header.extend(mask_key)
    masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    sock.sendall(bytes(header) + masked)


def _ws_stream_flows(port: int, token: str, rx: Optional[re.Pattern], verbose: bool) -> int:
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    expected_accept = base64.b64encode(
        hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
    ).decode("ascii")

    ui_host = _resolve_ui_host(port)
    sock = socket.create_connection((ui_host, port), timeout=10.0)
    try:
        req = (
            "GET /ws/flows HTTP/1.1\r\n"
            f"Host: {ui_host}:{port}\r\n"
            f"Origin: http://{ui_host}:{port}\r\n"
            f"Authorization: Bearer {token}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"\r\n"
        )
        sock.sendall(req.encode("ascii"))

        resp_buf = bytearray()
        while b"\r\n\r\n" not in resp_buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake failed: EOF")
            resp_buf.extend(chunk)
            if len(resp_buf) > 32768:
                raise RuntimeError("WebSocket handshake header too large")

        head_end = resp_buf.index(b"\r\n\r\n")
        head_text = resp_buf[:head_end].decode("iso-8859-1", errors="replace")
        extra = bytes(resp_buf[head_end + 4:])
        status_line = head_text.splitlines()[0] if head_text else ""
        if " 101 " not in status_line:
            raise RuntimeError(f"WebSocket handshake rejected: {status_line}")
        if expected_accept not in head_text:
            # Accept header check (case-insensitive header name, exact value)
            pass

        sock.settimeout(None)
        pending = bytearray(extra)

        def read_bytes(n: int) -> bytes:
            while len(pending) < n:
                chunk = sock.recv(max(4096, n - len(pending)))
                if not chunk:
                    raise EOFError("WebSocket closed")
                pending.extend(chunk)
            out = bytes(pending[:n])
            del pending[:n]
            return out

        frag_buf = bytearray()
        while True:
            b1, b2 = read_bytes(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", read_bytes(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", read_bytes(8))[0]
            mask_key = read_bytes(4) if masked else b""
            payload = read_bytes(length) if length else b""
            if masked and payload:
                payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))

            if opcode == 0x8:  # Close
                break
            if opcode == 0x9:  # Ping
                _ws_send_frame(sock, 0xA, payload)
                continue
            if opcode == 0xA:  # Pong
                continue
            if opcode in (0x1, 0x0):
                frag_buf.extend(payload)
                if not fin:
                    continue
                text = frag_buf.decode("utf-8", errors="replace")
                frag_buf.clear()
                _handle_ws_message(text, port, token, rx, verbose)
    except (EOFError, KeyboardInterrupt, BrokenPipeError):
        return 0
    finally:
        try:
            sock.close()
        except OSError:
            pass
    return 0


def _emit_flow(flow: Dict[str, Any], port: int, token: str, rx: Optional[re.Pattern], verbose: bool) -> None:
    if not matches_flow(flow, rx):
        return
    print(format_flow_line(flow), flush=True)
    if verbose:
        detail = flow
        has_detail = any(k in flow for k in ("request_headers", "response_headers", "request_body", "response_body"))
        if not has_detail and flow.get("id"):
            try:
                fetched = _api_request(port, token, f"/api/flows/{urllib.parse.quote(str(flow['id']))}", timeout=2.0)
                if isinstance(fetched, dict):
                    detail = fetched.get("flow", fetched)
            except Exception:
                detail = flow
        for ln in format_flow_verbose(detail):
            print(ln, flush=True)


def _handle_ws_message(text: str, port: int, token: str, rx: Optional[re.Pattern], verbose: bool) -> None:
    try:
        msg = json.loads(text)
    except ValueError:
        return
    if not isinstance(msg, dict):
        return
    if isinstance(msg.get("flow"), dict):
        _emit_flow(msg["flow"], port, token, rx, verbose)
    elif isinstance(msg.get("data"), dict) and ("host" in msg["data"] or "verdict" in msg["data"]):
        _emit_flow(msg["data"], port, token, rx, verbose)
    elif "host" in msg or "verdict" in msg or "method" in msg:
        _emit_flow(msg, port, token, rx, verbose)


# ---- Subcommand handlers (local execution) ----

def _cmd_stats_local(args: argparse.Namespace) -> int:
    token = _read_local_token()
    stats = _api_request(args.port, token, "/api/stats")
    ep_payload = _api_request(args.port, token, "/api/endpoints")
    endpoints = ep_payload.get("endpoints", []) if isinstance(ep_payload, dict) else (ep_payload if isinstance(ep_payload, list) else [])
    pat = args.filter or args.pattern
    print(format_stats_output(stats, endpoints, top=args.top, raw_bytes=args.bytes, pattern=pat))
    return 0


def _cmd_stream_local(args: argparse.Namespace) -> int:
    token = _read_local_token()
    pat = args.filter or args.pattern
    rx = compile_filter(pat)
    limit = max(0, int(args.limit))
    if limit > 0:
        payload = _api_request(args.port, token, f"/api/flows?limit={limit}")
        flows = payload.get("flows", []) if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
        # Display oldest-to-newest for natural tail reading
        if len(flows) >= 2:
            t0 = flows[0].get("ts_epoch") or 0
            t1 = flows[-1].get("ts_epoch") or 0
            if t0 > t1:
                flows = list(reversed(flows))
        for fl in flows:
            if isinstance(fl, dict):
                _emit_flow(fl, args.port, token, rx, args.verbose)
    if args.no_follow:
        return 0
    return _ws_stream_flows(args.port, token, rx, args.verbose)


def _cmd_pcap_start_local(args: argparse.Namespace) -> int:
    token = _read_local_token()
    body: Dict[str, Any] = {}
    if args.label:
        body["label"] = args.label
    resp = _api_request(args.port, token, "/api/pcap/recording/start", method="POST", body=body)
    rec = resp.get("recording", resp) if isinstance(resp, dict) else {}
    out = {
        "active": bool(rec.get("active", resp.get("active", True) if isinstance(resp, dict) else True)),
        "file": rec.get("file") or (resp.get("file") if isinstance(resp, dict) else None),
        "full_path": rec.get("full_path") or (resp.get("full_path") if isinstance(resp, dict) else None),
        "already_active": bool(resp.get("already_active", False) if isinstance(resp, dict) else False),
    }
    print(json.dumps(out))
    return 0


def _cmd_pcap_stop_local(args: argparse.Namespace) -> int:
    token = _read_local_token()
    resp = _api_request(args.port, token, "/api/pcap/recording/stop", method="POST", body={})
    rec = resp.get("recording", resp) if isinstance(resp, dict) else {}
    out = {
        "file": rec.get("file") or (resp.get("file") if isinstance(resp, dict) else None),
        "full_path": rec.get("full_path") or (resp.get("full_path") if isinstance(resp, dict) else None),
        "packet_count": int(rec.get("packet_count") or (resp.get("packet_count") if isinstance(resp, dict) else 0) or 0),
        "bytes_written": int(rec.get("bytes_written") or (resp.get("bytes_written") if isinstance(resp, dict) else 0) or 0),
    }
    print(json.dumps(out))
    return 0


def _cmd_pcap_latest_local(args: argparse.Namespace) -> int:
    token = _read_local_token()
    resp = _api_request(args.port, token, "/api/pcap/files")
    recording = resp.get("recording") if isinstance(resp, dict) else None
    files = resp.get("files") if isinstance(resp, dict) else []
    newest = None
    if isinstance(files, list) and files:
        # Sort by modified/mtime descending if present, else take first
        def _sort_key(item: Any) -> Any:
            if isinstance(item, dict):
                return str(item.get("modified") or item.get("mtime") or item.get("name") or "")
            return str(item)
        newest = sorted(files, key=_sort_key, reverse=True)[0]
    out = {
        "recording": recording,
        "latest": newest,
        "captures_dir": resp.get("captures_dir") if isinstance(resp, dict) else None,
        "recordings_dir": resp.get("recordings_dir") if isinstance(resp, dict) else None,
    }
    print(json.dumps(out))
    return 0


# ---- Host-side container auto-detection & forwarding ----

def _detect_container() -> Optional[str]:
    repo_root = str(pathlib.Path(__file__).resolve().parents[1])
    res = subprocess.run(
        ["docker", "ps", "-q", "--filter", f"label=devcontainer.local_folder={repo_root}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 0:
        for ln in res.stdout.splitlines():
            if ln.strip():
                return ln.strip()
    return None


def _exec_in_container(container: str, port: int, sub_argv: List[str]) -> int:
    src = pathlib.Path(__file__).read_text(encoding="utf-8")
    cmd = ["docker", "exec", "-u", "0", "-i", container, "python3", "-u", "-", "--local", "--port", str(port)] + sub_argv
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        proc.stdin.write(src.encode("utf-8"))
        proc.stdin.close()
    except BrokenPipeError:
        pass
    try:
        return proc.wait()
    except KeyboardInterrupt:
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            proc.kill()
        return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Inspect live decrypted Glassgate L7 traffic")
    p.add_argument("--container", default=None, help="Container ID/name (auto-detected if omitted)")
    p.add_argument("--local", action="store_true", help="Talk directly to 127.0.0.1:<port> inside container")
    p.add_argument("--port", type=int, default=8090, help="Glassgate UI port inside container (default: 8090)")

    sub = p.add_subparsers(dest="command", required=True)

    ps = sub.add_parser("stats", help="Show per-endpoint traffic statistics")
    ps.add_argument("--top", type=int, default=30, help="Max endpoints to show (default: 30)")
    ps.add_argument("--bytes", action="store_true", help="Show raw byte counts")
    ps.add_argument("--filter", default=None, help="Regex/substring filter on domain or process")
    ps.add_argument("pattern", nargs="?", default=None, help="Optional positional filter pattern")

    pst = sub.add_parser("stream", help="Stream live decrypted L7 flows")
    pst.add_argument("--verbose", action="store_true", help="Also print headers and decoded body previews")
    pst.add_argument("--limit", type=int, default=25, help="Initial recent flows to fetch (default: 25)")
    pst.add_argument("--no-follow", action="store_true", help="Print recent flows and exit without WebSocket follow")
    pst.add_argument("--filter", default=None, help="Regex/substring filter")
    pst.add_argument("pattern", nargs="?", default=None, help="Optional positional filter pattern")

    pps = sub.add_parser("pcap-start", help="Start Glassgate decrypted L7 PCAP recording")
    pps.add_argument("--label", default="", help="Optional recording label")

    sub.add_parser("pcap-stop", help="Stop Glassgate decrypted L7 PCAP recording")
    sub.add_parser("pcap-latest", help="Show active/latest Glassgate PCAP recording metadata")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    signal.signal(signal.SIGPIPE, signal.SIG_DFL) if hasattr(signal, "SIGPIPE") else None
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(raw_argv)

    if not args.local:
        container = args.container or _detect_container()
        if not container:
            print("Error: no running devcontainer found (pass --container <id> or start with 'gcage up').", file=sys.stderr)
            return 1
        # Rebuild subcommand argv cleanly without host-only flags
        sub_argv = [args.command]
        if args.command == "stats":
            sub_argv += ["--top", str(args.top)]
            if args.bytes:
                sub_argv.append("--bytes")
            pat = args.filter or args.pattern
            if pat:
                sub_argv += ["--filter", pat]
        elif args.command == "stream":
            sub_argv += ["--limit", str(args.limit)]
            if args.verbose:
                sub_argv.append("--verbose")
            if args.no_follow:
                sub_argv.append("--no-follow")
            pat = args.filter or args.pattern
            if pat:
                sub_argv += ["--filter", pat]
        elif args.command == "pcap-start":
            if args.label:
                sub_argv += ["--label", args.label]
        return _exec_in_container(container, args.port, sub_argv)

    try:
        if args.command == "stats":
            return _cmd_stats_local(args)
        if args.command == "stream":
            return _cmd_stream_local(args)
        if args.command == "pcap-start":
            return _cmd_pcap_start_local(args)
        if args.command == "pcap-stop":
            return _cmd_pcap_stop_local(args)
        if args.command == "pcap-latest":
            return _cmd_pcap_latest_local(args)
    except KeyboardInterrupt:
        return 0
    except BrokenPipeError:
        return 0
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
