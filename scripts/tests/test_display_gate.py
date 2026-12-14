"""Access-control and resize-ownership tests for the noVNC gateway.

The desktop used to be a websockify static server with no credential and no
concept of a single resize owner: `curl http://127.0.0.1:7900/vnc.html` returned
the client, `/websockify` answered 101, and every browser window sent its own
SetDesktopSize, which made the XRandR desktop and its apps (Qoder, Trae, ...)
resize back and forth forever.

These tests pin the replacement contract:

* nothing - not even a static asset - is served without the capability cookie,
  and the token never appears in a response body or a redirect target;
* the WebSocket needs the cookie, a same-origin `Origin` and a signed per-tab
  client id;
* exactly one connection owns input and remote resize, decided per RFB message
  so a live takeover takes effect without a reconnect;
* viewers have KeyEvent/PointerEvent/ClientCutText/SetDesktopSize dropped
  server side, and a controller's resize bursts are coalesced.

A fake RFB server records exactly which bytes reach the VNC socket, so the
assertions are about real protocol traffic, not about what the client claims.
"""

import importlib.util
import json
import os
import pathlib
import socket
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
GATE_PATH = ROOT / "virtual-desktop" / "bin" / "novnc-gate.py"
TOKEN = "0123456789abcdef0123456789abcdef"
KEY = "ab" * 32

SERVER_INIT = struct.pack("!HH", 800, 600) + b"\x00" * 16 + struct.pack("!I", 4) + b"test"
HANDSHAKE = b"RFB 003.008\n" + bytes([1, 1]) + struct.pack("!I", 0) + SERVER_INIT


