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

    def test_tigervnc_unix_socket_disables_tcp_listener(self):
        script = (ROOT / "virtual-desktop" / "bin" / "display-ctl.sh").read_text()
        self.assertIn(
            'listen_args=(-rfbunixpath "$VNC_SOCK_FILE" -rfbunixmode 384 -rfbport -1 -nolisten tcp)',
            script,
        )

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


class McpAndCdpTests(GatewayFixture):
    """Tests Streamable HTTP /mcp, boundary isolation, and /cdp/<app> proxy."""

    def test_mcp_requires_bearer_or_controller_cookie(self):
        status, _, _ = self.h.request("/mcp")
        self.assertEqual(status, 401)
        status, _, _ = self.h.request(
            "/mcp", method="POST",
            headers={"Content-Type": "application/json"},
            body=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}',
        )
        self.assertEqual(status, 401)
        # View-only cookie must not access /mcp.
        view_cookie, _, _, _ = self.h.login("view")
        status, _, _ = self.h.request(
            "/mcp", method="POST", cookie=view_cookie,
            headers={"Content-Type": "application/json"},
            body=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}',
        )
        self.assertEqual(status, 401)

    def test_llms_txt_and_skill_md_omit_token(self):
        for p in ("/llms.txt", "/skill.md", "/.well-known/skill.md"):
            status, _, body = self.h.request(p)
            self.assertEqual(status, 200, p)
            self.assertNotIn(TOKEN.encode(), body)
            self.assertIn(b"/mcp", body)

    def test_mcp_initialize_tools_list_and_boundary_isolation(self):
        hdrs = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
        # Foreign Origin must be rejected even with valid Bearer token.
        status, _, _ = self.h.request(
            "/mcp", method="POST",
            headers={**hdrs, "Origin": "https://evil.example"},
            body=b'{"jsonrpc":"2.0","id":1,"method":"initialize"}',
        )
        self.assertEqual(status, 403)

        # Discovery GET /mcp
        status, _, body = self.h.request("/mcp", headers={"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(status, 200)
        disc = json.loads(body)
        self.assertEqual(disc["protocol"], "mcp-streamable-http")
        tool_names = {t["name"] for t in disc["tools"]}
        self.assertIn("desktop_app_control", tool_names)
        self.assertIn("display_screenshot", tool_names)
        self.assertIn("cdp_evaluate", tool_names)

        # JSON-RPC initialize + tools/list + resources/list + boundary-forbidden tools/call
        status, _, body = self.h.request(
            "/mcp", method="POST", headers=hdrs,
            body=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}).encode(),
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["result"]["serverInfo"]["name"], "glasscage-desktop")

        status, _, body = self.h.request(
            "/mcp", method="POST", headers=hdrs,
            body=json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "token_rotate", "arguments": {}}}).encode(),
        )
        self.assertEqual(status, 200)
        res = json.loads(body)["result"]
        self.assertTrue(res["isError"])
        self.assertIn("Boundary Isolation Policy", res["content"][0]["text"])

        status, _, body = self.h.request(
            "/mcp", method="POST", headers=hdrs,
            body=json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "display_status", "arguments": {}}}).encode(),
        )
        self.assertEqual(status, 200)
        res = json.loads(body)["result"]
        self.assertFalse(res["isError"])
        self.assertIn("novnc_clients", res["structuredContent"])

    def test_cdp_http_and_websocket_proxy_with_auth_and_rewrite(self):
        import base64
        import hashlib
        import http.server

        # Fake Electron CDP HTTP + WebSocket server on container loopback
        class FakeCdpServer:
            def __init__(self) -> None:
                self.sock = socket.socket()
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                self.sock.bind(("127.0.0.1", 0))
                self.sock.listen(8)
                self.port = self.sock.getsockname()[1]
                self.stop_flag = False
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()

            def _run(self) -> None:
                while not self.stop_flag:
                    try:
                        conn, _ = self.sock.accept()
                    except OSError:
                        return
                    threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

            def _handle(self, conn: socket.socket) -> None:
                try:
                    raw = b""
                    while b"\r\n\r\n" not in raw:
                        c = conn.recv(4096)
                        if not c:
                            return
                        raw += c
                    req_line = raw.split(b"\r\n", 1)[0].decode()
                    path = req_line.split(" ")[1]
                    if path.startswith("/json/version"):
                        body = json.dumps({
                            "Browser": "Chrome/148.0.0.0",
                            "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.port}/devtools/browser/test1",
                        }).encode()
                        conn.sendall(
                            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                            + f"Content-Length: {len(body)}\r\n\r\n".encode()
                            + body
                        )
                    elif path.startswith("/devtools/browser/test1"):
                        hdr_lines = raw.decode(errors="ignore").split("\r\n")
                        ws_key = ""
                        for ln in hdr_lines:
                            if ln.lower().startswith("sec-websocket-key:"):
                                ws_key = ln.split(":", 1)[1].strip()
                        acc = base64.b64encode(hashlib.sha1((ws_key + gate.WS_GUID).encode()).digest()).decode()
                        conn.sendall(
                            b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                            + f"Sec-WebSocket-Accept: {acc}\r\n\r\n".encode()
                        )
                        # Echo one text frame back with modified result
                        r = gate.WsReader(conn.makefile("rb"))
                        op, payload = r.read()
                        if op == 0x1:
                            msg = json.loads(payload)
                            reply = json.dumps({"id": msg["id"], "result": {"ok": True}}).encode()
                            conn.sendall(gate.ws_frame(0x1, reply))
                except OSError:
                    pass
                finally:
                    conn.close()

            def close(self) -> None:
                self.stop_flag = True
                try:
                    self.sock.close()
                except OSError:
                    pass

        cdp = FakeCdpServer()
        self.addCleanup(cdp.close)
        apps_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(apps_tmp.cleanup)
        conf = pathlib.Path(apps_tmp.name) / "qoder-ide.conf"
        conf.write_text(f'DESKTOP_CDP_PORT="{cdp.port}"\n', encoding="utf-8")
        prev_dir = self.h.gate.desktop_cfg.apps_dir
        self.h.gate.desktop_cfg.apps_dir = pathlib.Path(apps_tmp.name)
        self.addCleanup(lambda: setattr(self.h.gate.desktop_cfg, "apps_dir", prev_dir))

        # Unauthenticated CDP must be rejected
        status, _, _ = self.h.request("/cdp/qoder-ide/json/version/")
        self.assertEqual(status, 401)

        # Authenticated CDP /json/version/ rewrites webSocketDebuggerUrl to host gate path
        status, _, body = self.h.request(
            "/cdp/qoder-ide/json/version/",
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        self.assertEqual(status, 200, body)
        ver = json.loads(body)
        self.assertEqual(ver["webSocketDebuggerUrl"], f"ws://127.0.0.1:{self.h.port}/cdp/qoder-ide/devtools/browser/test1")

        # Authenticated CDP WebSocket tunnel works bidirectionally
        sock = socket.create_connection(("127.0.0.1", self.h.port), timeout=5)
        self.addCleanup(sock.close)
        sock.sendall((
            f"GET /cdp/qoder-ide/devtools/browser/test1 HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.h.port}\r\n"
            f"Authorization: Bearer {TOKEN}\r\n"
            f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += sock.recv(1)
        self.assertIn(b"101", head.split(b"\r\n", 1)[0])
        ws_send(sock, json.dumps({"id": 7, "method": "Runtime.evaluate"}).encode(), opcode=0x1)
        op, reply = ws_read(sock)
        self.assertEqual(op, 0x1)
        self.assertEqual(json.loads(reply), {"id": 7, "result": {"ok": True}})


    def test_inspector_proxy_and_gecko_marionette_tools(self):
        import base64
        import hashlib

        # 1. Fake WebKitGTK Inspector HTTP + WS server
        class FakeInspector:
            def __init__(self) -> None:
                self.sock = socket.socket()
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                self.sock.bind(("127.0.0.1", 0))
                self.sock.listen(8)
                self.port = self.sock.getsockname()[1]
                self.stop_flag = False
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()

            def _run(self) -> None:
                while not self.stop_flag:
                    try:
                        conn, _ = self.sock.accept()
                    except OSError:
                        return
                    threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

            def _handle(self, conn: socket.socket) -> None:
                try:
                    raw = b""
                    while b"\r\n\r\n" not in raw:
                        c = conn.recv(4096)
                        if not c:
                            return
                        raw += c
                    req_line = raw.split(b"\r\n", 1)[0].decode()
                    path = req_line.split(" ")[1]
                    if path == "/":
                        body = f'<html><a href="ws://127.0.0.1:{self.port}/socket/1">inspect</a></html>'.encode()
                        conn.sendall(
                            b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"
                            + f"Content-Length: {len(body)}\r\n\r\n".encode()
                            + body
                        )
                    elif path.startswith("/socket/1"):
                        ws_key = ""
                        for ln in raw.decode(errors="ignore").split("\r\n"):
                            if ln.lower().startswith("sec-websocket-key:"):
                                ws_key = ln.split(":", 1)[1].strip()
                        acc = base64.b64encode(hashlib.sha1((ws_key + gate.WS_GUID).encode()).digest()).decode()
                        conn.sendall(
                            b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                            + f"Sec-WebSocket-Accept: {acc}\r\n\r\n".encode()
                        )
                except OSError:
                    pass
                finally:
                    conn.close()

            def close(self) -> None:
                self.stop_flag = True
                try:
                    self.sock.close()
                except OSError:
                    pass

        insp = FakeInspector()
        self.addCleanup(insp.close)
        apps_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(apps_tmp.cleanup)
        (pathlib.Path(apps_tmp.name) / "tauri-app.conf").write_text(
            f'DESKTOP_WEBKIT_INSPECTOR_PORT="{insp.port}"\n', encoding="utf-8"
        )
        prev_dir = self.h.gate.desktop_cfg.apps_dir
        self.h.gate.desktop_cfg.apps_dir = pathlib.Path(apps_tmp.name)
        self.addCleanup(lambda: setattr(self.h.gate.desktop_cfg, "apps_dir", prev_dir))

        status, _, _ = self.h.request("/inspector/tauri-app/")
        self.assertEqual(status, 401)
        status, _, body = self.h.request(
            "/inspector/tauri-app/",
            headers={"Authorization": f"Bearer {TOKEN}"},
        )
        self.assertEqual(status, 200)
        self.assertIn(f"ws://127.0.0.1:{self.h.port}/inspector/tauri-app/socket/1".encode(), body)

        # 2. Fake Marionette TCP server for gecko_* MCP tools
        class FakeMarionette:
            def __init__(self) -> None:
                self.sock = socket.socket()
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                self.sock.bind(("127.0.0.1", 0))
                self.sock.listen(4)
                self.port = self.sock.getsockname()[1]
                self.stop_flag = False
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()

            def _run(self) -> None:
                while not self.stop_flag:
                    try:
                        conn, _ = self.sock.accept()
                    except OSError:
                        return
                    threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

            def _handle(self, conn: socket.socket) -> None:
                try:
                    hello = b'{"applicationType":"gecko","marionetteProtocol":3}'
                    conn.sendall(f"{len(hello)}:".encode() + hello)
                    buf = b""
                    while True:
                        while b":" not in buf:
                            c = conn.recv(4096)
                            if not c:
                                return
                            buf += c
                        n_s, rest = buf.split(b":", 1)
                        n = int(n_s)
                        while len(rest) < n:
                            c = conn.recv(n - len(rest))
                            if not c:
                                return
                            rest += c
                        buf = rest[n:]
                        pkt = json.loads(rest[:n].decode())
                        mid, cmd, _params = pkt[1], pkt[2], pkt[3]
                        val = {"value": "ok-gecko"} if cmd == "WebDriver:ExecuteScript" else {}
                        resp = json.dumps([1, mid, None, val]).encode()
                        conn.sendall(f"{len(resp)}:".encode() + resp)
                except OSError:
                    pass
                finally:
                    conn.close()

            def close(self) -> None:
                self.stop_flag = True
                try:
                    self.sock.close()
                except OSError:
                    pass

        mar = FakeMarionette()
        self.addCleanup(mar.close)
        prev_mp = self.h.gate.desktop_cfg.marionette_port
        self.h.gate.desktop_cfg.marionette_port = mar.port
        self.addCleanup(lambda: setattr(self.h.gate.desktop_cfg, "marionette_port", prev_mp))

        hdrs = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
        status, _, body = self.h.request(
            "/mcp", method="POST", headers=hdrs,
            body=json.dumps({"jsonrpc": "2.0", "id": 11, "method": "tools/call",
                             "params": {"name": "gecko_evaluate", "arguments": {"script": "return 1;"}}}).encode(),
        )
        self.assertEqual(status, 200)
        res = json.loads(body)["result"]
        self.assertFalse(res["isError"])
        self.assertEqual(res["structuredContent"]["value"], "ok-gecko")

    def test_post_rejects_negative_invalid_chunked_and_preauth_oversized(self):
        # Raw HTTP socket sends malformed Content-Length: -1 without hanging.
        def send_raw(raw: bytes) -> bytes:
            with socket.create_connection(("127.0.0.1", self.h.port), timeout=2) as sock:
                sock.sendall(raw)
                return sock.recv(4096)

        host = f"127.0.0.1:{self.h.port}"
        resp_neg = send_raw(
            f"POST /mcp HTTP/1.1\r\nHost: {host}\r\nAuthorization: Bearer {TOKEN}\r\n"
            f"Content-Length: -1\r\n\r\n".encode()
        )
        self.assertIn(b" 413 ", resp_neg.split(b"\r\n", 1)[0])

        resp_bad = send_raw(
            f"POST /mcp HTTP/1.1\r\nHost: {host}\r\nAuthorization: Bearer {TOKEN}\r\n"
            f"Content-Length: nope\r\n\r\n".encode()
        )
        self.assertIn(b" 400 ", resp_bad.split(b"\r\n", 1)[0])

        resp_te = send_raw(
            f"POST /mcp HTTP/1.1\r\nHost: {host}\r\nAuthorization: Bearer {TOKEN}\r\n"
            f"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n".encode()
        )
        self.assertIn(b" 400 ", resp_te.split(b"\r\n", 1)[0])

        # Pre-auth oversized POST with invalid Host must be rejected with 403, not 413.
        resp_host = send_raw(
            f"POST /mcp HTTP/1.1\r\nHost: evil.example\r\n"
            f"Content-Length: 9999999\r\n\r\n".encode()
        )
        self.assertIn(b" 403 ", resp_host.split(b"\r\n", 1)[0])

        # Unauthenticated oversized POST must be rejected with 401 before reading body.
        resp_auth = send_raw(
            f"POST /mcp HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Length: 9999999\r\n\r\n".encode()
        )
        self.assertIn(b" 401 ", resp_auth.split(b"\r\n", 1)[0])

    def test_cdp_origin_check_body_forwarding_and_ws_loopback_validation(self):
        import http.server

        # 1. Cross-origin GET/POST/PUT/WS on /cdp/ and /inspector/ rejected with 403.
        evil = {"Authorization": f"Bearer {TOKEN}", "Origin": "https://evil.example"}
        for method in ("GET", "POST", "PUT"):
            status, _, _ = self.h.request("/cdp/qoder-ide/json/version", method=method, headers=evil, body=b"{}")
            self.assertEqual(status, 403, f"{method} /cdp/")
            status, _, _ = self.h.request("/inspector/tauri-app/", method=method, headers=evil, body=b"{}")
            self.assertEqual(status, 403, f"{method} /inspector/")

        # 2. _cdp_ws_call must refuse non-loopback hosts and non-ws schemes.
        d_mcp = gate.desktop_mcp
        for bad in ("ws://169.254.169.254:9222/devtools/page/1", "wss://127.0.0.1:9222/x", "ws://evil.example:9222/x"):
            with self.assertRaises(d_mcp.CdpError):
                d_mcp._cdp_ws_call(bad, "Runtime.evaluate", {"expression": "1"})

        # 3. handle_cdp_http forwards POST/PUT body upstream.
        seen: dict[str, bytes] = {}

        class EchoHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                seen["body"] = self.rfile.read(n)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        srv = http.server.HTTPServer(("127.0.0.1", 0), EchoHandler)
        t = threading.Thread(target=srv.serve_forever, args=(0.05,), daemon=True)
        t.start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        apps_dir = pathlib.Path(self.h.tmp.name) / "apps_echo"
        apps_dir.mkdir(exist_ok=True)
        (apps_dir / "echo-app.conf").write_text(f'DESKTOP_CDP_PORT="{srv.server_port}"\n', encoding="utf-8")
        prev = self.h.gate.desktop_cfg.apps_dir
        self.h.gate.desktop_cfg.apps_dir = apps_dir
        self.addCleanup(lambda: setattr(self.h.gate.desktop_cfg, "apps_dir", prev))

        status, _, _ = self.h.request(
            "/cdp/echo-app/test",
            method="POST",
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
            body=b'{"hello":"world"}',
        )
        self.assertEqual(status, 200)
        self.assertEqual(seen.get("body"), b'{"hello":"world"}')

    def test_log_redacts_query_credentials_and_throttles_noise(self):
        redacted = gate.redact_log_message(
            f'"GET /open?token={TOKEN}&role=view HTTP/1.1" 302 -'
        )
        self.assertNotIn(TOKEN, redacted)
        self.assertIn("token=REDACTED", redacted)

        sid = self.h.gate.auth.new_sid("c")
        redacted_sid = gate.redact_log_message(
            f'"GET /session?vd_sid={sid} HTTP/1.1" 200 -'
        )
        self.assertNotIn(sid, redacted_sid)
        self.assertIn("vd_sid=REDACTED", redacted_sid)

        # Throttling caps repeated noisy log events per peer/bucket.
        results = [self.h.gate.should_log_throttled("session", "127.0.0.1")[0] for _ in range(6)]
        self.assertEqual(results, [True, True, True, False, False, False])

        # Scripts rotate oversized logs and protect display.log permissions.
        dctl = (ROOT / "virtual-desktop" / "bin" / "display-ctl.sh").read_text()
        self.assertIn("rotate_log_if_large", dctl)
        self.assertIn("chmod 600", dctl)
        actl = (ROOT / "scripts" / "aistudio2api-ctl.sh").read_text()
        self.assertIn("rotate_log_if_large", actl)

    def test_gecko_launch_rejects_flag_and_non_http_urls(self):
        # Point desktop_browser at an existing executable so validation is reached.
        browser = pathlib.Path(self.h.tmp.name) / "fake-browser.sh"
        browser.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        browser.chmod(0o755)
        prev = self.h.gate.desktop_cfg.desktop_browser
        self.h.gate.desktop_cfg.desktop_browser = browser
        self.addCleanup(lambda: setattr(self.h.gate.desktop_cfg, "desktop_browser", prev))

        for bad in ("--fg", "--profile=/tmp/evil", "file:///etc/passwd", "javascript:alert(1)", "http://example.com\n--fg"):
            res = gate.desktop_mcp.execute_tool(
                self.h.gate.desktop_cfg, self.h.gate, "gecko_launch", {"url": bad}
            )
            self.assertTrue(res["isError"], bad)
            self.assertIn("invalid url", res["content"][0]["text"].lower(), bad)

        dbrowser = (ROOT / "scripts" / "desktop-browser.sh").read_text()
        self.assertIn('args+=(-- "$@")', dbrowser)
        self.assertLess(
            dbrowser.index('if [ "${1:-}" = "--" ]; then'),
            dbrowser.index('args+=(--new-window)'),
        )

    def test_gate_stats_updates_are_locked(self):
        threads = []
        for _ in range(8):
            def worker():
                for _ in range(500):
                    self.h.gate.bump_stat("clients", 1)
                    self.h.gate.bump_stat("clients", -1)
            t = threading.Thread(target=worker)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
        self.assertEqual(self.h.gate.stats["clients"], 0)
        src = GATE_PATH.read_text()
        self.assertNotIn('self.gate.stats["clients"] += 1', src)
        self.assertNotIn('self.gate.stats["clients"] = max', src)
        self.assertNotIn('self.gate.stats["dropped"] += dropped', src)
        sec = (ROOT / "SECURITY.md").read_text()
        self.assertIn("claude-yolo", sec)


if __name__ == "__main__":
    unittest.main()
