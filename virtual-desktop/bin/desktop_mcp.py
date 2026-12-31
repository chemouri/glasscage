#!/usr/bin/env python3
"""Streamable HTTP MCP server & authenticated CDP proxy for Glasscage Virtual Desktop.

Follows Glassgate's `/mcp` pattern:
  - Streamable HTTP JSON-RPC 2.0 on `POST /mcp` (and discovery metadata on `GET /mcp`)
  - `Authorization: Bearer <token>` (same capability token as `gcage display token`)
  - Strict boundary isolation (`MCP_BOUNDARY_FORBIDDEN_TOOLS` rejected over MCP)
  - Authenticated per-app Electron CDP proxy on `/cdp/<app>/...` (HTTP + WebSocket)

Stdlib only. Safe to import in standalone virtual-desktop mode (without
scripts/desktop-apps) or inside the full Glasscage sandbox.
"""
from __future__ import annotations

import base64
import http.client
import json
import os
import pathlib
import re
import select
import socket
import struct
import subprocess
import time
import urllib.parse
from typing import Any

PROTOCOL_VERSION = "2024-11-05"
APP_NAME = "glasscage-desktop"
APP_VERSION = "0.1.0"

# Boundary isolation: token rotation, session revocation, arbitrary shell
# execution, and stopping/restarting the display gateway itself stay CLI-only.
MCP_BOUNDARY_FORBIDDEN_TOOLS = frozenset({
    "token_rotate",
    "revoke_sessions",
    "exec_shell",
    "host_exec",
    "display_stop",
    "display_restart",
})

APP_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9_+.-]{1,64}$")
ALLOWED_APPS_ACTIONS = frozenset({"start", "stop", "restart", "status", "ensure"})
ALLOWED_BUTTONS = frozenset({"left", "middle", "right"})
ALLOWED_RECORD_ACTIONS = frozenset({"start", "stop", "status"})


class DesktopConfig:
    """Paths and runtime commands for the desktop MCP & CDP bridge."""

    def __init__(self) -> None:
        here = pathlib.Path(__file__).resolve().parent
        repo_scripts = here.parents[1] / "scripts"
        self.display_num = os.environ.get("DISPLAY_NUM") or os.environ.get("DISPLAY") or ":99"
        self.display_ctl = pathlib.Path(
            os.environ.get("VD_DISPLAY_CTL") or (here / "display-ctl.sh")
        )
        self.desktop_input = pathlib.Path(
            os.environ.get("VD_DESKTOP_INPUT") or (here / "desktop-input.sh")
        )
        self.desktop_ctl = pathlib.Path(
            os.environ.get("VD_DESKTOP_CTL") or (repo_scripts / "desktop-ctl.sh")
        )
        self.apps_dir = pathlib.Path(
            os.environ.get("VD_DESKTOP_APPS_DIR") or (repo_scripts / "desktop-apps")
        )
        self.desktop_browser = pathlib.Path(
            os.environ.get("VD_DESKTOP_BROWSER") or (repo_scripts / "desktop-browser.sh")
        )
        self.a11y_helper = here / "a11y_helper.py"
        self.dbus_sock = os.environ.get("VD_DBUS_SOCK") or "/shared/logs/dbus-session.sock"
        self.marionette_port = int(os.environ.get("VD_MARIONETTE_PORT") or "2828")
        default_caps = "/shared/captures" if os.path.isdir("/shared/captures") else "/tmp/virtual-desktop/captures"
        self.captures_dir = pathlib.Path(
            os.environ.get("VD_CAPTURES_DIR") or default_caps
        )


