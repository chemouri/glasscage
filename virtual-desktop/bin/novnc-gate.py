#!/usr/bin/env python3
"""Authenticated noVNC gateway for the virtual desktop.

Replaces `websockify --web` in front of the VNC server so the desktop is never
reachable without a credential. Stdlib only: it serves the noVNC assets itself
and speaks both ends of the WebSocket / RFB tunnels.

Access control
- `GET /open?token=<token>` exchanges the 32-hex token (0600 file, printed by
  `gcage display token`) for an `HttpOnly; SameSite=Strict` HMAC-SHA256 session
  cookie and redirects to `vnc.html` with a signed per-tab client id.
- Every static asset, the `/session` API and the `/websockify` upgrade require
  that cookie. The token itself never appears in a page, a log line or a
  response body.
- Strict `Host` allowlist (anti DNS-rebinding) and a same-origin `Origin` check
  on the WebSocket upgrade and on `/control` mutations plus a per-client CSRF
  token.
- Failed token attempts are rate limited per peer address, compared in constant
  time, and counted before a 250 ms penalty so online guessing is useless.

One resize owner
Each WebSocket connection is either the controller or a viewer. Viewers get
their input, clipboard and desktop-resize messages dropped *server side* (a
patched client cannot bypass it) and controllers get their resize requests
coalesced. That is what stops two browser windows from resizing the XRandR
desktop back and forth forever, which used to make apps like Qoder blink and
re-layout continuously.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.server
import json
import os
import pathlib
import re
import secrets
import socket
import socketserver
import struct
import sys
import threading
import time
import urllib.parse
from typing import Callable

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
COOKIE_NAME = "vd_gate"
CSRF_HEADER = "X-VD-CSRF"
MAX_HEADER_BYTES = 64 * 1024
MAX_REQUEST_BODY = 4096
RESERVED_PATHS = ("/open", "/session", "/control", "/healthz", "/websockify", "/mcp", "/cdp", "/inspector")
MAX_MCP_BODY = 256 * 1024

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import desktop_mcp  # noqa: E402
STATIC_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".map": "application/json",
    ".txt": "text/plain; charset=utf-8",
}
TOKEN_RE = re.compile(r"^[0-9a-f]{16,128}$")


_LOG_SECRET_RE = re.compile(r"([?&](?:token|vd_sid|csrf)=)[^&\"'\s]+", re.IGNORECASE)


def redact_log_message(message: str) -> str:
    """Redact capability tokens, signed session ids, and CSRF query params."""
    return _LOG_SECRET_RE.sub(r"\1REDACTED", message)


def log(message: str) -> None:
    """Redacted, line-buffered operational log (never prints credentials)."""
    sys.stderr.write(f"[gate] {redact_log_message(message)}\n")
    sys.stderr.flush()


# --------------------------------------------------------------------------- #
# Auth: token file, session cookies, signed per-tab client ids
# --------------------------------------------------------------------------- #


class Auth:
    """Stateless capability auth built on two 0600 files: token + HMAC key."""

    COOKIE_MAX_AGE = 12 * 3600

    def __init__(self, token_file: pathlib.Path, key_file: pathlib.Path) -> None:
        self.token_file = token_file
        self.key_file = key_file
        self._lock = threading.Lock()
        self._token_mtime = -1.0
        self._token = ""
        self._key_mtime = -1.0
        self._key = b""
        self._reload_key()
        if len(self._key) < 32:
            raise SystemExit(f"[gate] missing or short HMAC key ({key_file})")
        self._reload_token()

    # -- key & token ------------------------------------------------------- #
    def _reload_key(self) -> None:
        """Re-read on mtime change so `display token --revoke-sessions` is live."""
        try:
            mtime = self.key_file.stat().st_mtime
        except OSError:
            mtime = -1.0
        with self._lock:
            if mtime == self._key_mtime:
                return
            raw = _read_hex(self.key_file)
            try:
                candidate = bytes.fromhex(raw) if raw else b""
            except ValueError:
                candidate = b""
            if len(candidate) >= 32:
                self._key_mtime = mtime
                self._key = candidate
            elif self._key:
                log("ignored invalid or short HMAC key reload")
    def _reload_token(self) -> None:
        """Re-read on mtime change so `display token --rotate` needs no restart."""
        try:
            mtime = self.token_file.stat().st_mtime
        except OSError:
            mtime = -1.0
        with self._lock:
            if mtime == self._token_mtime:
                return
            self._token_mtime = mtime
            self._token = _read_hex(self.token_file)
        if not self._token:
            log("token file is missing or empty - no session can be issued")

    def verify_token(self, provided: str | None) -> bool:
        if not provided or not TOKEN_RE.fullmatch(provided.strip()):
            return False
        self._reload_token()
        token = self._token
        if not token:
            return False
        return hmac.compare_digest(provided.strip(), token)

    # -- derived secrets ---------------------------------------------------- #
    def _mac(self, label: str, value: str) -> str:
        self._reload_key()
        return hmac.new(self._key, f"vd-gate|{label}|{value}".encode(), hashlib.sha256).hexdigest()

    def new_sid(self, role: str = "c") -> str:
        """Signed per-tab client id. `c` may take control, `v` starts as viewer."""
        cid = secrets.token_hex(16)
        role = "v" if role == "v" else "c"
        return f"{cid}.{role}.{self._mac('sid', f'{cid}|{role}')}"

    def check_sid(self, sid: str | None) -> str | None:
        """Return the full signed sid when authentic, else None."""
        if not sid:
            return None
        parts = sid.split(".")
        if len(parts) != 3:
            return None
        cid, role, mac = parts
        if not re.fullmatch(r"[0-9a-f]{32}", cid) or role not in {"c", "v"}:
            return None
        return sid if hmac.compare_digest(mac, self._mac("sid", f"{cid}|{role}")) else None

    @staticmethod
    def sid_role(sid: str) -> str:
        return sid.split(".")[1] if sid.count(".") == 2 else "c"

    def csrf_for(self, sid: str) -> str:
        return self._mac("csrf", sid)

    # -- session cookie ----------------------------------------------------- #
    def cookie_value(self, role: str = "c") -> str:
        stamp = str(int(time.time() // 3600))
        role = "v" if role == "v" else "c"
        return f"v1.{stamp}.{role}.{self._mac('cookie', f'{stamp}|{role}')}"

    def cookie_role(self, raw_cookie_header: str | None) -> str | None:
        if not raw_cookie_header:
            return None
        for part in raw_cookie_header.split(";"):
            name, _, value = part.strip().partition("=")
            if name != COOKIE_NAME or not value:
                continue
            pieces = value.split(".")
            if pieces[0] != "v1" or len(pieces) not in (3, 4) or not pieces[1].isdigit():
                return None
            stamp = int(pieces[1])
            now = int(time.time() // 3600)
            # Valid for the life of the cookie (Max-Age), not just this hour.
            if not (now - self.COOKIE_MAX_AGE // 3600) <= stamp <= now + 1:
                return None
            if len(pieces) == 4:
                role = pieces[2]
                if role not in {"c", "v"}:
                    return None
                if hmac.compare_digest(pieces[3], self._mac("cookie", f"{pieces[1]}|{role}")):
                    return role
                return None
            # Backwards-compatible check for 3-part cookies minted before role-binding.
            if hmac.compare_digest(pieces[2], self._mac("cookie", pieces[1])):
                return "c"
            return None
        return None

    def check_cookie(self, raw_cookie_header: str | None) -> bool:
        return self.cookie_role(raw_cookie_header) is not None

    def cookie_header(self, *, role: str = "c", secure: bool = False) -> str:
        parts = [
            f"{COOKIE_NAME}={self.cookie_value(role)}",
            "HttpOnly",
            "SameSite=Strict",
            "Path=/",
            f"Max-Age={self.COOKIE_MAX_AGE}",
        ]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)


def _read_hex(path: pathlib.Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# --------------------------------------------------------------------------- #
# Rate limiting
# --------------------------------------------------------------------------- #


class AttemptLimiter:
    """Per-peer failure budget with a fixed lockout window."""

    # 128-bit tokens make guessing hopeless; the lockout exists to stop log
    # spam and stays short because every peer behind docker-proxy shares one
    # address (a long lockout would be a self-inflicted denial of service).
    def __init__(self, max_failures: int = 10, window: float = 300.0, lockout: float = 60.0) -> None:
        self.max_failures = max_failures
        self.window = window
        self.lockout = lockout
        self._lock = threading.Lock()
        self._hits: dict[str, list[float]] = {}
        self._blocked: dict[str, float] = {}
        self._last_gc = 0.0

    def blocked(self, peer: str) -> bool:
        with self._lock:
            until = self._blocked.get(peer)
            if until is None:
                return False
            if until <= time.time():
                self._blocked.pop(peer, None)
                self._hits.pop(peer, None)
                return False
            return True

    def fail(self, peer: str) -> bool:
        """Record a failure; True when the peer just crossed into lockout."""
        now = time.time()
        with self._lock:
            if len(self._hits) > 512 or (self._hits and now - self._last_gc >= self.window):
                self._hits = {
                    k: [t for t in v if now - t < self.window]
                    for k, v in self._hits.items()
                }
                self._hits = {k: v for k, v in self._hits.items() if v}
                self._blocked = {k: u for k, u in self._blocked.items() if u > now}
                self._last_gc = now
            hits = [t for t in self._hits.get(peer, []) if now - t < self.window]
            hits.append(now)
            self._hits[peer] = hits
            if len(hits) >= self.max_failures:
                self._blocked[peer] = now + self.lockout
                return True
            return False

    def reset(self, peer: str) -> None:
        with self._lock:
            self._hits.pop(peer, None)
            self._blocked.pop(peer, None)


# --------------------------------------------------------------------------- #
# Single resize owner
# --------------------------------------------------------------------------- #


class Lease:
    """Exactly one client owns interactive input and remote resize at a time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._owner: str | None = None
        self._since = 0.0

    def claim(self, sid: str) -> bool:
        with self._lock:
            if self._owner in (None, sid):
                self._owner = sid
                self._since = time.time()
                return True
            return False

    def force(self, sid: str) -> None:
        with self._lock:
            self._owner = sid
            self._since = time.time()

    def release(self, sid: str) -> None:
        with self._lock:
            if self._owner == sid:
                self._owner = None

    def owner(self) -> str | None:
        with self._lock:
            return self._owner

    def is_owner(self, sid: str) -> bool:
        with self._lock:
            return self._owner == sid


