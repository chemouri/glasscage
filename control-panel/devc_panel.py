#!/usr/bin/env python3
"""Hardened, loopback-only, offline Control Panel for Glasscage.

Security architecture:
- Loopback-only (`127.0.0.1`), strict Host allowlist (DNS-rebinding proof).
- 256-bit CSPRNG one-time capability token exchanged via `GET /open?token=...` ->
  `302 /` with `HttpOnly; SameSite=Strict` HMAC-SHA3-256 session cookie.
- 256-bit per-session CSRF token (`X-Devc-CSRF`) + Origin / Sec-Fetch-Site checks.
- Optional native Post-Quantum Hybrid TLS 1.3 (`--tls`, X25519MLKEM768).
- Strict 100% offline CSP (`default-src 'none'`, zero external fonts/scripts/CDNs).
- Zero arbitrary shell execution: strictly allowlisted `devc` operations only.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import hmac
import html
import http.server
import json
import os
import pathlib
import queue
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Any

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from backend.actions import ActionDispatcher, ActionError, JobManager
from backend.collectors import SandboxCollector, load_brand_config
from backend.security import (
    CSRF_HEADER,
    MAX_BODY_BYTES,
    PQSessionSecrets,
    build_security_posture,
    check_host_header,
    check_same_origin,
    create_ephemeral_pq_tls_context,
    detect_openssl_pq_support,
    security_headers,
)

ASSETS_DIR = HERE / "assets"
MAX_SSE_CLIENTS = 8
DEFAULT_IDLE_TIMEOUT_S = 0.0  # 0 = stay open while terminal/user keeps it running


def _state_dir() -> pathlib.Path:
    base = pathlib.Path(os.environ.get("XDG_CACHE_HOME") or (pathlib.Path.home() / ".cache"))
    d = base / "devc-panel"
    d.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(d, 0o700)
    return d


def _instance_file(workspace: pathlib.Path) -> pathlib.Path:
    digest = hashlib.sha256(str(workspace.resolve()).encode("utf-8")).hexdigest()[:16]
    return _state_dir() / f"instance-{digest}.json"


def _pid_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _port_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.25):
            return True
    except OSError:
        return False


def read_running_instance(workspace: pathlib.Path) -> dict[str, Any] | None:
    path = _instance_file(workspace)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    pid = int(data.get("pid") or 0)
    port = int(data.get("port") or 0)
    if pid and port and _pid_alive(pid) and _port_listening(port):
        return data
    with contextlib.suppress(OSError):
        path.unlink()
    return None


def write_running_instance(workspace: pathlib.Path, info: dict[str, Any]) -> None:
    path = _instance_file(workspace)
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(info, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def _mint_fresh_open_url(existing: dict[str, Any]) -> str | None:
    """Ask a live detached panel instance to mint a fresh one-time /open token."""
    admin_tok = str(existing.get("admin_token") or "").strip()
    port = int(existing.get("port") or 0)
    if not admin_tok or not port:
        return None
    scheme = "https" if existing.get("tls") else "http"
    req = urllib.request.Request(
        f"{scheme}://127.0.0.1:{port}/__panel/mint-open",
        data=b"{}",
        method="POST",
        headers={
            "Host": f"127.0.0.1:{port}",
            "X-Devc-Admin": admin_tok,
            "Content-Type": "application/json",
        },
    )
    ctx: ssl.SSLContext | None = None
    if scheme == "https":
        ctx = ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(req, timeout=3.0, context=ctx) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            url = data.get("url")
            return str(url) if isinstance(url, str) and url else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def clear_running_instance(workspace: pathlib.Path, pid: int | None = None) -> None:
    path = _instance_file(workspace)
    if not path.is_file():
        return
    if pid is not None:
        try:
            cur = json.loads(path.read_text(encoding="utf-8"))
            if int(cur.get("pid") or 0) != pid:
                return
        except (OSError, ValueError):
            pass
    with contextlib.suppress(OSError):
        path.unlink()


class ControlPanelServer:
    """Loopback-authenticated, SSE-enabled Control Panel HTTP(S) server."""

    def __init__(
        self,
        workspace: pathlib.Path,
        *,
        port: int = 0,
        tls: bool = False,
        idle_timeout_s: float = DEFAULT_IDLE_TIMEOUT_S,
        assets_dir: pathlib.Path = ASSETS_DIR,
    ) -> None:
        self.workspace = workspace.resolve()
        self.port = int(port)
        self.tls = bool(tls)
        self.idle_timeout_s = max(0.0, float(idle_timeout_s))
        self.assets_dir = assets_dir
        self.secrets = PQSessionSecrets.generate()
        self._cap_lock = threading.Lock()
        self._cap_consumed = False
        self.admin_token = secrets.token_urlsafe(32)
        self.pq_info = detect_openssl_pq_support()
        self.collector = SandboxCollector(self.workspace)
        self._stop_event = threading.Event()
        self._sse_lock = threading.Lock()
        self._sse_queues: list[queue.Queue[str]] = []
        self._last_activity = time.monotonic()
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._serve_thread: threading.Thread | None = None
        self._idle_thread: threading.Thread | None = None
        self._tls_dir: pathlib.Path | None = None
        self.jobs = JobManager(
            self.workspace,
            on_event=self.broadcast_sse,
            on_state_change=self.collector.invalidate,
        )
        self.actions = ActionDispatcher(self.workspace, self.collector, self.jobs)

    @property
    def scheme(self) -> str:
        return "https" if self.tls else "http"

    @property
    def url_base(self) -> str:
        return f"{self.scheme}://127.0.0.1:{self.port}"

    def open_url(self) -> str:
        with self._cap_lock:
            qs = urllib.parse.urlencode({"token": self.secrets.capability_token})
        return f"{self.url_base}/open?{qs}"

    def consume_capability_token(self, provided: str | None) -> tuple[bool, str]:
        with self._cap_lock:
            if not self.secrets.verify_capability_token(provided):
                return False, "invalid_capability_token"
            if self._cap_consumed:
                return False, "capability_token_consumed"
            self._cap_consumed = True
            return True, "ok"

    def rotate_capability_token(self) -> str:
        new_tok = secrets.token_urlsafe(32)
        with self._cap_lock:
            self.secrets = PQSessionSecrets(
                capability_token=new_tok,
                session_secret=self.secrets.session_secret,
                session_cookie_value=self.secrets.session_cookie_value,
                csrf_token=self.secrets.csrf_token,
            )
            self._cap_consumed = False
        return self.open_url()

    def security_posture(self) -> dict[str, Any]:
        return build_security_posture(port=self.port, tls=self.tls, pq_info=self.pq_info)

    def touch(self) -> None:
        self._last_activity = time.monotonic()

    def register_sse(self) -> queue.Queue[str] | None:
        with self._sse_lock:
            if len(self._sse_queues) >= MAX_SSE_CLIENTS:
                return None
            q: queue.Queue[str] = queue.Queue(maxsize=64)
            self._sse_queues.append(q)
            return q

    def unregister_sse(self, q: queue.Queue[str]) -> None:
        with self._sse_lock:
            if q in self._sse_queues:
                self._sse_queues.remove(q)

    def broadcast_sse(self, event_name: str, data: dict[str, Any]) -> None:
        frame = f"event: {event_name}\ndata: {json.dumps(data)}\n\n"
        with self._sse_lock:
            for q in list(self._sse_queues):
                try:
                    q.put_nowait(frame)
                except queue.Full:
                    with contextlib.suppress(queue.Empty):
                        q.get_nowait()
                    with contextlib.suppress(queue.Full):
                        q.put_nowait(frame)

    def _idle_loop(self) -> None:
        if self.idle_timeout_s <= 0:
            return
        while not self._stop_event.wait(5.0):
            if (time.monotonic() - self._last_activity) >= self.idle_timeout_s:
                self.stop()
                return

    def start(self) -> None:
        panel = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 15.0

            def log_message(self, fmt: str, *args: Any) -> None:  # noqa: D401
                return

            def _send_sec_headers(self) -> None:
                for k, v in security_headers():
                    self.send_header(k, v)

            def _send_bytes(
                self,
                status: int,
                body: bytes,
                content_type: str,
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                if status in (400, 403, 405, 413):
                    self.close_connection = True
                try:
                    self.send_response(status)
                    self._send_sec_headers()
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(body)))
                    if self.close_connection:
                        self.send_header("Connection", "close")
                    for k, v in (extra_headers or {}).items():
                        self.send_header(k, v)
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                self._send_bytes(
                    status,
                    json.dumps(payload).encode("utf-8"),
                    "application/json; charset=utf-8",
                )

            def _read_json_body(self) -> dict[str, Any]:
                if self.headers.get("Transfer-Encoding"):
                    self.close_connection = True
                    raise ActionError(400, "Transfer-Encoding is not supported; send Content-Length")
                raw_len = self.headers.get("Content-Length")
                try:
                    length = int(raw_len or "0")
                except ValueError as exc:
                    self.close_connection = True
                    raise ActionError(400, "Invalid Content-Length") from exc
                if length < 0 or length > MAX_BODY_BYTES:
                    self.close_connection = True
                    raise ActionError(413, f"Request body exceeds {MAX_BODY_BYTES} bytes")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as exc:
                    raise ActionError(400, "Malformed JSON body") from exc
                if not isinstance(parsed, dict):
                    raise ActionError(400, "JSON body must be an object")
                return parsed

            def _reject_method(self) -> None:
                self._send_json(405, {"error": "method_not_allowed"})

            do_PUT = _reject_method
            do_PATCH = _reject_method
            do_DELETE = _reject_method
            do_OPTIONS = _reject_method

            def do_GET(self) -> None:
                panel.touch()
                if not check_host_header(self.headers.get("Host"), panel.port):
                    self._send_json(403, {"error": "untrusted_host"})
                    return
                parsed = urllib.parse.urlsplit(self.path)
                route = parsed.path
                qs = urllib.parse.parse_qs(parsed.query)

                if route == "/open":
                    provided = (qs.get("token") or [""])[0]
                    ok, reason = panel.consume_capability_token(provided)
                    if not ok:
                        self._send_json(403, {"error": reason})
                        return
                    cookie = panel.secrets.build_set_cookie(tls=panel.tls)
                    self._send_bytes(
                        302,
                        b"",
                        "text/plain; charset=utf-8",
                        {"Set-Cookie": cookie, "Location": "/"},
                    )
                    return

                if not panel.secrets.verify_session_cookie(self.headers.get("Cookie")):
                    self._send_json(403, {"error": "authentication_required"})
                    return

                try:
                    self._route_get(route)
                except ActionError as exc:
                    self._send_json(exc.status, {"error": exc.message})
                except Exception as exc:  # noqa: BLE001
                    self._send_json(500, {"error": f"internal_error: {exc}"})

            def _route_get(self, route: str) -> None:
                if route == "/":
                    idx = panel.assets_dir / "index.html"
                    if not idx.is_file():
                        raise ActionError(500, "index.html asset missing")
                    brand = load_brand_config(panel.workspace)
                    rendered = (
                        idx.read_text(encoding="utf-8")
                        .replace("{{CSRF_TOKEN}}", html.escape(panel.secrets.csrf_token, quote=True))
                        .replace("{{BRAND_NAME}}", html.escape(brand["name"], quote=True))
                        .replace("{{BRAND_CLI}}", html.escape(brand["cli"], quote=True))
                    )
                    self._send_bytes(200, rendered.encode("utf-8"), "text/html; charset=utf-8")
                    return
                if route == "/assets/logo.svg":
                    logo_p = panel.workspace / "assets" / "logo.svg"
                    if not logo_p.is_file():
                        logo_p = panel.assets_dir / "logo.svg"
                    if not logo_p.is_file():
                        raise ActionError(404, "logo.svg missing")
                    self._send_bytes(200, logo_p.read_bytes(), "image/svg+xml; charset=utf-8")
                    return
                if route == "/assets/favicon.svg":
                    fav_p = panel.workspace / "assets" / "favicon.svg"
                    if not fav_p.is_file():
                        fav_p = panel.assets_dir / "favicon.svg"
                    if not fav_p.is_file():
                        raise ActionError(404, "favicon.svg missing")
                    self._send_bytes(200, fav_p.read_bytes(), "image/svg+xml; charset=utf-8")
                    return
                if route == "/assets/app.css":
                    css_p = panel.assets_dir / "app.css"
                    if not css_p.is_file():
                        raise ActionError(404, "app.css missing")
                    self._send_bytes(200, css_p.read_bytes(), "text/css; charset=utf-8")
                    return
                if route == "/assets/app.js":
                    js_p = panel.assets_dir / "app.js"
                    if not js_p.is_file():
                        raise ActionError(404, "app.js missing")
                    self._send_bytes(200, js_p.read_bytes(), "application/javascript; charset=utf-8")
                    return

                if route == "/api/overview":
                    self._send_json(200, panel.collector.get_overview(panel.security_posture(), panel.jobs.list_jobs()))
                    return
                if route == "/api/vitals":
                    self._send_json(200, panel.collector.get_vitals())
                    return
                if route == "/api/services":
                    self._send_json(200, panel.collector.get_services())
                    return
                if route == "/api/tools/updates":
                    self._send_json(200, panel.collector.check_updates())
                    return
                if route == "/api/tools":
                    self._send_json(200, panel.collector.get_tools())
                    return
                if route == "/api/network":
                    self._send_json(200, panel.collector.get_network())
                    return
                if route == "/api/integrations":
                    self._send_json(200, panel.collector.get_integrations())
                    return
                if route == "/api/security":
                    self._send_json(200, panel.security_posture())
                    return
                if route == "/api/jobs":
                    self._send_json(200, {"jobs": panel.jobs.list_jobs()})
                    return
                if route.startswith("/api/jobs/"):
                    jid = route.removeprefix("/api/jobs/").strip("/")
                    rec = panel.jobs.get_job(jid)
                    if rec is None:
                        raise ActionError(404, "Job not found")
                    self._send_json(200, rec)
                    return
                if route == "/api/events":
                    self._serve_sse()
                    return

                raise ActionError(404, "not found")

            def _serve_sse(self) -> None:
                q = panel.register_sse()
                if q is None:
                    self._send_json(503, {"error": "too_many_sse_clients"})
                    return
                with contextlib.suppress(OSError):
                    self.connection.settimeout(None)
                try:
                    self.send_response(200)
                    self._send_sec_headers()
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()
                    hello = f'event: connected\ndata: {json.dumps({"ts": int(time.time())})}\n\n'
                    self.wfile.write(hello.encode("utf-8"))
                    self.wfile.flush()
                    while not panel._stop_event.is_set():
                        try:
                            frame = q.get(timeout=5.0)
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                            continue
                        panel.touch()
                        self.wfile.write(frame.encode("utf-8"))
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    panel.unregister_sse(q)
                    # An event stream has no length, so keep-alive would leave
                    # the browser waiting on a socket that sends nothing more;
                    # closing it lets EventSource reconnect and resync.
                    self.close_connection = True

            def do_POST(self) -> None:
                panel.touch()
                if not check_host_header(self.headers.get("Host"), panel.port):
                    self._send_json(403, {"error": "untrusted_host"})
                    return
                route = urllib.parse.urlsplit(self.path).path
                if route == "/__panel/mint-open":
                    provided_admin = (self.headers.get("X-Devc-Admin") or "").strip()
                    if not provided_admin or not hmac.compare_digest(provided_admin, panel.admin_token):
                        self._send_json(403, {"error": "forbidden"})
                        return
                    self._send_json(200, {"url": panel.rotate_capability_token()})
                    return
                if not panel.secrets.verify_session_cookie(self.headers.get("Cookie")):
                    self._send_json(403, {"error": "authentication_required"})
                    return
                if not panel.secrets.verify_csrf(self.headers.get(CSRF_HEADER)):
                    self._send_json(403, {"error": "csrf_mismatch"})
                    return
                if not check_same_origin(self.headers, tls=panel.tls):
                    self._send_json(403, {"error": "cross_origin_rejected"})
                    return

                try:
                    body = self._read_json_body()
                    if route == "/api/services/control":
                        self._send_json(200, panel.actions.control_service(body))
                        return
                    if route == "/api/vpn/control":
                        self._send_json(200, panel.actions.control_vpn(body))
                        return
                    if route == "/api/egress/mode":
                        res = panel.actions.set_egress_mode(body)
                        panel.broadcast_sse("state_changed", {"reason": "egress_mode", "ts": int(time.time())})
                        self._send_json(200, res)
                        return
                    if route == "/api/egress/test":
                        self._send_json(200, panel.actions.test_egress_domain(body))
                        return
                    if route == "/api/tools/update":
                        self._send_json(200, panel.actions.update_tool(body))
                        return
                    if route == "/api/tools/set":
                        res = panel.actions.set_tool(body)
                        panel.broadcast_sse("state_changed", {"reason": "tools_set", "ts": int(time.time())})
                        self._send_json(200, res)
                        return
                    if route == "/api/profile/apply":
                        res = panel.actions.apply_profile(body)
                        panel.broadcast_sse("state_changed", {"reason": "profile_apply", "ts": int(time.time())})
                        self._send_json(200, res)
                        return
                    if route == "/api/links/update":
                        res = panel.actions.update_link(body)
                        panel.broadcast_sse("state_changed", {"reason": "links_update", "ts": int(time.time())})
                        self._send_json(200, res)
                        return
                    if route == "/api/forward/control":
                        res = panel.actions.control_forward(body)
                        panel.broadcast_sse("state_changed", {"reason": "forward_control", "ts": int(time.time())})
                        self._send_json(200, res)
                        return
                    if route == "/api/lifecycle":
                        self._send_json(200, panel.actions.run_lifecycle(body))
                        return
                    if route == "/api/sentinel/open-url":
                        self._send_json(200, panel.actions.get_sentinel_open_url())
                        return
                    if route == "/api/desktop/open-url":
                        self._send_json(200, panel.actions.get_desktop_open_url())
                        return
                    if route == "/api/security-tools/control":
                        self._send_json(200, panel.actions.control_security_tool(body))
                        return
                    if route == "/api/security-router/open-url":
                        self._send_json(200, panel.actions.get_security_router_open_url())
                        return
                    if route == "/api/refresh":
                        panel.collector.invalidate()
                        self._send_json(200, {"ok": True})
                        return
                    raise ActionError(404, "unknown endpoint")
                except ActionError as exc:
                    self._send_json(exc.status, {"error": exc.message})
                except Exception as exc:  # noqa: BLE001
                    self._send_json(500, {"error": f"internal_error: {exc}"})

        class _Server(http.server.ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

            def handle_error(self, request: Any, client_address: Any) -> None:
                """Suppress noisy TLS UNEXPECTED_EOF / BrokenPipeError tracebacks from the console."""
                _, exc, _ = sys.exc_info()
                if isinstance(exc, (ssl.SSLError, ConnectionResetError, BrokenPipeError)):
                    return
                # Allow standard socketserver logging for genuinely unexpected HTTP internal errors
                super().handle_error(request, client_address)

        httpd = _Server(("127.0.0.1", self.port), _Handler)
        self.port = int(httpd.server_address[1])
        if self.tls:
            ctx, tls_dir = create_ephemeral_pq_tls_context()
            self._tls_dir = tls_dir
            httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        self._httpd = httpd
        self._stop_event.clear()
        self.touch()
        self._serve_thread = threading.Thread(
            target=self._httpd.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True
        )
        self._serve_thread.start()
        if self.idle_timeout_s > 0:
            self._idle_thread = threading.Thread(target=self._idle_loop, daemon=True)
            self._idle_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._httpd is not None:
            httpd = self._httpd
            self._httpd = None
            with contextlib.suppress(OSError):
                httpd.shutdown()
            with contextlib.suppress(OSError):
                httpd.server_close()
        if self._tls_dir is not None:
            with contextlib.suppress(OSError):
                shutil.rmtree(self._tls_dir, ignore_errors=True)
            self._tls_dir = None

    def wait_until_stopped(self) -> None:
        while not self._stop_event.wait(0.25):
            pass


def _has_gui_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or sys.platform in ("darwin", "win32"))


def _open_browser_async(url: str) -> None:
    def _go() -> None:
        with contextlib.suppress(Exception):
            if sys.platform.startswith("linux") and shutil.which("xdg-open"):
                subprocess.Popen(
                    ["xdg-open", url],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            else:
                webbrowser.open(url)
    threading.Thread(target=_go, daemon=True).start()


def _spawn_detached(argv: list[str], cwd: pathlib.Path) -> tuple[int, str]:
    cmd = [sys.executable, str(pathlib.Path(__file__).resolve()), *argv, "--_detached-child"]
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        close_fds=True,
        start_new_session=True,
    )
    assert proc.stdout is not None
    box: list[str] = []

    def _rd() -> None:
        with contextlib.suppress(OSError, ValueError):
            box.append(proc.stdout.readline().strip())

    t = threading.Thread(target=_rd, daemon=True)
    t.start()
    t.join(timeout=8.0)
    with contextlib.suppress(OSError):
        proc.stdout.close()
    line = box[0] if box else ""
    if not line:
        with contextlib.suppress(OSError):
            proc.terminate()
        return 1, ""
    return 0, line


def _print_banner(info: dict[str, Any], *, detached: bool = False) -> None:
    brand = info.get("brand") or {}
    bname = brand.get("name") or "Glasscage"
    bcli = brand.get("cli") or "glasscage"
    tls_label = "TLS 1.3 · X25519MLKEM768 (PQ Hybrid)" if info.get("tls") else "Loopback 127.0.0.1 · 256-bit Session/CSRF"
    lines = [
        "",
        f"  {bname} Control Panel  [{info.get('workspace_name')}]",
        "  ──────────────────────────────────────────────────────────",
        f"  Open URL   : {info.get('url')}",
        f"  Security   : {tls_label}",
        "  Offline    : 100% local assets (strict CSP, zero external requests)",
        f"  PID / Port : {info.get('pid')} / 127.0.0.1:{info.get('port')}",
        (f"  Mode       : Background daemon (`{bcli} panel stop` to stop)" if detached else "  Control    : Press Ctrl+C to stop"),
        "",
    ]
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    for line in lines:
        try:
            line.encode(enc)
            print(line, flush=True)
        except UnicodeEncodeError:
            print(line.replace("─", "-").replace("·", "-").encode(enc, errors="replace").decode(enc, errors="replace"), flush=True)


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="devc panel",
        description="Hardened, offline loopback Control Panel for ai-devcontainer-sandbox.",
    )
    ap.add_argument("action", nargs="?", default="start", choices=["start", "open", "status", "url", "stop"])
    ap.add_argument("--workspace", default=None, help="Sandbox workspace directory (default: repo root)")
    ap.add_argument("--port", type=int, default=0, help="Loopback TCP port (default: 0 ephemeral)")
    ap.add_argument("--tls", action="store_true", help="Serve HTTPS with TLS 1.3 + X25519MLKEM768 PQ hybrid KEM")
    ap.add_argument("--no-browser", action="store_true", help="Do not auto-open the web browser")
    ap.add_argument("--detach", action="store_true", help="Run in background and return immediately")
    ap.add_argument("--idle-timeout", type=float, default=DEFAULT_IDLE_TIMEOUT_S, help="Auto-exit idle TTL (seconds)")
    ap.add_argument("--json", dest="as_json", action="store_true", help="Print machine-readable JSON")
    ap.add_argument("--_detached-child", action="store_true", help=argparse.SUPPRESS)
    return ap


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            with contextlib.suppress(OSError, ValueError):
                stream.reconfigure(encoding="utf-8", errors="replace")
    args = _build_parser().parse_args(argv)
    workspace = pathlib.Path(args.workspace or HERE.parent).resolve()

    if args.action == "status":
        running = read_running_instance(workspace)
        safe_running = {k: v for k, v in running.items() if k != "admin_token"} if running else None
        if args.as_json:
            print(json.dumps({"running": bool(safe_running), "instance": safe_running}))
            return 0 if safe_running else 1
        if safe_running:
            print(f"[panel] running (pid {safe_running['pid']}, port {safe_running['port']}, tls={safe_running.get('tls', False)})")
            print(f"[panel] url: {safe_running['url']}")
            return 0
        print("[panel] not running (start with `devc` or `devc panel`)")
        return 1

    if args.action == "url":
        running = read_running_instance(workspace)
        if not running:
            sys.stderr.write("[panel] not running — start it with `devc panel`\n")
            return 1
        fresh_url = _mint_fresh_open_url(running)
        if fresh_url:
            write_running_instance(workspace, {**running, "url": fresh_url})
            print(fresh_url)
            return 0
        print(running["url"])
        return 0

    if args.action == "stop":
        running = read_running_instance(workspace)
        if not running:
            print("[panel] not running")
            return 0
        pid = int(running["pid"])
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
        clear_running_instance(workspace, pid=pid)
        print(f"[panel] stopped (pid {pid})")
        return 0

    # `start` or `open`: reuse an existing live instance if compatible
    existing = read_running_instance(workspace)
    if existing and not args._detached_child and (args.port == 0 or existing.get("port") == args.port) and bool(existing.get("tls", False)) == bool(args.tls):
        reused_info = {k: v for k, v in existing.items() if k != "admin_token"}
        fresh_url = _mint_fresh_open_url(existing)
        if fresh_url:
            reused_info["url"] = fresh_url
            write_running_instance(workspace, {**existing, "url": fresh_url})
        if not args.no_browser and _has_gui_display():
            _open_browser_async(reused_info["url"])
        if args.as_json:
            print(json.dumps({**reused_info, "reused": True}))
        else:
            _print_banner(reused_info, detached=True)
        return 0

    if (args.detach or args.action == "open") and not args._detached_child:
        child_argv = ["start", "--workspace", str(workspace), "--port", str(args.port), "--idle-timeout", str(args.idle_timeout)]
        if args.tls:
            child_argv.append("--tls")
        if args.no_browser:
            child_argv.append("--no-browser")
        rc, line = _spawn_detached(child_argv, workspace)
        if rc != 0 or not line:
            sys.stderr.write("[panel] failed to start background server\n")
            return 1
        info = json.loads(line)
        if args.as_json:
            print(json.dumps(info))
        else:
            _print_banner(info, detached=True)
        return 0

    server = ControlPanelServer(
        workspace,
        port=args.port,
        tls=args.tls,
        idle_timeout_s=args.idle_timeout,
    )
    server.start()
    url = server.open_url()
    info = {
        "pid": os.getpid(),
        "port": server.port,
        "tls": server.tls,
        "url": url,
        "brand": load_brand_config(workspace),
        "workspace_name": workspace.name,
        "workspace": str(workspace),
        "security": server.security_posture(),
    }
    write_running_instance(workspace, {**info, "admin_token": server.admin_token})

    def _sig_stop(_signum: int, _frame: Any) -> None:
        server.stop()

    signal.signal(signal.SIGTERM, _sig_stop)
    signal.signal(signal.SIGINT, _sig_stop)

    should_open = (not args.no_browser) and _has_gui_display()
    if args._detached_child:
        print(json.dumps(info), flush=True)
        if should_open:
            _open_browser_async(url)
        with contextlib.suppress(OSError):
            devnull = os.open(os.devnull, os.O_RDWR)
            for fd in (0, 1, 2):
                os.dup2(devnull, fd)
            if devnull > 2:
                os.close(devnull)
        try:
            server.wait_until_stopped()
        finally:
            clear_running_instance(workspace, pid=os.getpid())
            server.stop()
        return 0

    if should_open:
        _open_browser_async(url)

    if args.as_json:
        print(json.dumps(info), flush=True)
    else:
        _print_banner(info, detached=False)

    try:
        server.wait_until_stopped()
    except KeyboardInterrupt:
        pass
    finally:
        clear_running_instance(workspace, pid=os.getpid())
        server.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