def _strip_quotes(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
        return val[1:-1]
    return val


def discover_desktop_apps(cfg: DesktopConfig) -> dict[str, dict[str, Any]]:
    """Read allowlisted desktop apps from `scripts/desktop-apps/*.conf`."""
    apps: dict[str, dict[str, Any]] = {}
    if not cfg.apps_dir.is_dir():
        return apps
    for conf in sorted(cfg.apps_dir.glob("*.conf")):
        app_id = conf.stem
        if not APP_NAME_RE.fullmatch(app_id):
            continue
        text = conf.read_text(encoding="utf-8", errors="replace")

        def grab(key: str, default: str = "", _text: str = text) -> str:
            m = re.search(rf'^{key}=(.+)$', _text, re.M)
            return _strip_quotes(m.group(1)) if m else default

        def grab_port(key: str, app_key_suffix: str, _app_id: str = app_id) -> int | None:
            raw = grab(key, "")
            m_def = re.search(r"\$\{[A-Za-z0-9_]+:-([0-9]+)\}", raw)
            port: int | None = None
            if raw.isdigit():
                port = int(raw)
            elif m_def:
                port = int(m_def.group(1))
            env_key = f"{_app_id.upper().replace('-', '_')}_{app_key_suffix}"
            if os.environ.get(env_key, "").isdigit():
                port = int(os.environ[env_key])
            return port

        cdp_port = grab_port("DESKTOP_CDP_PORT", "CDP_PORT")
        webkit_port = grab_port("DESKTOP_WEBKIT_INSPECTOR_PORT", "WEBKIT_INSPECTOR_PORT")
        marionette_port = grab_port("DESKTOP_MARIONETTE_PORT", "MARIONETTE_PORT")

        install_dir = grab("DESKTOP_INSTALL_DIR", f"/opt/{app_id}").replace("$APP", app_id)
        bin_path = grab("DESKTOP_BIN", f"{install_dir}/{app_id}")
        bin_path = bin_path.replace("$DESKTOP_INSTALL_DIR", install_dir).replace("$APP", app_id)
        display_name = grab("DESKTOP_DISPLAY_NAME", app_id)
        apps[app_id] = {
            "id": app_id,
            "display_name": display_name,
            "cdp_port": cdp_port,
            "webkit_inspector_port": webkit_port,
            "marionette_port": marionette_port,
            "install_dir": install_dir,
            "bin": bin_path,
            "installed": os.path.exists(bin_path) or os.path.isdir(install_dir),
        }
    return apps


def _tcp_open(port: int, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _run_cmd(argv: list[str], cfg: DesktopConfig, timeout: float = 30.0) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["DISPLAY"] = cfg.display_num
    env["DISPLAY_NUM"] = cfg.display_num
    proc = subprocess.run(
        argv,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def _safe_capture_path(cfg: DesktopConfig, raw_path: str | None, default_name: str) -> pathlib.Path:
    base = cfg.captures_dir.resolve()
    base.mkdir(parents=True, exist_ok=True)
    if not raw_path:
        return base / default_name
    cand = pathlib.Path(raw_path)
    if not cand.is_absolute():
        cand = base / cand
    resolved = cand.resolve()
    if resolved != base and base not in resolved.parents:
        raise ValueError(f"Capture path must stay inside {base}")
    return resolved


# --------------------------------------------------------------------------- #
# Minimal stdlib CDP WebSocket client (for built-in MCP CDP tools)
# --------------------------------------------------------------------------- #


class CdpError(RuntimeError):
    pass


def _cdp_http_json(port: int, path: str, timeout: float = 4.0) -> Any:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status < 200 or resp.status >= 300:
            raise CdpError(f"CDP {path} returned HTTP {resp.status}")
        return json.loads(raw.decode("utf-8"))
    except OSError as exc:
        raise CdpError(f"CDP port {port} unreachable: {exc}") from exc
    finally:
        conn.close()


def _cdp_ws_call(ws_url: str, method: str, params: dict[str, Any] | None = None, timeout: float = 10.0) -> Any:
    parsed = urllib.parse.urlsplit(ws_url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "ws" or host not in {"127.0.0.1", "localhost"}:
        raise CdpError(f"Refusing non-loopback or unsupported CDP WebSocket URL: {ws_url!r}")
    port = parsed.port or 80
    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                raise CdpError("CDP WebSocket closed during handshake")
            head += chunk
        status_line = head.split(b"\r\n", 1)[0]
        if b"101" not in status_line:
            raise CdpError(f"CDP WebSocket rejected: {status_line.decode(errors='replace')}")

        # Send masked text frame
        payload = json.dumps({"id": 1, "method": method, "params": params or {}}).encode("utf-8")
        mask = os.urandom(4)
        n = len(payload)
        if n < 126:
            hdr = bytearray([0x81, 0x80 | n])
        elif n < 65536:
            hdr = bytearray([0x81, 0x80 | 126]) + struct.pack("!H", n)
        else:
            hdr = bytearray([0x81, 0x80 | 127]) + struct.pack("!Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        sock.sendall(bytes(hdr) + mask + masked)

        # Read frames (skip async events until id==1)
        extra = head.split(b"\r\n\r\n", 1)[1]
        buf = bytearray(extra)

        def read_exact(k: int) -> bytes:
            while len(buf) < k:
                chunk = sock.recv(65536)
                if not chunk:
                    raise CdpError("CDP WebSocket closed before response")
                buf.extend(chunk)
            out = bytes(buf[:k])
            del buf[:k]
            return out

        while True:
            b1, b2 = read_exact(2)
            opcode = b1 & 0x0F
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", read_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", read_exact(8))[0]
            if b2 & 0x80:
                m = read_exact(4)
                body = bytes(b ^ m[i % 4] for i, b in enumerate(read_exact(ln)))
            else:
                body = read_exact(ln)
            if opcode == 0x8:
                raise CdpError("CDP WebSocket closed by target")
            if opcode == 0x9:
                # pong
                sock.sendall(bytes([0x8A, 0x80 | len(body)]) + os.urandom(4) + body)
                continue
            if opcode != 0x1:
                continue
            msg = json.loads(body.decode("utf-8"))
            if msg.get("id") == 1:
                if "error" in msg:
                    raise CdpError(f"CDP {method} error: {msg['error']}")
                return msg.get("result", {})
    finally:
        sock.close()


def _resolve_app_cdp_target(cfg: DesktopConfig, app: str, target_id: str | None = None) -> tuple[int, dict[str, Any]]:
    apps = discover_desktop_apps(cfg)
    info = apps.get(app)
    if not info:
        raise CdpError(f"Unknown desktop app {app!r}. Known: {', '.join(sorted(apps)) or 'none'}")
    port = info.get("cdp_port")
    if not port:
        raise CdpError(f"Desktop app {app!r} does not expose a CDP port")
    if not _tcp_open(port):
        raise CdpError(f"Desktop app {app!r} CDP :{port} is not listening (start it with desktop_app_control)")
    targets = _cdp_http_json(port, "/json/list")
    pages = [t for t in targets if t.get("webSocketDebuggerUrl")]
    if target_id:
        for t in pages:
            if t.get("id") == target_id:
                return port, t
        raise CdpError(f"CDP target {target_id!r} not found on {app}")
    # Prefer a full page target that is not a tiny floating button
    real_pages = [
        t for t in pages
        if t.get("type") == "page" and "floatingbutton" not in (t.get("url") or "").lower()
    ]
    chosen = (real_pages or [t for t in pages if t.get("type") == "page"] or pages)
    if not chosen:
        raise CdpError(f"No debuggable CDP pages found for {app}")
    return port, chosen[0]


# --------------------------------------------------------------------------- #
# Pure-stdlib Gecko / Firefox / Camoufox Marionette client
# --------------------------------------------------------------------------- #


class MarionetteError(RuntimeError):
    pass


class MarionetteClient:
    def __init__(self, host: str, port: int, timeout: float = 15.0) -> None:
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b""
        self.seq = 0
        self._recv()  # hello packet

    def _recv(self) -> Any:
        while b":" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise MarionetteError("marionette socket closed")
            self.buf += chunk
        len_s, rest = self.buf.split(b":", 1)
        length = int(len_s)
        while len(rest) < length:
            chunk = self.sock.recv(length - len(rest))
            if not chunk:
                raise MarionetteError("marionette truncated packet")
            rest += chunk
        self.buf = rest[length:]
        return json.loads(rest[:length].decode("utf-8"))

    def call(self, cmd: str, params: dict[str, Any] | None = None) -> Any:
        self.seq += 1
        mid = self.seq
        msg = json.dumps([0, mid, cmd, params or {}]).encode("utf-8")
        self.sock.sendall(f"{len(msg)}:".encode("ascii") + msg)
        while True:
            pkt = self._recv()
            if isinstance(pkt, list) and len(pkt) >= 4 and pkt[0] == 1 and pkt[1] == mid:
                if pkt[2] is not None:
                    raise MarionetteError(f"marionette {cmd} failed: {pkt[2]}")
                return pkt[3]

    def close(self) -> None:
        try:
            self.call("WebDriver:DeleteSession", {})
        except Exception:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def _marionette_port_for(cfg: DesktopConfig, app: str | None) -> int:
    if app:
        info = discover_desktop_apps(cfg).get(app)
        if not info or not info.get("marionette_port"):
            raise MarionetteError(f"Desktop app {app!r} has no DESKTOP_MARIONETTE_PORT")
        return int(info["marionette_port"])
    return int(cfg.marionette_port)


def _marionette_call(port: int, fn: Any) -> Any:
    c = MarionetteClient("127.0.0.1", port)
    try:
        c.call("WebDriver:NewSession", {})
        return fn(c)
    finally:
        c.close()


# --------------------------------------------------------------------------- #
# AT-SPI2 helper invocation (cross-toolkit GTK / Qt / Firefox / LibreOffice)
# --------------------------------------------------------------------------- #


def _run_a11y(cfg: DesktopConfig, payload: dict[str, Any]) -> dict[str, Any]:
    if not cfg.a11y_helper.is_file():
        return {"ok": False, "error": "a11y_helper.py missing"}
    py_bin = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else "python3"
    env = dict(os.environ)
    env["DISPLAY"] = cfg.display_num
    if os.path.exists(cfg.dbus_sock):
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={cfg.dbus_sock}"
    proc = subprocess.run(
        [py_bin, str(cfg.a11y_helper)],
        input=json.dumps(payload),
        env=env,
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    raw = (proc.stdout or "").strip()
    if raw:
        try:
            return json.loads(raw)
        except ValueError:
            pass
    return {"ok": False, "error": proc.stderr.strip() or f"a11y_helper exited {proc.returncode}"}


# --------------------------------------------------------------------------- #
# Authenticated HTTP + WebSocket CDP / WebKit Inspector reverse proxy
# --------------------------------------------------------------------------- #


def rewrite_cdp_payload(app: str, cdp_port: int, external_host: str, body: bytes, prefix: str = "cdp") -> bytes:
    """Rewrite container-loopback ws://127.0.0.1:<port>/... URLs to ws://<host>/<prefix>/<app>/..."""
    text = body.decode("utf-8", errors="replace")
    for origin in (f"127.0.0.1:{cdp_port}", f"localhost:{cdp_port}"):
        text = text.replace(f"ws://{origin}/", f"ws://{external_host}/{prefix}/{app}/")
        text = text.replace(f"wss://{origin}/", f"ws://{external_host}/{prefix}/{app}/")
        text = text.replace(f"ws={origin}/", f"ws={external_host}/{prefix}/{app}/")
    return text.encode("utf-8")


def _inspector_port_for(cfg: DesktopConfig, app: str, prefix: str) -> tuple[int | None, str | None]:
    info = discover_desktop_apps(cfg).get(app)
    if not info:
        return None, f"unknown desktop app: {app}"
    key = "webkit_inspector_port" if prefix == "inspector" else "cdp_port"
    port = info.get(key)
    if not port:
        return None, f"desktop app {app!r} does not expose {prefix} port"
    return int(port), None


def handle_cdp_http(
    handler: Any,
    cfg: DesktopConfig,
    app: str,
    subpath: str,
    query: str,
    prefix: str = "cdp",
    body: bytes | None = None,
) -> None:
    port, err_msg = _inspector_port_for(cfg, app, prefix)
    if port is None:
        handler._send_json(404, {"error": err_msg})
        return
    if not _tcp_open(port):
        handler._send_json(503, {"error": f"desktop app {app!r} {prefix} :{port} is not listening"})
        return
    target_path = "/" + subpath.lstrip("/")
    if target_path == "/":
        target_path = "/json/version" if prefix == "cdp" else "/"
    if query:
        target_path += "?" + query

    req_headers = {
        "Host": f"127.0.0.1:{port}",
        "Accept": handler.headers.get("Accept") or "*/*",
    }
    if body:
        ctype_in = handler.headers.get("Content-Type")
        if ctype_in:
            req_headers["Content-Type"] = ctype_in
        req_headers["Content-Length"] = str(len(body))
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(handler.command, target_path, body=(body if body else None), headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        ctype = resp.getheader("Content-Type") or "application/json"
        if "json" in ctype.lower() or "html" in ctype.lower() or target_path.startswith("/json"):
            ext_host = handler.headers.get("Host") or "127.0.0.1:7900"
            raw = rewrite_cdp_payload(app, port, ext_host, raw, prefix=prefix)
        handler._send(resp.status, raw, content_type=ctype, cache="no-store")
    except OSError as exc:
        handler._send_json(502, {"error": f"{prefix} proxy error for {app}: {exc}"})
    finally:
        conn.close()


def handle_cdp_websocket(handler: Any, cfg: DesktopConfig, app: str, subpath: str, query: str, prefix: str = "cdp") -> None:
    port, err_msg = _inspector_port_for(cfg, app, prefix)
    if port is None:
        handler._send_json(404, {"error": err_msg})
        return
    key = handler.headers.get("Sec-WebSocket-Key")
    if not key or (handler.headers.get("Upgrade") or "").lower() != "websocket":
        handler._send(400, b"Expected a WebSocket upgrade\n", content_type="text/plain; charset=utf-8")
        return

    try:
        upstream = socket.create_connection(("127.0.0.1", port), timeout=10)
    except OSError as exc:
        handler._send_json(503, {"error": f"CDP upstream :{port} unavailable: {exc}"})
        return

    target_path = "/" + subpath.lstrip("/")
    if query:
        target_path += "?" + query

    # Forward WebSocket upgrade to Electron CDP with container-loopback Host
    lines = [
        f"GET {target_path} HTTP/1.1",
        f"Host: 127.0.0.1:{port}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {key}",
        f"Sec-WebSocket-Version: {handler.headers.get('Sec-WebSocket-Version') or '13'}",
    ]
    proto = handler.headers.get("Sec-WebSocket-Protocol")
    if proto:
        lines.append(f"Sec-WebSocket-Protocol: {proto}")
    exts = handler.headers.get("Sec-WebSocket-Extensions")
    if exts:
        lines.append(f"Sec-WebSocket-Extensions: {exts}")
    upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))

    head = b""
    try:
        while b"\r\n\r\n" not in head:
            chunk = upstream.recv(4096)
            if not chunk:
                upstream.close()
                handler._send_json(502, {"error": "CDP upstream closed during WebSocket handshake"})
                return
            head += chunk
    except OSError as exc:
        upstream.close()
        handler._send_json(502, {"error": f"CDP handshake failed: {exc}"})
        return

    hdr_bytes, leftover = head.split(b"\r\n\r\n", 1)
    handler.close_connection = True
    handler.connection.sendall(hdr_bytes + b"\r\n\r\n")
    if leftover:
        handler.connection.sendall(leftover)

    # Raw bidirectional TCP relay between external CDP client and container Electron CDP
    client_sock = handler.connection
    client_sock.setblocking(False)
    upstream.setblocking(False)
    try:
        while True:
            rlist, _, _ = select.select([client_sock, upstream], [], [], 300.0)
            if not rlist:
                break
            for src in rlist:
                dst = upstream if src is client_sock else client_sock
                try:
                    data = src.recv(65536)
                except (BlockingIOError, InterruptedError):
                    continue
                if not data:
                    return
                dst.setblocking(True)
                try:
                    dst.sendall(data)
                finally:
                    dst.setblocking(False)
    except OSError:
        pass
    finally:
        try:
            upstream.close()
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# MCP Tool Registry & Execution
# --------------------------------------------------------------------------- #


def published_tool_defs() -> list[dict[str, Any]]:
    return [
        {
            "name": "desktop_apps_list",
            "description": "List registered desktop GUI apps (e.g. qoder-ide, trae-ide, openwork, t3-code), install status, running state, CDP readiness, and host CDP proxy URL.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "desktop_app_control",
            "description": "Start, stop, restart, ensure, or inspect an allowlisted desktop GUI app on the virtual X11 display (:99).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "app": {"type": "string", "description": "Desktop app id (e.g. qoder-ide, trae-ide, openwork, t3-code)"},
                    "action": {"type": "string", "enum": ["start", "stop", "restart", "status", "ensure"]},
                },
                "required": ["app", "action"],
            },
        },
        {
            "name": "display_status",
            "description": "Get virtual display (:99) backend, resolution, active noVNC clients, and recording state.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "display_windows",
            "description": "List open X11 windows on the virtual display with window id, title, wm_class, pid, and geometry.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "display_focus",
            "description": "Focus/raise an X11 window by hex window id (0x...) or title substring.",
            "inputSchema": {
                "type": "object",
                "properties": {"target": {"type": "string"}},
                "required": ["target"],
            },
        },
        {
            "name": "display_resize",
            "description": "Resize the virtual display via XRandR (width 640..7680, height 480..4320).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "width": {"type": "integer", "minimum": 640, "maximum": 7680},
                    "height": {"type": "integer", "minimum": 480, "maximum": 4320},
                },
                "required": ["width", "height"],
            },
        },
        {
            "name": "display_screenshot",
            "description": "Capture a PNG screenshot of the virtual display (:99). Returns the image directly plus saved file path.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "Optional filename inside captures dir"},
                },
            },
        },
        {
            "name": "display_record",
            "description": "Start, stop, or inspect MP4 video recording of the virtual display (:99).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["start", "stop", "status"]},
                    "filename": {"type": "string", "description": "Optional output filename inside captures dir (for start)"},
                    "fps": {"type": "integer", "minimum": 1, "maximum": 60, "default": 15},
                },
                "required": ["action"],
            },
        },
        {
            "name": "display_move",
            "description": "Move the X11 mouse pointer to (x, y).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer", "minimum": 0},
                    "y": {"type": "integer", "minimum": 0},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "display_click",
            "description": "Click the X11 mouse at (x, y) (or current position if omitted).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer", "minimum": 0},
                    "y": {"type": "integer", "minimum": 0},
                    "button": {"type": "string", "enum": ["left", "middle", "right"], "default": "left"},
                    "repeat": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
                },
            },
        },
        {
            "name": "display_drag",
            "description": "Drag the mouse from (x1, y1) to (x2, y2).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "x1": {"type": "integer", "minimum": 0},
                    "y1": {"type": "integer", "minimum": 0},
                    "x2": {"type": "integer", "minimum": 0},
                    "y2": {"type": "integer", "minimum": 0},
                    "button": {"type": "string", "enum": ["left", "middle", "right"], "default": "left"},
                },
                "required": ["x1", "y1", "x2", "y2"],
            },
        },
        {
            "name": "display_scroll",
            "description": "Scroll wheel ticks (positive=up/right, negative=down/left), optionally moving to (x, y) first.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "amount": {"type": "integer"},
                    "x": {"type": "integer", "minimum": 0},
                    "y": {"type": "integer", "minimum": 0},
                    "horizontal": {"type": "boolean", "default": False},
                },
                "required": ["amount"],
            },
        },
        {
            "name": "display_type",
            "description": "Type UTF-8 text into the currently focused X11 window.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "delay_ms": {"type": "integer", "minimum": 0, "maximum": 500, "default": 12},
                },
                "required": ["text"],
            },
        },
        {
            "name": "display_key",
            "description": "Press X11 key combo(s), e.g. ['ctrl+shift+p'] or ['Return'] or ['Escape'].",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "keys": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                },
                "required": ["keys"],
            },
        },
        {
            "name": "display_clipboard",
            "description": "Read or write the X11 desktop CLIPBOARD.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["get", "set"]},
                    "text": {"type": "string"},
                },
                "required": ["action"],
            },
        },
        {
            "name": "cdp_list_targets",
            "description": "List live CDP pages/webviews for a running Electron desktop app (e.g. qoder-ide, trae-ide, openwork, t3-code).",
            "inputSchema": {
                "type": "object",
                "properties": {"app": {"type": "string"}},
                "required": ["app"],
            },
        },
        {
            "name": "cdp_evaluate",
            "description": "Evaluate JavaScript inside an Electron app's renderer DOM over CDP (Runtime.evaluate).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "app": {"type": "string"},
                    "expression": {"type": "string"},
                    "target_id": {"type": "string"},
                },
                "required": ["app", "expression"],
            },
        },
        {
            "name": "cdp_screenshot",
            "description": "Capture a PNG screenshot directly from an Electron app's CDP target (Page.captureScreenshot).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "app": {"type": "string"},
                    "target_id": {"type": "string"},
                },
                "required": ["app"],
            },
        },
        {
            "name": "cdp_click_selector",
            "description": "Scroll a CSS selector into view inside an Electron app's DOM and click its center via CDP Input.dispatchMouseEvent.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "app": {"type": "string"},
                    "selector": {"type": "string"},
                    "target_id": {"type": "string"},
                },
                "required": ["app", "selector"],
            },
        },
        {
            "name": "cdp_type_selector",
            "description": "Focus a CSS selector in an Electron app's DOM, optionally clear it, insert text via CDP Input.insertText, and optionally press Enter.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "app": {"type": "string"},
                    "selector": {"type": "string"},
                    "text": {"type": "string"},
                    "clear": {"type": "boolean", "default": False},
                    "press_enter": {"type": "boolean", "default": False},
                    "target_id": {"type": "string"},
                },
                "required": ["app", "selector", "text"],
            },
        },
        {
            "name": "a11y_tree",
            "description": "Inspect the cross-toolkit AT-SPI2 accessibility widget tree (GTK, Qt, Firefox, LibreOffice, accessible Electron apps). Works without CDP.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "app": {"type": "string", "description": "Filter by application name substring"},
                    "role": {"type": "string", "description": "Filter by role substring (e.g. button, text, menu item)"},
                    "name": {"type": "string", "description": "Filter by accessible name substring"},
                    "max_depth": {"type": "integer", "minimum": 1, "maximum": 20, "default": 6},
                    "max_nodes": {"type": "integer", "minimum": 1, "maximum": 500, "default": 120},
                },
            },
        },
        {
            "name": "a11y_action",
            "description": "Invoke an AT-SPI2 accessibility action (click, press, activate, focus) on any GTK/Qt/Firefox/native widget by path or app+role+name.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "default": "click"},
                    "path": {"type": "string", "description": "Slash-separated index path from a11y_tree"},
                    "app": {"type": "string"},
                    "role": {"type": "string"},
                    "name": {"type": "string"},
                },
            },
        },
        {
            "name": "a11y_set_text",
            "description": "Set text on an editable AT-SPI2 widget (GTK/Qt/Firefox/etc.) without pixel coordinates.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "path": {"type": "string"},
                    "app": {"type": "string"},
                    "role": {"type": "string"},
                    "name": {"type": "string"},
                },
                "required": ["text"],
            },
        },
        {
            "name": "gecko_launch",
            "description": "Launch the default Firefox/Camoufox desktop browser (devc-browser) on :99 with Marionette automation enabled.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Optional initial URL to open"},
                },
            },
        },
        {
            "name": "gecko_navigate",
            "description": "Navigate the Marionette-enabled Firefox/Camoufox browser to a URL and return title and current URL.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "app": {"type": "string", "description": "Optional DESKTOP_MARIONETTE_PORT app id (omit for devc-browser)"},
                },
                "required": ["url"],
            },
        },
        {
            "name": "gecko_evaluate",
            "description": "Execute JavaScript in the Marionette-enabled Firefox/Camoufox browser and return its value.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "script": {"type": "string", "description": "JS body (use `return ...;` for a return value)"},
                    "app": {"type": "string"},
                },
                "required": ["script"],
            },
        },
        {
            "name": "gecko_click_selector",
            "description": "Click an element matching a CSS selector in Firefox/Camoufox via Marionette.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "selector": {"type": "string"},
                    "app": {"type": "string"},
                },
                "required": ["selector"],
            },
        },
        {
            "name": "gecko_type_selector",
            "description": "Clear and type text into an element matching a CSS selector in Firefox/Camoufox via Marionette.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "selector": {"type": "string"},
                    "text": {"type": "string"},
                    "app": {"type": "string"},
                },
                "required": ["selector", "text"],
            },
        },
        {
            "name": "gecko_screenshot",
            "description": "Capture a PNG screenshot of the Firefox/Camoufox viewport via Marionette.",
            "inputSchema": {
                "type": "object",
                "properties": {"app": {"type": "string"}},
            },
        },
    ]