# --------------------------------------------------------------------------- #
# RFB protocol awareness
# --------------------------------------------------------------------------- #


class ServerHandshake:
    """Tracks the server -> client handshake so we know where messages start."""

    def __init__(self) -> None:
        self.done = False
        self.failed = False
        self._buf = bytearray()
        self._stage = "version"
        self._version = (3, 8)
        self._need = 12

    def feed(self, data: bytes) -> None:
        if self.done or self.failed:
            return
        self._buf += data
        while not self.done and not self.failed:
            if len(self._buf) < self._need:
                return
            chunk, self._buf = bytes(self._buf[: self._need]), self._buf[self._need:]
            if self._stage == "version":
                if not chunk.startswith(b"RFB "):
                    self.failed = True
                    return
                try:
                    major, minor = int(chunk[4:7]), int(chunk[8:11])
                except ValueError:
                    self.failed = True
                    return
                self._version = (major, minor)
                if (major, minor) >= (3, 7):
                    self._stage, self._need = "sectypes_header", 1
                else:
                    self._stage, self._need = "secresult33", 4
            elif self._stage == "sectypes_header":
                count = chunk[0]
                if count == 0:
                    self._stage, self._need = "secfail", 4
                elif count == 1:
                    self._stage = "sectypes_list1"
                    self._need = 1
                else:
                    self._stage, self._need = "sectypes_list", count
            elif self._stage == "sectypes_list":
                self._enter_result()
            elif self._stage == "sectypes_list1":
                self._enter_result()
            elif self._stage == "secfail":
                self._stage, self._need = "secfail_reason", 4
            elif self._stage == "secfail_reason":
                length = struct.unpack("!I", chunk)[0]
                if length > 4096:
                    self.failed = True
                    return
                self._stage, self._need = "secfail_text", length
            elif self._stage == "secfail_text":
                self.failed = True
                return
            elif self._stage == "secresult":
                code = struct.unpack("!I", chunk)[0]
                if code != 0:
                    # 3.8 may append a reason string; either way we stop tracking.
                    self._stage, self._need = "secresult_reason", 4
                else:
                    self._enter_server_init()
            elif self._stage == "secresult_reason":
                length = struct.unpack("!I", chunk)[0]
                if length > 4096:
                    self.failed = True
                    return
                self._stage, self._need = "secresult_text", length
            elif self._stage == "secresult_text":
                self.failed = True
                return
            elif self._stage == "init_header":
                self._stage, self._need = "init_name", struct.unpack("!I", chunk[-4:])[0]
            elif self._stage == "init_name":
                self.done = True
                return
            elif self._stage == "secresult33":
                self._enter_server_init()
            else:  # pragma: no cover - defensive
                self.failed = True

    def _enter_result(self) -> None:
        if self._version >= (3, 8):
            self._stage, self._need = "secresult", 4
        else:
            self._enter_server_init()

    def _enter_server_init(self) -> None:
        # ServerInit: width(2) height(2) pixelformat(16) namelen(4) name(n)
        self._stage, self._need = "init_header", 2 + 2 + 16 + 4