def load_gate_module():
    spec = importlib.util.spec_from_file_location("novnc_gate", GATE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = load_gate_module()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FakeVnc(threading.Thread):
    """Minimal RFB 3.8 server that records what the gateway forwards."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.received = bytearray()
        self.lock = threading.Lock()
        self.listener = socket.socket()
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.port = self.listener.getsockname()[1]
        self.connection: socket.socket | None = None

    def run(self) -> None:
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            self.connection = conn
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        try:
            conn.sendall(HANDSHAKE)
            while True:
                data = conn.recv(65536)
                if not data:
                    return
                with self.lock:
                    self.received += data
        except OSError:
            return

    def stop(self) -> None:
        try:
            self.listener.close()
        except OSError:
            pass
        if self.connection:
            try:
                self.connection.close()
            except OSError:
                pass

    def traffic_after(self, offset: int) -> bytes:
        with self.lock:
            return bytes(self.received[offset:])

    def marker(self) -> int:
        with self.lock:
            return len(self.received)


class Harness:
    """Runs the gateway against a fake VNC server on a throwaway web root."""

    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.web = root / "novnc"
        (self.web / "app").mkdir(parents=True)
        (self.web / "index.html").write_text("<html>index</html>", encoding="utf-8")
        (self.web / "vnc.html").write_text("<html>vnc</html>", encoding="utf-8")
        (self.web / "app" / "ui.js").write_text("export default {}", encoding="utf-8")
        self.token_file = root / "token"
        self.token_file.write_text(TOKEN, encoding="utf-8")
        self.token_file.chmod(0o600)
        self.key_file = root / "gate.key"
        self.key_file.write_text(KEY, encoding="utf-8")
        self.key_file.chmod(0o600)
        self.vnc = FakeVnc()
        self.vnc.start()
        self.port = free_port()
        cfg = gate.GateConfig()
        cfg.port = self.port
        cfg.bind = "127.0.0.1"
        cfg.web_root = self.web
        cfg.asset_roots = [self.web]
        cfg.upstream = f"tcp:127.0.0.1:{self.vnc.port}"
        cfg.token_file = self.token_file
        cfg.key_file = self.key_file
        cfg.allowed_hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        cfg.resize_interval = 0.3
        self.gate = gate.Gate(cfg)
        handler = type("TestHandler", (gate.GateHandler,), {"gate": self.gate})
        self.httpd = gate.GateServer(("127.0.0.1", self.port), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.vnc.stop()
        self.tmp.cleanup()

    # -- HTTP helpers ------------------------------------------------------- #
    def request(self, path: str, *, cookie: str | None = None, headers: dict | None = None,
                method: str = "GET", body: bytes | None = None):
        req = urllib.request.Request(self.base + path, method=method, data=body)
        if cookie:
            req.add_header("Cookie", cookie)
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        opener = urllib.request.build_opener(NoRedirect)
        try:
            with opener.open(req, timeout=5) as res:
                return res.status, dict(res.headers), res.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def login(self, role: str | None = None):
        query = f"/open?token={TOKEN}" + (f"&role={role}" if role else "")
        status, headers, _ = self.request(query)
        assert status == 302, status
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        location = headers["Location"]
        params = dict(
            part.split("=", 1) for part in location.split("?", 1)[1].split("&")
        )
        from urllib.parse import unquote_plus
        params = {k: unquote_plus(v) for k, v in params.items()}
        return cookie, params["vd_sid"], location, params

    def session(self, cookie: str, sid: str):
        status, _, body = self.request(f"/session?vd_sid={sid}", cookie=cookie)
        assert status == 200, (status, body)
        return json.loads(body)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: A003
        return None


def ws_handshake(port: int, path: str, cookie: str, origin: str) -> socket.socket:
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    key = "dGhlIHNhbXBsZSBub25jZQ=="
    request = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n"
        f"Sec-WebSocket-Protocol: binary\r\n"
        f"Cookie: {cookie}\r\n"
        f"Origin: {origin}\r\n\r\n"
    )
    sock.sendall(request.encode())
    head = b""
    while b"\r\n\r\n" not in head:
        block = sock.recv(1)
        if not block:
            raise ConnectionError("handshake closed")
        head += block
    if b"101" not in head.split(b"\r\n", 1)[0]:
        sock.close()
        raise ConnectionError(head.decode(errors="replace"))
    return sock


def ws_send(sock: socket.socket, payload: bytes, opcode: int = 0x2) -> None:
    mask = os.urandom(4)
    length = len(payload)
    if length < 126:
        header = struct.pack("!BB", 0x80 | opcode, 0x80 | length)
    elif length < 65536:
        header = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, length)
    else:
        header = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, length)
    masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
    sock.sendall(header + mask + masked)


def ws_read(sock: socket.socket) -> tuple[int, bytes]:
    def read_exact(size: int) -> bytes:
        buf = b""
        while len(buf) < size:
            block = sock.recv(size - len(buf))
            if not block:
                raise ConnectionError("eof")
            buf += block
        return buf

    header = read_exact(2)
    opcode = header[0] & 0x0F
    length = header[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", read_exact(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", read_exact(8))[0]
    return opcode, read_exact(length)


def await_handshake(sock: socket.socket) -> None:
    """Block until the gateway forwarded the framed ServerInit to this client."""
    received = b""
    deadline = time.time() + 5
    while len(received) < len(HANDSHAKE) and time.time() < deadline:
        opcode, payload = ws_read(sock)
        if opcode == 0x2:
            received += payload
    assert received.endswith(SERVER_INIT), received


class GatewayFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h = Harness()

    def setUp(self):
        # Each test starts with no control owner, as after a fresh display start.
        self.h.gate.lease = gate.Lease()

    @classmethod
    def tearDownClass(cls):
        cls.h.close()


class AuthTests(GatewayFixture):
    def test_static_client_page_requires_auth(self):
        status, headers, body = self.h.request("/vnc.html")
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", headers)
        self.assertNotIn(TOKEN.encode(), body)
        self.assertIn(b"Authentication required", body)

    def test_index_requires_auth(self):
        status, _, _ = self.h.request("/")
        self.assertEqual(status, 401)

    def test_static_asset_requires_auth(self):
        status, _, _ = self.h.request("/app/ui.js")
        self.assertEqual(status, 401)

    def test_open_rejects_wrong_token(self):
        status, headers, body = self.h.request("/open?token=deadbeefdeadbeef")
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", headers)
        self.assertNotIn(b"deadbeef", body)

    def test_open_rejects_missing_token(self):
        status, _, _ = self.h.request("/open")
        self.assertEqual(status, 401)

    def test_open_issues_httponly_session_cookie(self):
        cookie, sid, location, params = self.h.login()
        self.assertIn("HttpOnly", self.h.request("/open?token=" + TOKEN)[1]["Set-Cookie"])
        self.assertIn("SameSite=Strict", self.h.request("/open?token=" + TOKEN)[1]["Set-Cookie"])
        self.assertNotIn(TOKEN, location)
        self.assertTrue(params["autoconnect"])
        self.assertEqual(params["view_only"], "false")
        self.assertEqual(params["path"], f"websockify/{sid}")
        self.assertTrue(sid.count(".") == 2)

    def test_view_only_link_is_scoped_to_a_viewer_sid(self):
        cookie, sid, _, params = self.h.login("view")
        self.assertEqual(params["view_only"], "true")
        self.assertEqual(params["resize"], "scale")
        sess = self.h.session(cookie, sid)
        self.assertEqual(sess["role"], "viewer")
        self.assertFalse(sess["can_control"])

    def test_view_only_link_cannot_escalate_to_controller(self):
        cookie, sid, _, _ = self.h.login("view")
        sess = self.h.session(cookie, sid)
        origin = f"http://127.0.0.1:{self.h.port}"
        status, _, _ = self.h.request(
            "/control", method="POST", cookie=cookie,
            headers={"Content-Type": "application/json", "Origin": origin, "Sec-Fetch-Site": "same-origin"},
            body=json.dumps({"sid": sid, "action": "take", "csrf": sess["csrf"]}).encode(),
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.h.session(cookie, sid)["role"], "viewer")
        # Navigating to bare /vnc.html with a view-only cookie must also stay view-only.
        status, headers, _ = self.h.request("/vnc.html", cookie=cookie)
        self.assertEqual(status, 302)
        self.assertIn("view_only=true", headers["Location"])
        minted_sid = dict(
            part.split("=", 1) for part in headers["Location"].split("?", 1)[1].split("&")
        )["vd_sid"]
        from urllib.parse import unquote_plus
        self.assertEqual(gate.Auth.sid_role(unquote_plus(minted_sid)), "v")

    def test_session_requires_cookie_and_signed_id(self):
        cookie, sid, _, _ = self.h.login()
        status, _, _ = self.h.request(f"/session?vd_sid={sid}")
        self.assertEqual(status, 401)
        status, _, _ = self.h.request("/session?vd_sid=aaaa.bbbb.cccc", cookie=cookie)
        self.assertEqual(status, 400)

    def test_tampered_cookie_rejected(self):
        cookie, sid, _, _ = self.h.login()
        name, value = cookie.split("=", 1)
        parts = value.split(".")
        parts[1] = str(int(parts[1]) + 10)
        status, _, _ = self.h.request("/vnc.html", cookie=f"{name}=" + ".".join(parts))
        self.assertEqual(status, 401)

    def test_dns_rebinding_host_header_rejected(self):
        cookie, _, _, _ = self.h.login()
        status, _, body = self.h.request("/vnc.html", cookie=cookie, headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        self.assertNotIn(b"vnc", body)

    def test_vnc_html_without_sid_redirects_with_signed_id(self):
        cookie, _, _, _ = self.h.login()
        status, headers, _ = self.h.request("/vnc.html?autoconnect=true", cookie=cookie)
        self.assertEqual(status, 302)
        self.assertIn("vd_sid=", headers["Location"])
        status, _, body = self.h.request(headers["Location"], cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(body, b"<html>vnc</html>")

    def test_static_assets_are_not_cached(self):
        cookie, _, _, _ = self.h.login()
        status, headers, body = self.h.request("/app/ui.js", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-cache")
        self.assertIn("nosniff", headers["X-Content-Type-Options"])
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])

    def test_path_traversal_is_blocked(self):
        cookie, _, _, _ = self.h.login()
        for path in ("/../etc/passwd", "/..%2f..%2fetc%2fpasswd", "/app/../../token"):
            status, _, _ = self.h.request(path, cookie=cookie)
            self.assertIn(status, (400, 404), path)

    def test_healthz_is_liveness_only(self):
        status, _, body = self.h.request("/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True})

    def test_token_bruteforce_is_rate_limited(self):
        self.h.gate.limiter = gate.AttemptLimiter(max_failures=3, window=60, lockout=60)
        try:
            statuses = [self.h.request("/open?token=" + "f" * 32)[0] for _ in range(3)]
            self.assertEqual(statuses, [401, 401, 401])
            status, _, _ = self.h.request("/open?token=" + TOKEN)
            self.assertEqual(status, 429)
            # A valid token does not bypass the lockout either.
            status, _, _ = self.h.request("/open?token=" + "f" * 32)
            self.assertEqual(status, 429)
        finally:
            self.h.gate.limiter = gate.AttemptLimiter()


class WebSocketAuthTests(GatewayFixture):
    def test_ws_without_cookie_rejected(self):
        with self.assertRaises(ConnectionError):
            ws_handshake(self.h.port, "/websockify", "", f"http://127.0.0.1:{self.h.port}")

    def test_ws_without_origin_rejected(self):
        cookie, sid, _, _ = self.h.login()
        with self.assertRaises(ConnectionError):
            ws_handshake(self.h.port, f"/websockify/{sid}", cookie, "")

    def test_ws_with_foreign_origin_rejected(self):
        cookie, sid, _, _ = self.h.login()
        with self.assertRaises(ConnectionError):
            ws_handshake(self.h.port, f"/websockify/{sid}", cookie, "http://evil.example")

    def test_ws_without_signed_sid_rejected(self):
        cookie, _, _, _ = self.h.login()
        with self.assertRaises(ConnectionError):
            ws_handshake(self.h.port, "/websockify", cookie, f"http://127.0.0.1:{self.h.port}")

    def test_ws_with_forged_sid_rejected(self):
        cookie, sid, _, _ = self.h.login()
        forged = sid.rsplit(".", 1)[0] + ".v.00"
        with self.assertRaises(ConnectionError):
            ws_handshake(self.h.port, f"/websockify/{forged}", cookie, f"http://127.0.0.1:{self.h.port}")


class WebSocketRoleTests(GatewayFixture):
    def _open(self, sid: str, cookie: str) -> socket.socket:
        sock = ws_handshake(self.h.port, f"/websockify/{sid}", cookie,
                            f"http://127.0.0.1:{self.h.port}")
        await_handshake(sock)
        return sock

    def test_viewer_input_is_dropped_server_side(self):
        cookie, sid, _, _ = self.h.login("view")
        sock = self._open(sid, cookie)
        try:
            pixel_format = bytes([0]) + b"\x00" * 19
            encodings = bytes([2, 0, 0, 1]) + struct.pack("!i", 0)
            fbur = bytes([3, 0]) + struct.pack("!HHHH", 0, 0, 800, 600)
            key = bytes([4, 1]) + b"\x00\x00" + struct.pack("!I", 0x41)
            pointer = bytes([5, 1]) + struct.pack("!HH", 10, 20)
            clipboard = bytes([6, 0, 0, 0]) + struct.pack("!I", 3) + b"abc"
            resize = bytes([251, 0]) + struct.pack("!HH", 1024, 768) + bytes([1, 0]) + \
                struct.pack("!IHHHHI", 0, 0, 0, 1024, 768, 0)
            qemu = bytes([255, 0]) + struct.pack("!H", 1) + struct.pack("!I", 0x41) + struct.pack("!I", 0x10)
            fence = bytes([248, 0, 0, 0]) + struct.pack("!I", 1) + bytes([2]) + b"hi"

            marker = self.h.vnc.marker()
            for message in (pixel_format, encodings, fbur, key, pointer, clipboard, resize, qemu, fence):
                ws_send(sock, message)
                time.sleep(0.05)
            time.sleep(0.4)
            forwarded = self.h.vnc.traffic_after(marker)
        finally:
            sock.close()

        self.assertEqual(forwarded, pixel_format + encodings + fbur + fence)
        for banned in (key, pointer, clipboard, resize, qemu):
            self.assertNotIn(banned, forwarded)

    def test_controller_can_send_input(self):
        cookie, sid, _, _ = self.h.login()
        self.assertEqual(self.h.session(cookie, sid)["role"], "controller")
        sock = self._open(sid, cookie)
        try:
            key = bytes([4, 1]) + b"\x00\x00" + struct.pack("!I", 0x41)
            pointer = bytes([5, 1]) + struct.pack("!HH", 10, 20)
            marker = self.h.vnc.marker()
            ws_send(sock, key)
            ws_send(sock, pointer)
            time.sleep(0.4)
            forwarded = self.h.vnc.traffic_after(marker)
        finally:
            sock.close()
        self.assertEqual(forwarded, key + pointer)

    def test_controller_resize_burst_is_coalesced(self):
        cookie, sid, _, _ = self.h.login()
        sock = self._open(sid, cookie)

        def resize(width: int, height: int) -> bytes:
            return bytes([251, 0]) + struct.pack("!HH", width, height) + bytes([1, 0]) + \
                struct.pack("!IHHHHI", 0, 0, 0, width, height, 0)

        first, second = resize(1024, 768), resize(1600, 900)
        try:
            marker = self.h.vnc.marker()
            ws_send(sock, first)
            ws_send(sock, second)
            time.sleep(0.55)
            forwarded = self.h.vnc.traffic_after(marker)
        finally:
            sock.close()
        self.assertEqual(forwarded, first + second)

    def test_split_messages_are_reassembled(self):
        cookie, sid, _, _ = self.h.login("view")
        sock = self._open(sid, cookie)
        fbur = bytes([3, 0]) + struct.pack("!HHHH", 0, 0, 800, 600)
        key = bytes([4, 1]) + b"\x00\x00" + struct.pack("!I", 0x41)
        try:
            marker = self.h.vnc.marker()
            ws_send(sock, fbur[:4])
            ws_send(sock, fbur[4:])
            ws_send(sock, key[:3])
            ws_send(sock, key[3:])
            time.sleep(0.4)
            forwarded = self.h.vnc.traffic_after(marker)
        finally:
            sock.close()
        self.assertEqual(forwarded, fbur)

    def test_takeover_moves_control_to_a_live_viewer(self):
        owner_cookie, owner_sid, _, _ = self.h.login()
        viewer_cookie, viewer_sid, _, _ = self.h.login()
        self.assertEqual(self.h.session(owner_cookie, owner_sid)["role"], "controller")
        self.assertEqual(self.h.session(viewer_cookie, viewer_sid)["role"], "viewer")

        viewer_sock = self._open(viewer_sid, viewer_cookie)
        key = bytes([4, 1]) + b"\x00\x00" + struct.pack("!I", 0x42)
        try:
            marker = self.h.vnc.marker()
            ws_send(viewer_sock, key)
            time.sleep(0.3)
            self.assertEqual(self.h.vnc.traffic_after(marker), b"")

            csrf = self.h.session(viewer_cookie, viewer_sid)["csrf"]
            status, _, body = self.h.request(
                "/control", method="POST", cookie=viewer_cookie,
                headers={"Content-Type": "application/json",
                         "Origin": f"http://127.0.0.1:{self.h.port}",
                         "Sec-Fetch-Site": "same-origin"},
                body=json.dumps({"sid": viewer_sid, "action": "take", "csrf": csrf}).encode(),
            )
            self.assertEqual(status, 200, body)
            self.assertEqual(json.loads(body)["role"], "controller")
            self.assertEqual(self.h.session(owner_cookie, owner_sid)["role"], "viewer")

            marker = self.h.vnc.marker()
            ws_send(viewer_sock, key)
            time.sleep(0.4)
            self.assertEqual(self.h.vnc.traffic_after(marker), key)
        finally:
            viewer_sock.close()

    def test_http_only_open_never_steals_control(self):
        """A curl/prefetch of /open must not demote the live window."""
        owner_cookie, owner_sid, _, _ = self.h.login()
        sock = self._open(owner_sid, owner_cookie)
        try:
            self.assertEqual(self.h.session(owner_cookie, owner_sid)["role"], "controller")
            # A second browser context that only follows the token redirect.
            viewer_cookie, viewer_sid, _, params = self.h.login()
            self.assertEqual(params["view_only"], "true")
            self.assertEqual(self.h.session(owner_cookie, owner_sid)["role"], "controller")
            self.assertEqual(self.h.session(viewer_cookie, viewer_sid)["role"], "viewer")
        finally:
            sock.close()
        # Once the owner disconnects, the waiting page is promoted on its poll.
        self.assertEqual(self.h.session(viewer_cookie, viewer_sid)["role"], "controller")

    def test_control_requires_csrf_and_same_origin(self):
        cookie, sid, _, _ = self.h.login()
        body = json.dumps({"sid": sid, "action": "take", "csrf": "nope"}).encode()
        origin = f"http://127.0.0.1:{self.h.port}"
        status, _, _ = self.h.request("/control", method="POST", cookie=cookie,
                                      headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
                                      body=body)
        self.assertEqual(status, 403)
        csrf = self.h.session(cookie, sid)["csrf"]
        body = json.dumps({"sid": sid, "action": "take", "csrf": csrf}).encode()
        status, _, _ = self.h.request("/control", method="POST", cookie=cookie,
                                      headers={"Origin": "http://evil.example"}, body=body)
        self.assertEqual(status, 403)
        status, _, _ = self.h.request("/control", method="POST", cookie=None,
                                      headers={"Origin": origin}, body=body)
        self.assertEqual(status, 401)


class LifecycleTests(unittest.TestCase):
    """The gateway is per-port; stacks on other displays must not be collateral."""

    def test_display_ctl_scopes_gateway_processes_by_port(self):
        script = (ROOT / "virtual-desktop" / "bin" / "display-ctl.sh").read_text()
        pattern = 'novnc-gate\\.py.*--port $NOVNC_PORT'
        self.assertIn(f'pgrep -f "{pattern}"', script)
        self.assertIn(f'pkill -f "{pattern}"', script)
        # A bare process-name match would stop every display stack at once.
        self.assertNotIn('pkill -f "novnc-gate\\.py"', script)
        self.assertIn('"$GATE_PYTHON" "$GATE_BIN" --bind "$NOVNC_BIND" --port "$NOVNC_PORT"', script)
        # `token --rotate` must receive its flag and keep stdout pipeable.
        self.assertIn('token)      shift; cmd_token "$@" ;;', script)
        self.assertIn('previously issued links no longer open the desktop" >&2', script)

    def test_xvfb_and_x11vnc_fallback_never_expose_raw_tcp(self):
        script = (ROOT / "virtual-desktop" / "bin" / "display-ctl.sh").read_text()
        self.assertIn('-nolisten tcp', script)
        self.assertNotIn('-listen tcp', script)
        # x11vnc -unixsock still opens TCP 5900+ unless -rfbport 0 is passed,
        # and creates a 0755 socket unless umask 0077 wraps the launch.
        self.assertIn('listen_args=(-unixsock "$VNC_SOCK_FILE" -rfbport 0)', script)
        self.assertIn('umask 0077', script)
        self.assertIn('--revoke-sessions', script)

    def test_gateway_accepts_bind_and_port_arguments(self):
        import subprocess
        port = free_port()
        with tempfile.TemporaryDirectory() as tmp:
            token = pathlib.Path(tmp) / "token"
            token.write_text(TOKEN, encoding="utf-8")
            key = pathlib.Path(tmp) / "gate.key"
            key.write_text(KEY, encoding="utf-8")
            env = dict(os.environ, VD_GATE_TOKEN_FILE=str(token), VD_GATE_KEY_FILE=str(key),
                       VD_GATE_WEB_ROOT=str(ROOT / "virtual-desktop" / "web"),
                       VD_GATE_UPSTREAM="tcp:127.0.0.1:1")
            proc = subprocess.Popen(
                ["python3", str(GATE_PATH), "--bind", "127.0.0.1", "--port", str(port)],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                status = None
                deadline = time.time() + 10
                while time.time() < deadline:
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as res:
                            status = res.status
                            break
                    except OSError:
                        time.sleep(0.2)
                self.assertEqual(status, 200)
            finally:
                proc.terminate()
                proc.wait(timeout=5)


class ProtocolUnitTests(unittest.TestCase):
    def test_server_handshake_rfb38(self):
        hs = gate.ServerHandshake()
        for byte in HANDSHAKE:
            hs.feed(bytes([byte]))
        self.assertTrue(hs.done)
        self.assertFalse(hs.failed)

    def test_server_handshake_rfb33(self):
        hs = gate.ServerHandshake()
        hs.feed(b"RFB 003.003\n" + struct.pack("!I", 1) + SERVER_INIT)
        self.assertTrue(hs.done)

    def test_server_handshake_rejects_garbage(self):
        hs = gate.ServerHandshake()
        hs.feed(b"NOT-RFB-AT-ALL")
        self.assertTrue(hs.failed)

    def test_filter_drops_input_until_ownership_changes(self):
        owned = {"value": False}
        flt = gate.ClientFilter(owns_input=lambda: owned["value"])
        key = bytes([4, 1]) + b"\x00\x00" + struct.pack("!I", 0x41)
        self.assertEqual(flt.feed(key), b"")
        owned["value"] = True
        self.assertEqual(flt.feed(key), key)

    def test_filter_closes_unknown_message_type(self):
        flt = gate.ClientFilter(owns_input=lambda: True)
        flt.feed(bytes([0x99]))
        self.assertTrue(flt.desync)

    def test_filter_handles_extended_pointer_and_xvp(self):
        ext_mouse = struct.unpack("!i", struct.pack("!I", 0xFFFFFEC4))[0]  # -316
        encodings = struct.pack("!BBHii", 2, 0, 2, 0, ext_mouse)
        ext_ptr = struct.pack("!BBHHB", 5, 0x80, 100, 200, 0x01)
        xvp = bytes([250, 0, 1, 2])
        fbur = struct.pack("!BBHHHH", 3, 1, 0, 0, 800, 600)

        ctrl = gate.ClientFilter(owns_input=lambda: True)
        out = ctrl.feed(encodings + ext_ptr + xvp + fbur)
        self.assertFalse(ctrl.desync)
        self.assertEqual(out, encodings + ext_ptr + xvp + fbur)

        viewer = gate.ClientFilter(owns_input=lambda: False)
        out_v = viewer.feed(encodings + ext_ptr + xvp + fbur)
        self.assertFalse(viewer.desync)
        self.assertEqual(out_v, encodings + fbur)

    def test_key_rotation_revokes_live_cookies_and_sids(self):
        auth = gate.Auth(pathlib.Path(self._token_file()), pathlib.Path(self._key_file()))
        cookie = auth.cookie_header()
        sid = auth.new_sid("c")
        self.assertTrue(auth.check_cookie(cookie))
        self.assertEqual(auth.check_sid(sid), sid)
        kf = pathlib.Path(self._key_file())
        kf.write_text("cd" * 32, encoding="utf-8")
        os.utime(kf, (time.time() + 5, time.time() + 5))
        self.assertFalse(auth.check_cookie(cookie))
        self.assertIsNone(auth.check_sid(sid))

    def test_attempt_limiter_prunes_stale_peers(self):
        lim = gate.AttemptLimiter(max_failures=5, window=0.01, lockout=0.01)
        for i in range(1100):
            lim.fail(f"10.0.{i // 256}.{i % 256}")
        time.sleep(0.02)
        lim.fail("127.0.0.1")
        self.assertLessEqual(len(lim._hits), 16)

    def test_sid_signature_roundtrip(self):
        auth = gate.Auth(pathlib.Path(self._token_file()), pathlib.Path(self._key_file()))
        sid = auth.new_sid("v")
        self.assertEqual(auth.check_sid(sid), sid)
        self.assertEqual(auth.sid_role(sid), "v")
        self.assertIsNone(auth.check_sid(sid.replace(".v.", ".c.")))

    def test_cookie_roundtrip_and_tamper(self):
        auth = gate.Auth(pathlib.Path(self._token_file()), pathlib.Path(self._key_file()))
        header = f"other=1; {auth.cookie_header()}"
        self.assertTrue(auth.check_cookie(header))
        self.assertFalse(auth.check_cookie(header.replace("v1.", "v1.9")))
        self.assertFalse(auth.check_cookie("vd_gate=v1.notanumber.abc"))

    def test_cookie_survives_hour_boundaries_but_not_the_max_age(self):
        auth = gate.Auth(pathlib.Path(self._token_file()), pathlib.Path(self._key_file()))
        now = int(time.time() // 3600)
        for hours_ago in (1, 5, 11):
            stamp = str(now - hours_ago)
            value = f"vd_gate=v1.{stamp}.{auth._mac('cookie', stamp)}"
            self.assertTrue(auth.check_cookie(value), hours_ago)
        stale = str(now - 24)
        self.assertFalse(auth.check_cookie(f"vd_gate=v1.{stale}.{auth._mac('cookie', stale)}"))

    def _token_file(self) -> str:
        if not hasattr(self, "_tf"):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            self._tf = pathlib.Path(tmp.name) / "token"
            self._tf.write_text(TOKEN, encoding="utf-8")
            self._kf = pathlib.Path(tmp.name) / "key"
            self._kf.write_text(KEY, encoding="utf-8")
        return str(self._tf)

    def _key_file(self) -> str:
        self._token_file()
        return str(self._kf)


if __name__ == "__main__":
    unittest.main()