def _text_result(data: Any, *, is_error: bool = False) -> dict[str, Any]:
    txt = data if isinstance(data, str) else json.dumps(data, indent=2)
    out: dict[str, Any] = {
        "isError": is_error,
        "content": [{"type": "text", "text": txt}],
    }
    if isinstance(data, dict):
        out["structuredContent"] = data
    return out


def execute_tool(cfg: DesktopConfig, gate: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name in MCP_BOUNDARY_FORBIDDEN_TOOLS:
        return _text_result(
            f"Boundary Isolation Policy: '{name}' is restricted to the local CLI (`gcage display ...`).",
            is_error=True,
        )

    try:
        if name == "desktop_apps_list":
            apps = discover_desktop_apps(cfg)
            rows = []
            for aid, info in apps.items():
                port = info.get("cdp_port")
                wport = info.get("webkit_inspector_port")
                mport = info.get("marionette_port")
                cdp_ready = bool(port and _tcp_open(port))
                webkit_ready = bool(wport and _tcp_open(wport))
                marionette_ready = bool(mport and _tcp_open(mport))
                pid_file = pathlib.Path(f"/shared/logs/desktop-{aid}.pid")
                pid = None
                if pid_file.is_file():
                    raw = pid_file.read_text(encoding="utf-8", errors="ignore").strip()
                    if raw.isdigit():
                        pid = int(raw)
                rows.append({
                    **info,
                    "pid": pid,
                    "cdp_ready": cdp_ready,
                    "cdp_host_url": f"http://127.0.0.1:{gate.cfg.port}/cdp/{aid}" if port else None,
                    "webkit_inspector_ready": webkit_ready,
                    "inspector_host_url": f"http://127.0.0.1:{gate.cfg.port}/inspector/{aid}" if wport else None,
                    "marionette_ready": marionette_ready,
                })
            return _text_result({"apps": rows})

        if name == "desktop_app_control":
            app = str(args.get("app", "")).strip()
            action = str(args.get("action", "")).strip()
            apps = discover_desktop_apps(cfg)
            if app not in apps:
                return _text_result(f"Unknown app {app!r}. Known: {', '.join(sorted(apps))}", is_error=True)
            if action not in ALLOWED_APPS_ACTIONS:
                return _text_result(f"Invalid action {action!r}", is_error=True)
            if not cfg.desktop_ctl.is_file():
                return _text_result("desktop-ctl.sh not available in standalone mode", is_error=True)
            rc, out, err = _run_cmd([str(cfg.desktop_ctl), app, action], cfg, timeout=45.0)
            return _text_result({"app": app, "action": action, "rc": rc, "output": out, "error": err}, is_error=(rc != 0))

        if name == "display_status":
            rc, geom, _ = _run_cmd([str(cfg.desktop_input), "geometry"], cfg)
            _, rec, _ = _run_cmd([str(cfg.display_ctl), "record", "status"], cfg)
            return _text_result({
                "display": cfg.display_num,
                "resolution": geom if rc == 0 else "unknown",
                "novnc_clients": gate.stats.get("clients", 0),
                "controller_active": bool(gate.lease.owner()),
                "recording": rec,
            })

        if name == "display_windows":
            rc, out, err = _run_cmd([str(cfg.desktop_input), "windows", "--json"], cfg)
            if rc != 0:
                return _text_result(err or "failed to list windows", is_error=True)
            return _text_result({"windows": json.loads(out or "[]")})

        if name == "display_focus":
            target = str(args.get("target", "")).strip()
            if not target or len(target) > 200:
                return _text_result("target must be a non-empty window id or title", is_error=True)
            rc, out, err = _run_cmd([str(cfg.desktop_input), "focus", target], cfg)
            return _text_result({"focused": target, "ok": rc == 0, "error": err}, is_error=(rc != 0))

        if name == "display_resize":
            w = int(args["width"])
            h = int(args["height"])
            rc, out, err = _run_cmd([str(cfg.desktop_input), "resize", f"{w}x{h}"], cfg)
            return _text_result({"resolution": out, "error": err}, is_error=(rc != 0))

        if name == "display_screenshot":
            fn = args.get("filename")
            if fn:
                fn = pathlib.Path(str(fn)).name
            default_name = f"mcp-screenshot-{int(time.time() * 1000)}.png"
            out_path = _safe_capture_path(cfg, fn, default_name)
            rc, out, err = _run_cmd([str(cfg.display_ctl), "screenshot", str(out_path)], cfg, timeout=15.0)
            if rc != 0 or not out_path.is_file():
                return _text_result(err or out or "screenshot failed", is_error=True)
            raw_bytes = out_path.read_bytes()
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            _, geom, _ = _run_cmd([str(cfg.desktop_input), "geometry"], cfg)
            return {
                "isError": False,
                "content": [
                    {"type": "image", "data": b64, "mimeType": "image/png"},
                    {"type": "text", "text": json.dumps({"path": str(out_path), "resolution": geom, "bytes": len(raw_bytes)})},
                ],
                "structuredContent": {"path": str(out_path), "resolution": geom, "bytes": len(raw_bytes)},
            }

        if name == "display_record":
            action = str(args.get("action", "")).strip()
            if action not in ALLOWED_RECORD_ACTIONS:
                return _text_result(f"Invalid record action {action!r}", is_error=True)
            cmd = [str(cfg.display_ctl), "record", action]
            if action == "start":
                fn = args.get("filename")
                if fn:
                    fn = pathlib.Path(str(fn)).name
                    out_path = _safe_capture_path(cfg, fn, fn)
                    cmd += ["--output", str(out_path)]
                fps = int(args.get("fps", 15))
                if not 1 <= fps <= 60:
                    return _text_result("fps must be 1..60", is_error=True)
                cmd += ["--fps", str(fps)]
            rc, out, err = _run_cmd(cmd, cfg, timeout=20.0)
            return _text_result({"action": action, "rc": rc, "output": out, "error": err}, is_error=(rc != 0))

        if name == "display_move":
            x, y = int(args["x"]), int(args["y"])
            rc, out, err = _run_cmd([str(cfg.desktop_input), "move", str(x), str(y)], cfg)
            return _text_result({"x": x, "y": y, "ok": rc == 0, "error": err}, is_error=(rc != 0))

        if name == "display_click":
            btn = str(args.get("button", "left")).lower()
            if btn not in ALLOWED_BUTTONS:
                return _text_result(f"invalid button {btn!r}", is_error=True)
            repeat = int(args.get("repeat", 1))
            if not 1 <= repeat <= 3:
                return _text_result("repeat must be 1..3", is_error=True)
            cmd = [str(cfg.desktop_input), "click"]
            if "x" in args and "y" in args and args["x"] is not None and args["y"] is not None:
                cmd += [str(int(args["x"])), str(int(args["y"]))]
            cmd += ["--button", btn, "--repeat", str(repeat)]
            rc, out, err = _run_cmd(cmd, cfg)
            return _text_result({"ok": rc == 0, "error": err}, is_error=(rc != 0))

        if name == "display_drag":
            btn = str(args.get("button", "left")).lower()
            if btn not in ALLOWED_BUTTONS:
                return _text_result(f"invalid button {btn!r}", is_error=True)
            cmd = [
                str(cfg.desktop_input), "drag",
                str(int(args["x1"])), str(int(args["y1"])),
                str(int(args["x2"])), str(int(args["y2"])),
                "--button", btn,
            ]
            rc, out, err = _run_cmd(cmd, cfg)
            return _text_result({"ok": rc == 0, "error": err}, is_error=(rc != 0))

        if name == "display_scroll":
            amount = int(args["amount"])
            cmd = [str(cfg.desktop_input), "scroll", str(amount)]
            if "x" in args and "y" in args and args["x"] is not None and args["y"] is not None:
                cmd += ["--x", str(int(args["x"])), "--y", str(int(args["y"]))]
            if args.get("horizontal"):
                cmd.append("--horizontal")
            rc, out, err = _run_cmd(cmd, cfg)
            return _text_result({"ok": rc == 0, "error": err}, is_error=(rc != 0))

        if name == "display_type":
            text = str(args.get("text", ""))
            delay_ms = int(args.get("delay_ms", 12))
            if not 0 <= delay_ms <= 500:
                return _text_result("delay_ms must be 0..500", is_error=True)
            rc, out, err = _run_cmd(
                [str(cfg.desktop_input), "type", "--delay", str(delay_ms), "--", text],
                cfg,
                timeout=max(15.0, len(text) * (delay_ms / 1000.0) + 10.0),
            )
            return _text_result({"ok": rc == 0, "chars": len(text), "error": err}, is_error=(rc != 0))

        if name == "display_key":
            keys = [str(k) for k in (args.get("keys") or [])]
            if not keys:
                return _text_result("keys must be non-empty", is_error=True)
            for k in keys:
                if not SAFE_KEY_RE.fullmatch(k):
                    return _text_result(f"invalid key token {k!r}", is_error=True)
            rc, out, err = _run_cmd([str(cfg.desktop_input), "key", *keys], cfg)
            return _text_result({"ok": rc == 0, "keys": keys, "error": err}, is_error=(rc != 0))

        if name == "display_clipboard":
            action = str(args.get("action", "get")).strip()
            if action == "get":
                rc, out, err = _run_cmd([str(cfg.desktop_input), "clipboard", "get"], cfg)
                return _text_result({"text": out, "error": err}, is_error=(rc != 0))
            if action == "set":
                text = str(args.get("text", ""))
                rc, out, err = _run_cmd([str(cfg.desktop_input), "clipboard", "set", text], cfg)
                return _text_result({"ok": rc == 0, "error": err}, is_error=(rc != 0))
            return _text_result("clipboard action must be get or set", is_error=True)

        if name == "cdp_list_targets":
            app = str(args.get("app", "")).strip()
            apps = discover_desktop_apps(cfg)
            info = apps.get(app)
            if not info or not info.get("cdp_port"):
                return _text_result(f"Unknown or non-CDP app {app!r}", is_error=True)
            port = int(info["cdp_port"])
            if not _tcp_open(port):
                return _text_result(f"CDP :{port} not listening for {app}", is_error=True)
            targets = _cdp_http_json(port, "/json/list")
            cleaned = [
                {
                    "id": t.get("id"),
                    "type": t.get("type"),
                    "title": t.get("title"),
                    "url": t.get("url"),
                    "cdp_http_url": f"http://127.0.0.1:{gate.cfg.port}/cdp/{app}",
                }
                for t in targets
            ]
            return _text_result({"app": app, "targets": cleaned})

        if name == "cdp_evaluate":
            app = str(args.get("app", "")).strip()
            expr = str(args.get("expression", ""))
            tid = args.get("target_id")
            _, target = _resolve_app_cdp_target(cfg, app, tid)
            res = _cdp_ws_call(
                target["webSocketDebuggerUrl"],
                "Runtime.evaluate",
                {"expression": expr, "returnByValue": True, "awaitPromise": True},
            )
            if "exceptionDetails" in res:
                return _text_result({"exception": res["exceptionDetails"]}, is_error=True)
            val = (res.get("result") or {}).get("value")
            return _text_result({"target_id": target.get("id"), "title": target.get("title"), "value": val})

        if name == "cdp_screenshot":
            app = str(args.get("app", "")).strip()
            tid = args.get("target_id")
            _, target = _resolve_app_cdp_target(cfg, app, tid)
            res = _cdp_ws_call(target["webSocketDebuggerUrl"], "Page.captureScreenshot", {"format": "png"})
            b64 = res.get("data", "")
            if not b64:
                return _text_result("CDP Page.captureScreenshot returned empty data", is_error=True)
            return {
                "isError": False,
                "content": [
                    {"type": "image", "data": b64, "mimeType": "image/png"},
                    {"type": "text", "text": json.dumps({"app": app, "target_id": target.get("id"), "title": target.get("title")})},
                ],
                "structuredContent": {"app": app, "target_id": target.get("id"), "title": target.get("title")},
            }

        if name == "cdp_click_selector":
            app = str(args.get("app", "")).strip()
            selector = str(args.get("selector", ""))
            tid = args.get("target_id")
            _, target = _resolve_app_cdp_target(cfg, app, tid)
            js = f"""(() => {{
              const el = document.querySelector({json.dumps(selector)});
              if (!el) return {{found: false}};
              el.scrollIntoView({{block: 'center', inline: 'center'}});
              const r = el.getBoundingClientRect();
              return {{found: true, x: r.left + r.width / 2, y: r.top + r.height / 2, tag: el.tagName}};
            }})()"""
            res = _cdp_ws_call(target["webSocketDebuggerUrl"], "Runtime.evaluate", {"expression": js, "returnByValue": True})
            info = (res.get("result") or {}).get("value") or {}
            if not info.get("found"):
                return _text_result(f"Selector not found: {selector}", is_error=True)
            cx, cy = float(info["x"]), float(info["y"])
            ws_url = target["webSocketDebuggerUrl"]
            _cdp_ws_call(ws_url, "Input.dispatchMouseEvent", {"type": "mouseMoved", "x": cx, "y": cy})
            _cdp_ws_call(ws_url, "Input.dispatchMouseEvent", {"type": "mousePressed", "x": cx, "y": cy, "button": "left", "clickCount": 1})
            _cdp_ws_call(ws_url, "Input.dispatchMouseEvent", {"type": "mouseReleased", "x": cx, "y": cy, "button": "left", "clickCount": 1})
            return _text_result({"clicked": selector, "x": cx, "y": cy, "tag": info.get("tag")})

        if name == "cdp_type_selector":
            app = str(args.get("app", "")).strip()
            selector = str(args.get("selector", ""))
            text = str(args.get("text", ""))
            clear = bool(args.get("clear", False))
            press_enter = bool(args.get("press_enter", False))
            tid = args.get("target_id")
            _, target = _resolve_app_cdp_target(cfg, app, tid)
            ws_url = target["webSocketDebuggerUrl"]
            js = f"""(() => {{
              const el = document.querySelector({json.dumps(selector)});
              if (!el) return {{found: false}};
              el.scrollIntoView({{block: 'center', inline: 'center'}});
              el.focus();
              const r = el.getBoundingClientRect();
              if ({'true' if clear else 'false'} && 'value' in el) {{
                el.value = '';
                el.dispatchEvent(new Event('input', {{bubbles: true}}));
              }}
              return {{found: true, x: r.left + r.width / 2, y: r.top + r.height / 2}};
            }})()"""
            res = _cdp_ws_call(ws_url, "Runtime.evaluate", {"expression": js, "returnByValue": True})
            info = (res.get("result") or {}).get("value") or {}
            if not info.get("found"):
                return _text_result(f"Selector not found: {selector}", is_error=True)
            cx, cy = float(info["x"]), float(info["y"])
            _cdp_ws_call(ws_url, "Input.dispatchMouseEvent", {"type": "mousePressed", "x": cx, "y": cy, "button": "left", "clickCount": 1})
            _cdp_ws_call(ws_url, "Input.dispatchMouseEvent", {"type": "mouseReleased", "x": cx, "y": cy, "button": "left", "clickCount": 1})
            if text:
                _cdp_ws_call(ws_url, "Input.insertText", {"text": text})
            if press_enter:
                _cdp_ws_call(ws_url, "Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})
                _cdp_ws_call(ws_url, "Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})
            return _text_result({"typed": len(text), "selector": selector, "press_enter": press_enter})

        if name == "a11y_tree":
            res = _run_a11y(cfg, {
                "cmd": "tree",
                "app": args.get("app", ""),
                "role": args.get("role", ""),
                "name": args.get("name", ""),
                "max_depth": int(args.get("max_depth", 6)),
                "max_nodes": int(args.get("max_nodes", 120)),
            })
            return _text_result(res, is_error=not res.get("ok"))

        if name == "a11y_action":
            res = _run_a11y(cfg, {
                "cmd": "action",
                "action": args.get("action", "click"),
                "path": args.get("path"),
                "app": args.get("app", ""),
                "role": args.get("role", ""),
                "name": args.get("name", ""),
            })
            return _text_result(res, is_error=not res.get("ok"))

        if name == "a11y_set_text":
            res = _run_a11y(cfg, {
                "cmd": "set_text",
                "text": str(args.get("text", "")),
                "path": args.get("path"),
                "app": args.get("app", ""),
                "role": args.get("role", ""),
                "name": args.get("name", ""),
            })
            return _text_result(res, is_error=not res.get("ok"))

        if name == "gecko_launch":
            if not cfg.desktop_browser.is_file():
                return _text_result("desktop-browser.sh not available", is_error=True)
            env = dict(os.environ)
            env["DISPLAY"] = cfg.display_num
            env["DISPLAY_NUM"] = cfg.display_num
            env["DEVC_BROWSER_MARIONETTE_PORT"] = str(cfg.marionette_port)
            argv = [str(cfg.desktop_browser)]
            url = str(args.get("url") or "").strip()
            if url:
                parsed = urllib.parse.urlsplit(url)
                if (
                    url.startswith("-")
                    or any(ch in url for ch in ("\r", "\n", "\x00"))
                    or parsed.scheme not in {"http", "https"}
                    or not parsed.netloc
                ):
                    return _text_result(f"Invalid URL for gecko_launch: {url!r} (expected http/https URL)", is_error=True)
                argv += ["--", url]
            subprocess.run(argv, env=env, capture_output=True, text=True, timeout=20.0, check=False)
            deadline = time.time() + 15.0
            while time.time() < deadline:
                if _tcp_open(cfg.marionette_port):
                    return _text_result({"ok": True, "marionette_port": cfg.marionette_port})
                time.sleep(0.3)
            return _text_result(f"Gecko Marionette did not open on :{cfg.marionette_port}", is_error=True)

        if name == "gecko_navigate":
            port = _marionette_port_for(cfg, args.get("app"))
            url = str(args.get("url", ""))

            def _do(c: MarionetteClient) -> dict[str, Any]:
                c.call("WebDriver:Navigate", {"url": url})
                cur = c.call("WebDriver:ExecuteScript", {"script": "return {url: location.href, title: document.title};", "args": []})
                return cur.get("value") if isinstance(cur, dict) else {"url": url}

            return _text_result(_marionette_call(port, _do))

        if name == "gecko_evaluate":
            port = _marionette_port_for(cfg, args.get("app"))
            script = str(args.get("script", ""))

            def _do(c: MarionetteClient) -> dict[str, Any]:
                res = c.call("WebDriver:ExecuteScript", {"script": script, "args": []})
                return {"value": res.get("value") if isinstance(res, dict) else res}

            return _text_result(_marionette_call(port, _do))

        if name == "gecko_click_selector":
            port = _marionette_port_for(cfg, args.get("app"))
            sel = str(args.get("selector", ""))

            def _do(c: MarionetteClient) -> dict[str, Any]:
                el = c.call("WebDriver:FindElement", {"using": "css selector", "value": sel})
                val = el.get("value") if isinstance(el, dict) else el
                eid = next(iter(val.values())) if isinstance(val, dict) else val
                c.call("WebDriver:ElementClick", {"id": eid})
                return {"clicked": sel}

            return _text_result(_marionette_call(port, _do))

        if name == "gecko_type_selector":
            port = _marionette_port_for(cfg, args.get("app"))
            sel = str(args.get("selector", ""))
            txt = str(args.get("text", ""))

            def _do(c: MarionetteClient) -> dict[str, Any]:
                el = c.call("WebDriver:FindElement", {"using": "css selector", "value": sel})
                val = el.get("value") if isinstance(el, dict) else el
                eid = next(iter(val.values())) if isinstance(val, dict) else val
                c.call("WebDriver:ElementClear", {"id": eid})
                c.call("WebDriver:ElementSendKeys", {"id": eid, "text": txt})
                return {"typed": len(txt), "selector": sel}

            return _text_result(_marionette_call(port, _do))

        if name == "gecko_screenshot":
            port = _marionette_port_for(cfg, args.get("app"))

            def _do(c: MarionetteClient) -> str:
                res = c.call("WebDriver:TakeScreenshot", {})
                return res.get("value", "") if isinstance(res, dict) else ""

            b64 = _marionette_call(port, _do)
            if not b64:
                return _text_result("Marionette TakeScreenshot returned empty data", is_error=True)
            return {
                "isError": False,
                "content": [
                    {"type": "image", "data": b64, "mimeType": "image/png"},
                    {"type": "text", "text": json.dumps({"marionette_port": port})},
                ],
                "structuredContent": {"marionette_port": port},
            }

        return _text_result(f"Unknown MCP tool {name!r}", is_error=True)
    except Exception as exc:
        return _text_result(f"{name} failed: {exc}", is_error=True)


# --------------------------------------------------------------------------- #
# HTTP MCP Handlers (`GET /mcp`, `POST /mcp`)
# --------------------------------------------------------------------------- #


def _resources_list() -> list[dict[str, str]]:
    return [
        {"uri": f"{APP_NAME}://status/summary", "name": "Virtual Display & Desktop Summary", "mimeType": "application/json"},
        {"uri": f"{APP_NAME}://windows/list", "name": "Open X11 Windows", "mimeType": "application/json"},
        {"uri": f"{APP_NAME}://apps/list", "name": "Registered Desktop Apps & CDP Readiness", "mimeType": "application/json"},
        {"uri": f"{APP_NAME}://docs/skill.md", "name": "Glasscage Desktop MCP Usage Guide", "mimeType": "text/markdown"},
    ]


def _read_resource(cfg: DesktopConfig, gate: Any, uri: str) -> dict[str, Any] | None:
    prefix = f"{APP_NAME}://"
    if not uri.startswith(prefix):
        return None
    sub = uri[len(prefix):]
    if sub == "status/summary":
        res = execute_tool(cfg, gate, "display_status", {})
        return {"contents": [{"uri": uri, "mimeType": "application/json", "text": res["content"][0]["text"]}]}
    if sub == "windows/list":
        res = execute_tool(cfg, gate, "display_windows", {})
        return {"contents": [{"uri": uri, "mimeType": "application/json", "text": res["content"][0]["text"]}]}
    if sub == "apps/list":
        res = execute_tool(cfg, gate, "desktop_apps_list", {})
        return {"contents": [{"uri": uri, "mimeType": "application/json", "text": res["content"][0]["text"]}]}
    if sub == "docs/skill.md":
        doc = (
            "# Glasscage Desktop MCP\n\n"
            "Drive the container virtual display (:99), start/stop desktop apps (`qoder-ide`, `trae-ide`, `openwork`, `t3-code`), "
            "record MP4 videos, and inspect/drive Electron app DOMs over authenticated CDP.\n\n"
            f"- MCP Streamable HTTP: `http://127.0.0.1:{gate.cfg.port}/mcp` (`Authorization: Bearer <token>`)\n"
            f"- Authenticated Electron CDP: `http://127.0.0.1:{gate.cfg.port}/cdp/<app>` (`Authorization: Bearer <token>`)\n"
        )
        return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": doc}]}
    return None


def handle_discovery_doc(handler: Any, path: str, gate: Any) -> None:
    """Serve unauthenticated plain-text/Markdown discovery docs (no secrets)."""
    port = gate.cfg.port
    if path == "/llms.txt":
        body = (
            f"# {APP_NAME} (Virtual Desktop MCP & Authenticated CDP)\n\n"
            f"- Streamable HTTP MCP: POST http://127.0.0.1:{port}/mcp (Authorization: Bearer <token>)\n"
            f"- Authenticated Electron CDP: http://127.0.0.1:{port}/cdp/<app> (Authorization: Bearer <token>)\n"
            "- Generate .mcp.json: `gcage display mcp`\n"
            "- Generate CDP snippet: `gcage display mcp --cdp <app>`\n"
            f"- Skill runbook: http://127.0.0.1:{port}/skill.md\n"
            "- Other Glasscage MCPs (separate auth & ports): `gcage gflow mcp` (Google Flow, :8008+)\n"
            "- Repo-wide agent index: `llms.txt`\n"
        )
        handler._send(200, body.encode("utf-8"), content_type="text/plain; charset=utf-8", cache="no-cache")
        return
    body = (
        f"# {APP_NAME} — Agent Runbook\n\n"
        "## Connect via Streamable HTTP MCP (`/mcp`)\n\n"
        "Run `gcage display mcp` to print a ready-to-paste `.mcp.json` snippet.\n\n"
        "## Drive Electron App DOMs Directly (`/cdp/<app>`)\n\n"
        "Run `gcage display mcp --cdp qoder-ide` (or `trae-ide`, `openwork`, `t3-code`).\n"
        "Every request requires `Authorization: Bearer <token>` from `gcage display token`.\n\n"
        "## Related Glasscage MCP & Discovery Surfaces\n\n"
        "- Google Flow MCP & OpenAI image API (`:8008+`): run `gcage gflow mcp` (separate bearer token via `gcage gflow key`).\n"
        "- Full repository index for agents: `llms.txt`.\n"
    )
    handler._send(200, body.encode("utf-8"), content_type="text/markdown; charset=utf-8", cache="no-cache")


def handle_mcp_discovery(handler: Any, cfg: DesktopConfig, gate: Any) -> None:
    handler._send_json(200, {
        "protocol": "mcp-streamable-http",
        "protocolVersion": PROTOCOL_VERSION,
        "serverInfo": {
            "name": APP_NAME,
            "title": "Glasscage Virtual Desktop MCP",
            "version": APP_VERSION,
        },
        "boundary_isolation": {
            "allowed_plane": "Virtual display X11 computer-use, desktop app lifecycle (allowlisted), MP4/PNG capture, and Electron CDP",
            "cli_only_plane": sorted(MCP_BOUNDARY_FORBIDDEN_TOOLS),
        },
        "cdp_proxy": {
            "pattern": f"http://127.0.0.1:{gate.cfg.port}/cdp/<app>",
            "apps": sorted(discover_desktop_apps(cfg).keys()),
        },
        "tools": published_tool_defs(),
        "resources": _resources_list(),
    })


def handle_mcp_jsonrpc(handler: Any, cfg: DesktopConfig, gate: Any, raw_body: bytes) -> None:
    try:
        req = json.loads(raw_body or b"{}")
    except ValueError:
        handler._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
        return

    method = str(req.get("method") or "")
    rpc_id = req.get("id")
    params = req.get("params") if isinstance(req.get("params"), dict) else {}

    if method.startswith("notifications/") and rpc_id is None:
        handler._send(202, b"", content_type="application/json")
        return

    def ok(result: Any) -> None:
        handler._send_json(200, {"jsonrpc": "2.0", "id": rpc_id, "result": result})

    def err(code: int, message: str) -> None:
        handler._send_json(200, {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": message}})

    if method == "initialize":
        client_ver = str(params.get("protocolVersion") or PROTOCOL_VERSION)
        ok({
            "protocolVersion": client_ver,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
                "prompts": {"listChanged": False},
            },
            "serverInfo": {"name": APP_NAME, "version": APP_VERSION},
            "instructions": (
                "Glasscage Virtual Desktop MCP Server (boundary-isolated screen, app lifecycle, "
                "MP4 capture, and Electron CDP). Use desktop_apps_list / desktop_app_control to manage "
                "apps (e.g. qoder-ide), display_screenshot + display_click/type/key to drive X11, "
                "display_record to record MP4 videos, and cdp_* tools (or /cdp/<app> directly) for DOM automation."
            ),
        })
        return
    if method == "ping":
        ok({})
        return
    if method == "tools/list":
        ok({"tools": published_tool_defs()})
        return
    if method == "tools/call":
        tname = str(params.get("name") or "").strip()
        if not tname:
            err(-32602, "Missing tool 'name' in tools/call params")
            return
        targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        ok(execute_tool(cfg, gate, tname, targs))
        return
    if method == "resources/list":
        ok({"resources": _resources_list()})
        return
    if method == "resources/read":
        uri = str(params.get("uri") or "")
        res = _read_resource(cfg, gate, uri)
        if res is None:
            err(-32602, f"Unknown resource URI {uri!r}")
            return
        ok(res)
        return
    if method == "prompts/list":
        ok({"prompts": [
            {
                "name": "drive-desktop-app-and-record",
                "description": "Start/focus a desktop app (e.g. qoder-ide), start display_record, interact via CDP or X11, and stop recording.",
            }
        ]})
        return
    err(-32601, f"Method {method!r} not found on MCP server")