class ClientFilter:
    """Frames the client -> server RFB stream and drops what a role may not do.

    Authorization is evaluated per message against `owns_input()`, so a control
    hand-over applies to already connected sessions without a reconnect.
    """

    # message type -> fixed size, or handled dynamically in _message_length
    _FIXED = {0: 20, 3: 10, 4: 8, 150: 10, 250: 4, 255: 12}
    INPUT_TYPES = frozenset({4, 5, 6, 250, 251, 255})
    _EXT_MOUSE_ENCODING = -316

    def __init__(
        self,
        *,
        owns_input: Callable[[], bool],
        resize_min_interval: float = 0.35,
        on_deferred_resize: Callable[[bytes], None] | None = None,
    ) -> None:
        self.owns_input = owns_input
        self.resize_min_interval = resize_min_interval
        self._on_deferred_resize = on_deferred_resize
        self._buf = bytearray()
        self._last_resize = 0.0
        self._resize_lock = threading.Lock()
        self._pending_resize: bytes | None = None
        self._resize_timer: threading.Timer | None = None
        self._ext_mouse = False
        self.dropped: dict[str, int] = {}
        self.desync = False
        self.last_size: tuple[int, int] | None = None

    def close(self) -> None:
        with self._resize_lock:
            timer = self._resize_timer
            self._resize_timer = None
            self._pending_resize = None
        if timer is not None:
            timer.cancel()

    def _drop(self, name: str, count: int) -> None:
        self.dropped[name] = self.dropped.get(name, 0) + count

    def feed(self, data: bytes) -> bytes:
        """Return the bytes that may be forwarded upstream."""
        if self.desync:
            return b""
        self._buf += data
        out = bytearray()
        while True:
            if not self._buf:
                break
            mtype = self._buf[0]
            length = self._message_length(mtype)
            if length is None:
                self.desync = True
                log("RFB client message desync - closing stream (unknown message type)")
                break
            if length < 0 or len(self._buf) < length:
                break
            msg = bytes(self._buf[:length])
            del self._buf[:length]
            if mtype == 2 and len(msg) >= 4:
                count = struct.unpack("!H", msg[2:4])[0]
                encs = struct.unpack(f"!{count}i", msg[4:4 + 4 * count])
                if self._EXT_MOUSE_ENCODING in encs:
                    self._ext_mouse = True
            if not self._allowed(mtype, msg):
                continue
            out += msg
        return bytes(out)

    def _message_length(self, mtype: int) -> int | None:
        if mtype in self._FIXED:
            return self._FIXED[mtype]
        if mtype == 5:  # PointerEvent (6 bytes) or ExtendedPointerEvent (7 bytes when bit 7 set)
            if len(self._buf) < 2:
                return -1
            return 7 if (self._ext_mouse and (self._buf[1] & 0x80)) else 6
        if mtype == 2:  # SetEncodings: type+pad+count, then 4*count
            if len(self._buf) < 4:
                return -1
            return 4 + 4 * struct.unpack("!H", bytes(self._buf[2:4]))[0]
        if mtype == 6:  # ClientCutText: 3 pad + int32 length (negative = ext clipboard)
            if len(self._buf) < 8:
                return -1
            raw = struct.unpack("!I", bytes(self._buf[4:8]))[0]
            size = raw if raw < 0x80000000 else 0x100000000 - raw
            return 8 + size
        if mtype == 248:  # ClientFence: 3 pad + flags(4) + len(1) + payload
            if len(self._buf) < 9:
                return -1
            return 9 + self._buf[8]
        if mtype == 251:  # SetDesktopSize: pad + w(2) h(2) screens(1) pad + 16*screens
            if len(self._buf) < 8:
                return -1
            return 8 + 16 * self._buf[6]
        return None

    def _flush_deferred_resize(self) -> None:
        with self._resize_lock:
            self._resize_timer = None
            msg = self._pending_resize
            self._pending_resize = None
            if msg is None or not self.owns_input():
                return
            self._last_resize = time.time()
            self.last_size = (struct.unpack("!H", msg[2:4])[0], struct.unpack("!H", msg[4:6])[0])
        if self._on_deferred_resize is not None:
            self._on_deferred_resize(msg)

    def _allowed(self, mtype: int, msg: bytes) -> bool:
        if mtype in self.INPUT_TYPES and not self.owns_input():
            self._drop(
                {4: "key", 5: "pointer", 6: "clipboard", 250: "xvp", 251: "resize", 255: "key"}[mtype],
                1,
            )
            return False
        if mtype == 251:
            now = time.time()
            with self._resize_lock:
                elapsed = now - self._last_resize
                if elapsed < self.resize_min_interval:
                    self._drop("resize-coalesced", 1)
                    if self._on_deferred_resize is not None:
                        self._pending_resize = msg
                        if self._resize_timer is None:
                            delay = max(0.01, self.resize_min_interval - elapsed)
                            t = threading.Timer(delay, self._flush_deferred_resize)
                            t.daemon = True
                            self._resize_timer = t
                            t.start()
                    return False
                self._pending_resize = None
                if self._resize_timer is not None:
                    self._resize_timer.cancel()
                    self._resize_timer = None
                self._last_resize = now
                self.last_size = (struct.unpack("!H", msg[2:4])[0], struct.unpack("!H", msg[4:6])[0])
        return True


# --------------------------------------------------------------------------- #
# WebSocket framing
# --------------------------------------------------------------------------- #


class WsProtocolError(Exception):
    pass


def _read_exact(stream, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        block = stream.read(size - len(chunks))
        if not block:
            raise ConnectionError("eof")
        chunks += block
    return bytes(chunks)


class WsReader:
    """Minimal RFC6455 frame reader for a server-side (masked) peer."""

    def __init__(self, stream) -> None:
        self.stream = stream
        self.closed = False

    def read(self) -> tuple[int, bytes]:
        header = _read_exact(self.stream, 2)
        fin = bool(header[0] & 0x80)
        opcode = header[0] & 0x0F
        masked = bool(header[1] & 0x80)
        length = header[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", _read_exact(self.stream, 2))[0]
        elif length == 127:
            length = struct.unpack("!Q", _read_exact(self.stream, 8))[0]
        if length > 16 * 1024 * 1024:
            raise WsProtocolError("frame too large")
        if not masked:
            raise WsProtocolError("client frame must be masked")
        mask = _read_exact(self.stream, 4)
        payload = bytearray(_read_exact(self.stream, length))
        for i in range(length):
            payload[i] ^= mask[i % 4]
        if not fin:
            raise WsProtocolError("fragmented frames are not supported")
        return opcode, bytes(payload)


def ws_frame(opcode: int, payload: bytes) -> bytes:
    length = len(payload)
    if length < 126:
        header = struct.pack("!BB", 0x80 | opcode, length)
    elif length < 65536:
        header = struct.pack("!BBH", 0x80 | opcode, 126, length)
    else:
        header = struct.pack("!BBQ", 0x80 | opcode, 127, length)
    return header + payload


def ws_accept(key: str) -> str:
    digest = hashlib.sha1((key + WS_GUID).encode()).digest()
    return base64.b64encode(digest).decode()


# --------------------------------------------------------------------------- #
# HTTP + WebSocket gateway
# --------------------------------------------------------------------------- #


class GateConfig:
    def __init__(self) -> None:
        self.port = int(os.environ.get("VD_GATE_PORT", "7900"))
        self.bind = os.environ.get("VD_GATE_BIND", "127.0.0.1")
        self.web_root = pathlib.Path(os.environ.get("VD_GATE_WEB_ROOT", "/usr/share/novnc"))
        # Re-injected assets (clipboard bridge, control pill) live in the repo
        # and are symlinked into the noVNC tree, so declared extra roots are
        # allowed; nothing else may be reached through a symlink.
        extra = [p for p in os.environ.get("VD_GATE_ASSET_DIRS", "").split(":") if p]
        self.asset_roots = [self.web_root] + [pathlib.Path(p) for p in extra]
        self.upstream = os.environ.get("VD_GATE_UPSTREAM", "tcp:127.0.0.1:5900")
        self.token_file = pathlib.Path(os.environ.get("VD_GATE_TOKEN_FILE", "/tmp/virtual-desktop/logs/display-vnc.token"))
        self.key_file = pathlib.Path(os.environ.get("VD_GATE_KEY_FILE", "/tmp/virtual-desktop/logs/display-gate.key"))
        self.resize_interval = float(os.environ.get("VD_GATE_RESIZE_INTERVAL", "0.35"))
        hosts = os.environ.get("VD_GATE_ALLOWED_HOSTS", "").strip()
        default = f"127.0.0.1:{self.port},localhost:{self.port}"
        self.allowed_hosts = {h.strip().lower() for h in (hosts or default).split(",") if h.strip()}
        self.csp = os.environ.get(
            "VD_GATE_CSP",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; "
            "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        self.idle_timeout = float(os.environ.get("VD_GATE_IDLE_TIMEOUT", "600"))


class Gate:
    def __init__(self, cfg: GateConfig) -> None:
        self.cfg = cfg
        self.auth = Auth(cfg.token_file, cfg.key_file)
        self.limiter = AttemptLimiter()
        self.lease = Lease()
        self.stats = {"clients": 0, "dropped": 0}
        self._stats_lock = threading.Lock()
        self.desktop_cfg = desktop_mcp.DesktopConfig()
        self._log_lock = threading.Lock()
        self._log_hits: dict[tuple[str, str], tuple[float, int]] = {}

    def bump_stat(self, key: str, delta: int) -> int:
        """Thread-safe counter update clamped at zero."""
        with self._stats_lock:
            val = max(0, self.stats.get(key, 0) + delta)
            self.stats[key] = val
            return val

    def should_log_throttled(self, bucket: str, peer: str, *, limit: int = 3, window: float = 60.0) -> tuple[bool, int]:
        """Throttle repeated noisy log lines per (bucket, peer)."""
        now = time.time()
        key = (bucket, peer)
        with self._log_lock:
            if len(self._log_hits) > 256:
                self._log_hits = {
                    k: v for k, v in self._log_hits.items() if now - v[0] < window
                }
            start, count = self._log_hits.get(key, (now, 0))
            if now - start >= window:
                suppressed = max(0, count - limit)
                self._log_hits[key] = (now, 1)
                return True, suppressed
            count += 1
            self._log_hits[key] = (start, count)
            return count <= limit, 0

    def should_log_unauth_ws(self, peer: str) -> tuple[bool, int]:
        """Throttle log spam when a stale tab reconnect-loops on /websockify."""
        return self.should_log_throttled("unauth_ws", peer)

    # -- upstream ----------------------------------------------------------- #
    def connect_upstream(self) -> socket.socket:
        spec = self.cfg.upstream
        family, _, address = spec.partition(":")
        if family == "unix":
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(10)
            sock.connect(address)
            return sock
        host, _, port = address.rpartition(":")
        sock = socket.create_connection((host or "127.0.0.1", int(port)), timeout=10)
        sock.settimeout(self.cfg.idle_timeout)
        return sock

    # -- helpers ------------------------------------------------------------ #
    def host_allowed(self, host_header: str | None) -> bool:
        return (host_header or "").strip().lower() in self.cfg.allowed_hosts

    def origin_allowed(self, origin: str | None) -> bool:
        if not origin:
            return False
        parsed = urllib.parse.urlsplit(origin.strip().lower())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        return parsed.netloc in self.cfg.allowed_hosts


class GateHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "GlasscageGate"
    sys_version = ""
    timeout = 30
    gate: Gate

    # -- plumbing ----------------------------------------------------------- #
    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib signature
        msg = redact_log_message(fmt % args)
        peer = self._peer()
        for bucket, match, label in (
            ("unauth_ws", '"GET /websockify' in msg and '" 401 ' in msg, "401 /websockify reconnects"),
            ("session_200", '"GET /session?' in msg and '" 200 ' in msg, "200 /session polls"),
            ("timeout", "Request timed out:" in msg, "idle request timeouts"),
        ):
            if match:
                allow, suppressed = self.gate.should_log_throttled(bucket, peer)
                if suppressed:
                    log(f"{self.address_string()} suppressed {suppressed} repeated {label}")
                if not allow:
                    return
                break
        log(f"{self.address_string()} {msg}")

    def _peer(self) -> str:
        return self.client_address[0] if self.client_address else "?"

    def _security_headers(self, *, cache: str, content_type: str) -> None:
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Content-Security-Policy", self.gate.cfg.csp)

    def _send(self, status: int, body: bytes, *, content_type: str = "text/html; charset=utf-8",
              cache: str = "no-store", extra: list[tuple[str, str]] | None = None) -> None:
        self.send_response(status)
        self._security_headers(cache=cache, content_type=content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in extra or []:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload: dict, extra: list[tuple[str, str]] | None = None) -> None:
        self._send(status, json.dumps(payload).encode(), content_type="application/json",
                   extra=extra)

    def _auth_page(self, status: int, title: str, detail: str) -> None:
        body = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<style>body{{margin:0;height:100vh;display:grid;place-items:center;background:#0e1117;
color:#c9d1d9;font:400 15px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif}}
main{{max-width:34rem;padding:2rem}}h1{{font-size:1.1rem;margin:0 0 .75rem}}
code{{background:#161b22;border:1px solid #30363d;border-radius:6px;padding:.15rem .4rem;
font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:#7ee787}}</style></head>
<body><main><h1>{title}</h1><p>{detail}</p>
<p>Get a one-time link from the CLI side channel:</p>
<p><code>gcage display url</code> &nbsp;or&nbsp; <code>gcage display token</code></p>
</main></body></html>"""
        self._send(status, body.encode())

    def _cookie_ok(self) -> bool:
        return self.gate.auth.check_cookie(self.headers.get("Cookie"))

    def _require_auth(self, *, html: bool = True) -> bool:
        if self._cookie_ok():
            return True
        if html:
            self._auth_page(
                401,
                "Authentication required",
                "This virtual desktop is protected by a capability token. "
                "Bookmarks and bare links no longer grant access.",
            )
        else:
            self._send_json(401, {"error": "authentication required"})
        return False

    def _bearer_or_controller_ok(self) -> bool:
        """Authenticate external MCP / CDP callers via Bearer token (or controller cookie)."""
        peer = self._peer()
        auth_hdr = (self.headers.get("Authorization") or "").strip()
        if auth_hdr.lower().startswith("bearer "):
            if self.gate.limiter.blocked(peer):
                self._send_json(429, {"error": "too many authentication failures; try again later"})
                return False
            token = auth_hdr[7:].strip()
            if self.gate.auth.verify_token(token):
                self.gate.limiter.reset(peer)
                return True
            locked = self.gate.limiter.fail(peer)
            time.sleep(0.25)
            log(f"rejected bearer auth from {peer}")
            if locked:
                log(f"locked out {peer} after repeated bearer failures")
            self._send_json(
                401,
                {"error": "invalid or expired bearer token"},
                extra=[("WWW-Authenticate", "Bearer")],
            )
            return False
        if self.gate.auth.cookie_role(self.headers.get("Cookie")) == "c":
            return True
        self._send_json(
            401,
            {"error": "authentication required (Authorization: Bearer <token>)"},
            extra=[("WWW-Authenticate", "Bearer")],
        )
        return False

    # -- routing ------------------------------------------------------------ #
    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        route = urllib.parse.urlsplit(self.path)
        path = route.path
        if not self.gate.host_allowed(self.headers.get("Host")):
            self._send(403, b"Invalid Host header\n", content_type="text/plain; charset=utf-8")
            return
        if path == "/healthz":
            self._send_json(200, {"ok": True})
            return
        if path in ("/llms.txt", "/skill.md", "/.well-known/skill.md"):
            desktop_mcp.handle_discovery_doc(self, path, self.gate)
            return
        if path == "/mcp":
            if not self._bearer_or_controller_ok():
                return
            desktop_mcp.handle_mcp_discovery(self, self.gate.desktop_cfg, self.gate)
            return
        if path.startswith("/cdp/") or path.startswith("/inspector/"):
            origin = self.headers.get("Origin")
            if origin and not self.gate.origin_allowed(origin):
                self._send_json(403, {"error": "cross-origin request refused"})
                return
            if not self._bearer_or_controller_ok():
                return
            prefix = "inspector" if path.startswith("/inspector/") else "cdp"
            rest = path[len(f"/{prefix}/"):]
            app, _, subpath = rest.partition("/")
            if not desktop_mcp.APP_NAME_RE.fullmatch(app):
                self._send_json(400, {"error": "invalid desktop app id"})
                return
            if (self.headers.get("Upgrade") or "").lower() == "websocket":
                desktop_mcp.handle_cdp_websocket(self, self.gate.desktop_cfg, app, subpath, route.query, prefix=prefix)
            else:
                desktop_mcp.handle_cdp_http(self, self.gate.desktop_cfg, app, subpath, route.query, prefix=prefix)
            return
        if path == "/open":
            self._handle_open(urllib.parse.parse_qs(route.query))
            return
        if path.startswith("/websockify"):
            self._handle_websocket(path)
            return
        if path == "/session":
            self._handle_session(urllib.parse.parse_qs(route.query))
            return
        if not self._require_auth():
            return
        if path in ("/", "/index.html"):
            self._serve_static("index.html")
            return
        if path == "/vnc.html":
            self._handle_vnc_html(urllib.parse.parse_qs(route.query))
            return
        self._serve_static(path.lstrip("/"))

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def _read_post_body(self, max_body: int) -> bytes | None:
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            self._send_json(400, {"error": "transfer-encoding not supported"})
            return None
        raw_len = self.headers.get("Content-Length")
        try:
            length = int(raw_len or 0)
        except ValueError:
            self.close_connection = True
            self._send_json(400, {"error": "invalid content-length"})
            return None
        if length < 0 or length > max_body:
            self.close_connection = True
            self._send_json(413, {"error": "body too large"})
            return None
        if length == 0:
            return b""
        try:
            return self.rfile.read(length)
        except OSError:
            return b""

    def do_POST(self) -> None:  # noqa: N802
        route = urllib.parse.urlsplit(self.path)
        if not self.gate.host_allowed(self.headers.get("Host")):
            self.close_connection = True
            self._send_json(403, {"error": "invalid host"})
            return
        if route.path == "/mcp":
            origin = self.headers.get("Origin")
            if origin and not self.gate.origin_allowed(origin):
                self.close_connection = True
                self._send_json(403, {"error": "cross-origin request refused"})
                return
            if not self._bearer_or_controller_ok():
                self.close_connection = True
                return
            raw_body = self._read_post_body(MAX_MCP_BODY)
            if raw_body is None:
                return
            desktop_mcp.handle_mcp_jsonrpc(self, self.gate.desktop_cfg, self.gate, raw_body)
            return
        if route.path.startswith("/cdp/") or route.path.startswith("/inspector/"):
            origin = self.headers.get("Origin")
            if origin and not self.gate.origin_allowed(origin):
                self.close_connection = True
                self._send_json(403, {"error": "cross-origin request refused"})
                return
            if not self._bearer_or_controller_ok():
                self.close_connection = True
                return
            prefix = "inspector" if route.path.startswith("/inspector/") else "cdp"
            rest = route.path[len(f"/{prefix}/"):]
            app, _, subpath = rest.partition("/")
            if not desktop_mcp.APP_NAME_RE.fullmatch(app):
                self._send_json(400, {"error": "invalid desktop app id"})
                return
            raw_body = self._read_post_body(MAX_MCP_BODY)
            if raw_body is None:
                return
            desktop_mcp.handle_cdp_http(self, self.gate.desktop_cfg, app, subpath, route.query, prefix=prefix, body=raw_body)
            return
        if route.path != "/control":
            self.close_connection = True
            self._send_json(404, {"error": "not found"})
            return
        if not self._require_auth(html=False):
            self.close_connection = True
            return
        if not self.gate.origin_allowed(self.headers.get("Origin")) or \
                (self.headers.get("Sec-Fetch-Site") or "same-origin") != "same-origin":
            self.close_connection = True
            self._send_json(403, {"error": "cross-origin request refused"})
            return
        raw_body = self._read_post_body(MAX_REQUEST_BODY)
        if raw_body is None:
            return
        try:
            body = json.loads(raw_body or b"{}")
        except (ValueError, OSError):
            self._send_json(400, {"error": "invalid json"})
            return
        sid = self.gate.auth.check_sid(str(body.get("sid", "")))
        action = str(body.get("action", "")).strip().lower()
        if not sid:
            self._send_json(400, {"error": "invalid client id"})
            return
        if not hmac.compare_digest(str(body.get("csrf", "")), self.gate.auth.csrf_for(sid)):
            self._send_json(403, {"error": "bad csrf token"})
            return
        cookie_role = self.gate.auth.cookie_role(self.headers.get("Cookie")) or "v"
        if action == "take":
            if self.gate.auth.sid_role(sid) != "c" or cookie_role != "c":
                self._send_json(403, {"error": "view-only session cannot take control"})
                return
            self.gate.lease.force(sid)
            log(f"control taken by {sid.split('.')[0][:8]}")
        elif action == "release":
            self.gate.lease.release(sid)
        else:
            self._send_json(400, {"error": "unknown action"})
            return
        self._send_json(200, self._session_payload(sid, cookie_role=cookie_role))

    # -- endpoints ---------------------------------------------------------- #
    def do_PUT(self) -> None:  # noqa: N802
        route = urllib.parse.urlsplit(self.path)
        if not self.gate.host_allowed(self.headers.get("Host")):
            self.close_connection = True
            self._send_json(403, {"error": "invalid host"})
            return
        if not route.path.startswith("/cdp/") and not route.path.startswith("/inspector/"):
            self._send_json(405, {"error": "method not allowed"})
            return
        origin = self.headers.get("Origin")
        if origin and not self.gate.origin_allowed(origin):
            self.close_connection = True
            self._send_json(403, {"error": "cross-origin request refused"})
            return
        if not self._bearer_or_controller_ok():
            self.close_connection = True
            return
        prefix = "inspector" if route.path.startswith("/inspector/") else "cdp"
        rest = route.path[len(f"/{prefix}/"):]
        app, _, subpath = rest.partition("/")
        if not desktop_mcp.APP_NAME_RE.fullmatch(app):
            self._send_json(400, {"error": "invalid desktop app id"})
            return
        raw_body = self._read_post_body(MAX_MCP_BODY)
        if raw_body is None:
            return
        desktop_mcp.handle_cdp_http(self, self.gate.desktop_cfg, app, subpath, route.query, prefix=prefix, body=raw_body)

    def _handle_open(self, query: dict[str, list[str]]) -> None:
        peer = self._peer()
        if self.gate.limiter.blocked(peer):
            self._send(429, b"Too many attempts. Try again later.\n",
                       content_type="text/plain; charset=utf-8")
            return
        token = (query.get("token") or [""])[0]
        if not self.gate.auth.verify_token(token):
            locked = self.gate.limiter.fail(peer)
            time.sleep(0.25)
            log(f"rejected token exchange from {peer}")
            self._send(401, b"Invalid or expired token.\n",
                       content_type="text/plain; charset=utf-8")
            if locked:
                log(f"locked out {peer} after repeated token failures")
            return
        self.gate.limiter.reset(peer)
        wants_control = (query.get("role") or [""])[0].lower() != "view"
        cookie_role = "c" if wants_control else "v"
        sid = self.gate.auth.new_sid(cookie_role)
        # The lease is only taken by a real WebSocket connection: an HTTP-only
        # visit (curl, prefetch, a link preview) must never demote a live window.
        controller = wants_control and self.gate.lease.owner() is None
        params = {
            "autoconnect": "true",
            "view_only": "false" if controller else "true",
            "resize": "remote" if controller else "scale",
            "reconnect": "true",
            "reconnect_delay": "1500",
            "vd_sid": sid,
            "path": f"websockify/{sid}",
        }
        location = "/vnc.html?" + urllib.parse.urlencode(params)
        log(f"session issued to {peer} role={'control' if controller else 'view'}")
        # Do not downgrade an existing controller cookie in the same browser when
        # opening a secondary `--view-only` tab; its `vd_sid` stays `v`-scoped.
        existing_role = self.gate.auth.cookie_role(self.headers.get("Cookie"))
        effective_cookie_role = "c" if (cookie_role == "c" or existing_role == "c") else "v"
        self._send(302, b"", extra=[
            ("Location", location),
            ("Set-Cookie", self.gate.auth.cookie_header(role=effective_cookie_role)),
        ])

    def _handle_vnc_html(self, query: dict[str, list[str]]) -> None:
        cookie_role = self.gate.auth.cookie_role(self.headers.get("Cookie")) or "v"
        if query.get("vd_sid"):
            checked = self.gate.auth.check_sid(query["vd_sid"][0])
            if checked and not (cookie_role == "v" and self.gate.auth.sid_role(checked) == "c"):
                self._serve_static("vnc.html")
                return
        sid_role = "v" if (cookie_role == "v" or (query.get("role") or [""])[0].lower() == "view") else "c"
        sid = self.gate.auth.new_sid(sid_role)
        controller = sid_role == "c" and self.gate.lease.owner() is None
        params = {k: v[0] for k, v in query.items()}
        params["autoconnect"] = "true"
        params["vd_sid"] = sid
        params["path"] = f"websockify/{sid}"
        # Explicit state beats whatever localStorage kept from an earlier role.
        params["view_only"] = "false" if controller else "true"
        params["resize"] = params.get("resize", "remote") if controller else "scale"
        self._send(302, b"", extra=[("Location", "/vnc.html?" + urllib.parse.urlencode(params)),
                                    ("Set-Cookie", self.gate.auth.cookie_header(role=cookie_role))])

    def _session_payload(self, sid: str, *, cookie_role: str = "c") -> dict:
        can_control = self.gate.auth.sid_role(sid) == "c" and cookie_role == "c"
        owner = self.gate.lease.owner()
        if owner is None and can_control and self.gate.lease.claim(sid):
            owner = sid
        return {
            "sid": sid,
            "role": "controller" if owner == sid else "viewer",
            "can_control": can_control,
            "controller": bool(owner),
            "csrf": self.gate.auth.csrf_for(sid),
            "clients": self.gate.stats["clients"],
        }

    def _handle_session(self, query: dict[str, list[str]]) -> None:
        if not self._require_auth(html=False):
            return
        cookie_role = self.gate.auth.cookie_role(self.headers.get("Cookie")) or "v"
        raw_sid = (query.get("vd_sid") or [""])[0]
        sid = self.gate.auth.check_sid(raw_sid)
        if not sid:
            self._send_json(400, {"error": "missing or invalid client id"})
            return
        self._send_json(200, self._session_payload(raw_sid, cookie_role=cookie_role))

    # -- static assets ------------------------------------------------------ #
    def _serve_static(self, relative: str) -> None:
        base = self.gate.cfg.web_root.resolve()
        roots = [base] + [root.resolve() for root in self.gate.cfg.asset_roots]
        rel = pathlib.PurePosixPath(relative)
        if rel.is_absolute() or any(part in ("..", "") for part in rel.parts):
            self._send(404, b"Not found\n", content_type="text/plain; charset=utf-8")
            return
        target = (base / rel).resolve()
        if not any(target == root or root in target.parents for root in roots):
            self._send(404, b"Not found\n", content_type="text/plain; charset=utf-8")
            return
        if not target.is_file():
            self._send(404, b"Not found\n", content_type="text/plain; charset=utf-8")
            return
        try:
            data = target.read_bytes()
        except OSError:
            self._send(404, b"Not found\n", content_type="text/plain; charset=utf-8")
            return
        self._send(200, data, content_type=STATIC_MIME.get(target.suffix.lower(), "application/octet-stream"),
                   cache="no-cache")

    # -- websocket ---------------------------------------------------------- #
    def _handle_websocket(self, path: str) -> None:
        if not self._require_auth():
            return
        if not self.gate.origin_allowed(self.headers.get("Origin")):
            self._send(403, b"Cross-origin WebSocket refused\n",
                       content_type="text/plain; charset=utf-8")
            return
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or (self.headers.get("Upgrade") or "").lower() != "websocket":
            self._send(400, b"Expected a WebSocket upgrade\n", content_type="text/plain; charset=utf-8")
            return
        sid = ""
        if path.count("/") >= 2:
            sid = self.gate.auth.check_sid(path.rsplit("/", 1)[-1]) or ""
        if not sid:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            sid = self.gate.auth.check_sid((query.get("vd_sid") or [""])[0]) or ""
        if not sid:
            self._send(403, b"Missing signed client id\n", content_type="text/plain; charset=utf-8")
            return
        try:
            upstream = self.gate.connect_upstream()
        except OSError as exc:
            log(f"upstream unavailable: {exc}")
            self._send(503, b"VNC server unavailable\n", content_type="text/plain; charset=utf-8")
            return

        cookie_role = self.gate.auth.cookie_role(self.headers.get("Cookie")) or "v"
        can_control = self.gate.auth.sid_role(sid) == "c" and cookie_role == "c"
        controller = can_control and self.gate.lease.claim(sid)
        handshake = ServerHandshake()
        upstream_lock = threading.Lock()

        def send_upstream(data: bytes) -> None:
            with upstream_lock:
                try:
                    upstream.sendall(data)
                except OSError:
                    pass

        flt = ClientFilter(
            owns_input=lambda: can_control and self.gate.lease.is_owner(sid),
            resize_min_interval=self.gate.cfg.resize_interval,
            on_deferred_resize=send_upstream,
        )
        self.gate.bump_stat("clients", 1)
        log(f"ws connect {self._peer()} role={'controller' if controller else 'viewer'}")

        self.close_connection = True
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", ws_accept(key))
        offered = self.headers.get("Sec-WebSocket-Protocol")
        if offered:
            self.send_header("Sec-WebSocket-Protocol", offered.split(",")[0].strip())
        self.end_headers()
        self.wfile.flush()
        try:
            self.connection.settimeout(self.gate.cfg.idle_timeout)
        except OSError:
            pass

        stop = threading.Event()
        lock = threading.Lock()

        def pump_upstream() -> None:
            try:
                while not stop.is_set():
                    data = upstream.recv(65536)
                    if not data:
                        break
                    if not handshake.done:
                        handshake.feed(data)
                    with lock:
                        self.connection.sendall(ws_frame(0x2, data))
            except (OSError, ConnectionError):
                pass
            finally:
                stop.set()

        reader_thread = threading.Thread(target=pump_upstream, name="gate-up", daemon=True)
        reader_thread.start()

        ws = WsReader(self.rfile)
        try:
            while not stop.is_set():
                opcode, payload = ws.read()
                if opcode == 0x8:
                    break
                if opcode == 0x9:
                    with lock:
                        self.connection.sendall(ws_frame(0xA, payload))
                    continue
                if opcode == 0xA:
                    continue
                if opcode != 0x2:
                    raise WsProtocolError("only binary frames are supported")
                if handshake.failed:
                    raise WsProtocolError("unparseable RFB handshake")
                if handshake.done:
                    payload = flt.feed(payload)
                    if flt.desync:
                        raise WsProtocolError("RFB framing lost")
                    if not payload:
                        continue
                with upstream_lock:
                    upstream.sendall(payload)
        except (WsProtocolError, ConnectionError, OSError, socket.timeout) as exc:
            if isinstance(exc, WsProtocolError):
                log(f"ws protocol error: {exc}")
        finally:
            stop.set()
            flt.close()
            self.gate.bump_stat("clients", -1)
            self.gate.lease.release(sid)
            dropped = sum(flt.dropped.values())
            if dropped:
                self.gate.bump_stat("dropped", dropped)
                log(f"role={'controller' if controller else 'viewer'} blocked {flt.dropped}")
            try:
                with lock:
                    self.connection.sendall(ws_frame(0x8, struct.pack("!H", 1000)))
            except OSError:
                pass
            try:
                upstream.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                upstream.close()
            except OSError:
                pass
            reader_thread.join(timeout=3)
            log(f"ws close {self._peer()}")


class GateServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:
        # Browsers close sockets mid-request all the time (tab closed, resize
        # reconnect); that is not worth a traceback in the operator log.
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError, socket.timeout)):
            return
        log(f"connection error from {client_address}: {exc!r}")


def main(argv: list[str]) -> int:
    if len(argv) > 1 and argv[1] in {"-h", "--help"}:
        print(__doc__)
        return 0
    # --bind/--port override the env defaults and, just as importantly, put the
    # port on the command line so several display stacks can scope their own
    # gateway process (status, stop) without touching each other.
    args = {}
    rest = argv[1:]
    while rest:
        key = rest.pop(0)
        if key in {"--bind", "--port"} and rest:
            args[key.lstrip("-")] = rest.pop(0)
        else:
            log(f"ignoring unknown argument {key!r}")
    if "bind" in args:
        os.environ["VD_GATE_BIND"] = args["bind"]
    if "port" in args:
        os.environ["VD_GATE_PORT"] = args["port"]
    cfg = GateConfig()
    if not cfg.web_root.is_dir():
        log(f"noVNC web root not found: {cfg.web_root}")
        return 2
    gate = Gate(cfg)
    handler = type("BoundGateHandler", (GateHandler,), {"gate": gate})
    try:
        httpd = GateServer((cfg.bind, cfg.port), handler)
    except OSError as exc:
        log(f"cannot bind {cfg.bind}:{cfg.port}: {exc}")
        return 1
    log(f"listening on {cfg.bind}:{cfg.port} -> {cfg.upstream} (token auth required)")
    try:
        httpd.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
