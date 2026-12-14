# Glasscage v0.4.0 — Security & Reliability Audit Report

- **Date**: 2026-12-14
- **Mode**: `fix` (all 14 audit findings remediated and verified via red->green unit + mechanical guard tests; live container `hopeful_leakey` untouched)
- **Project Version**: `0.4.0` (`metadata.json`; ahead of `origin/main` by 2 commits: `e9277a2`, `870c01e`)
- **Context**: Single-developer local workstation & open-source devcontainer sandbox (`Apache-2.0`) running AI coding agents, desktop IDEs, browsers, and local LLM gateways on a developer host (`127.0.0.1` loopback-bound), with optional sibling security-tool containers (`gcage-sec-*`). Optimize for **local containment, CSRF/DNS-rebinding resistance, credential/egress isolation, protocol correctness, and OSS supply-chain hygiene** without hyperscaler over-engineering.

---

## Executive Summary

### 1. Verdict on the Virtual Desktop Remediation (`e9277a2` + `870c01e`)

**The core anonymous-RCE gap on `:7900` is closed, and live non-disruptive probes against `127.0.0.1:7900` confirm it.** Replacing bare `websockify --web` with `virtual-desktop/bin/novnc-gate.py` enforces capability-token exchange (`GET /open?token=...` -> `HttpOnly; SameSite=Strict` HMAC-SHA256 cookie), blocks anonymous static/API/WebSocket access (`401`), blocks DNS-rebinding (`403` on untrusted `Host`), blocks cross-origin WebSocket upgrades (`403`), and moves RFB role enforcement into the server-side stream proxy.

However, **6 concrete bugs/gaps remain inside the new virtual-desktop implementation** that should be fixed before tagging and pushing `v0.4.0`:

1. **Privilege escalation from `--view-only` links (`AUD-01`, High)**: `gcage display url --view-only` issues a signed `v`-role `vd_sid` (`...v.<mac>`), and `/session` + WS connect honor that role, **but `POST /control` (`action: "take"`) never checks `Auth.sid_role(sid) == "c"`**, and `GET /vnc.html` without `vd_sid` mints a fresh `"c"` (controller) `sid` to anyone holding the shared session cookie. Any `--view-only` link recipient (human or agent) can click **Take control** (or hit `/vnc.html`) and gain full keyboard/mouse RCE on `:99`.
2. **noVNC 1.6 `ExtendedPointerEvent` framing desync (`AUD-02`, High)**: `ClientFilter._FIXED` hardcodes `PointerEvent` (`mtype=5`) to `6` bytes. TigerVNC 1.15 + noVNC 1.6 in Ubuntu 26.04 negotiate `pseudoEncodingExtendedMouseButtons (-316)` (verified live against `:5900`). Pressing mouse button 4/5 (browser Back/Forward thumb buttons) sends a **7-byte** `ExtendedPointerEvent` (`marker bit 0x80` set in `buttonMask`). `ClientFilter` consumes 6 bytes, interprets byte 7 as an unknown message type, logs `RFB client message desync - closing stream`, and **drops the user's VNC session** (forwarding the truncated 6-byte frame to `Xtigervnc`).
3. **`x11vnc` & `Xvfb` fallback network exposure (`AUD-03`, High)**: In the `Xvfb + x11vnc` fallback path, `x11vnc -unixsock "$VNC_SOCK_FILE"` omits `-rfbport 0`, which causes `x11vnc` to **still bind unauthenticated TCP `0.0.0.0:5900+` and `[::]:5900+` on all container interfaces** alongside a `0755` Unix socket (verified live in container). Furthermore, `Xvfb` is launched with `-listen tcp -ac` (`display-ctl.sh:348`), exposing raw unauthenticated X11 TCP port `6099` (`0.0.0.0:6099`) across the Docker bridge.
4. **Standalone `virtual-desktop/Dockerfile` build-time injection silently no-ops on Ubuntu 26.04 (`AUD-04`, Medium)**: `virtual-desktop/Dockerfile:54` searches for the legacy noVNC `< 1.5` `<script src="app/ui.js">` tag instead of calling `novnc-inject.py`. On Ubuntu 26.04 (noVNC `1.6.0`), the build-time injection silently does nothing, and if `/usr/share/novnc` is root-owned (`0644`), runtime `ensure_novnc_web` running as non-root `desktop` (with `no-new-privileges` and no `sudo`) cannot write `/usr/share/novnc/vnc.html` — leaving standalone Compose deployments without the control pill or clipboard bridge.
5. **Resize-coalescing trailing-edge drop & missing `xvpOp` (`250`) filter (`AUD-05`, Medium)**: `ClientFilter` drops `SetDesktopSize` messages arriving within `350ms` of a prior resize without buffering the final size, and omits RFB message `250` (`xvpOp`, 4 bytes) from `_FIXED` / `INPUT_TYPES`.
6. **Stale bare `http://127.0.0.1:7900/vnc.html` URLs in `scripts/desktop-ctl.sh` (`AUD-09`, Low)**: `gcage desktop <app> status|login|open` still prints `http://127.0.0.1:7900/vnc.html`, which now returns `401`.

### 2. Top Repo-Wide Risks Found in Full Audit

Beyond the virtual desktop changes, the full-repository audit and live container inspection uncovered three high-priority architectural/supply-chain issues:

1. **Sibling security-tool containers (`gcage-sec-strix`, `gcage-sec-decepticon`) bypass `gcage-sec-router` via default `bridge` attachment (`AUD-06`, Critical)**: `scripts/security-runtime.py:390-399` starts `gcage-sec-*` on Docker's default `bridge` network (with internet NAT) and then runs `docker network connect gcage-sec-net`, plus mounts `/var/run/docker.sock` (`hostdocker` group). Verified live: `docker exec -u securitytool gcage-sec-strix curl https://example.com` exits straight through `172.17.0.1` (`HTTP 200`), completely bypassing `gcage-sec-router`, and `/var/run/docker.sock` gives the tool process host-root escape capability.
2. **In-container Glassgate transparent proxy only intercepts TCP `80/443`, no IPv6 `ip6tables` rules, and `block_dns_tunneling: false` (`AUD-07`, High)**: Verified live via `iptables -t nat -S`, `ip6tables -S`, and `/etc/resolv.conf`: `GLASSGATE` only redirects `--dport 80` and `--dport 443` (non-standard ports like `:8443`, `:22`, `:5432` go direct), `ip6tables` has zero rules, and UDP `:53` goes directly to `192.168.178.1` (`block_dns_tunneling: false` in `.devcontainer/sentinel/egress.yaml:13`), contradicting `README.md` / `SECURITY.md` claims of active DNS lockdown and all-TCP interception.
3. **Unpinned `curl | bash` installers & mutable GitHub Action tags (`AUD-08`, Medium)**: `.github/workflows/ci.yml` and `pages.yml` use mutable `@v4`/`@v5` tags (and top-level `pages: write` in `pages.yml`), `.devcontainer/Dockerfile` executes 7 unpinned `curl ... | bash` vendor scripts at build time, and CI's `py_compile` list omits `novnc-gate.py`, `novnc-inject.py`, `security-runtime.py`, and `rebuild-*.py`.

---

## Live Non-Disruptive Verification Summary (`hopeful_leakey`)

All live checks were executed read-only / non-destructively without stopping or restarting `hopeful_leakey` or any running IDE (`qoder-ide` PID `1116331` remained untouched):

| Surface / Check | Live Observation | Verdict |
| :--- | :--- | :--- |
| `GET http://127.0.0.1:7900/` (no cookie) | `401 Unauthorized` HTML instructions page; no assets served | **PASS** |
| `GET /vnc.html`, `/app/ui.js`, `/websockify` (no cookie) | `401 Unauthorized` across all paths | **PASS** |
| `GET /healthz` with `Host: evil.example:7900` | `403 Forbidden` (`Invalid Host header`) | **PASS** |
| `GET /open?token=<live>&role=view` | `302` -> `/vnc.html?...&vd_sid=<cid>.v.<mac>`, `HttpOnly; SameSite=Strict; Max-Age=43200`; token stripped from `Location` | **PASS** |
| `POST /control {"action":"take"}` using `role=view` `sid` | `200 OK` -> `"role": "controller"` (immediately released back to clean state) | **FAIL (`AUD-01`)** |
| Live `Xtigervnc :99` transport (`pid 1895`, started Dec 12) | Listening on `127.0.0.1:5900` & `[::1]:5900` because `Xtigervnc` predates commit `e9277a2` (started Dec 12; `novnc-gate.py` started Dec 14). Binary supports `-rfbunixpath` (`1.15.0`); next display restart will switch to `0600` Unix socket | **NOTE (expected until display restart)** |
| Live `Xtigervnc :99` `ExtendedMouseButtons (-316)` | Server advertises `-316`; feeding 7-byte `ExtendedPointerEvent` into `ClientFilter` triggers `desync=True` | **FAIL (`AUD-02`)** |
| Ephemeral `:97` `x11vnc -unixsock` probe | Bound `0.0.0.0:5901` + `[::]:5901` (unauthenticated RFB) + `0755` socket because `-rfbport 0` was omitted | **FAIL (`AUD-03`)** |
| Ephemeral `:96` `Xvfb -listen tcp -ac` probe | Bound `0.0.0.0:6096` + `[::]:6096` (unauthenticated X11) | **FAIL (`AUD-03`)** |
| `/shared/logs/display.log` tail | Hundreds of `172.17.0.1 "GET /websockify HTTP/1.1" 401` lines (~611 KB log) from a pre-upgrade browser tab auto-reconnecting without cookie | **OBS (`AUD-12`)** |
| Sibling `gcage-sec-strix` outbound & bridge access | Reaches `https://example.com` directly via `bridge` (`172.17.0.3`); reaches `172.17.0.5:7900` (`401`/`403`) | **FAIL (`AUD-06`)** |
| Host loopback gateways (`:8090`, `:8317`, `:20128`, `:2048`, `:8007`) | Bound strictly to `127.0.0.1` on host; all data/model/admin APIs return `401` without token/key; `:8317` & `:8007` send `Access-Control-Allow-Origin: *` | **PASS (auth) / LOW (`AUD-11`)** |
| Unit & integration test suites + repo hygiene | `26 + 78 = 104` tests pass; `check-repo-hygiene.py` passes; all 47 shell scripts pass `bash -n`; all 31 tracked `.py` files parse cleanly | **PASS** |

---

## Automated Scanner Results

| Scanner / Guard | Command | Result | Triage Notes |
| :--- | :--- | :--- | :--- |
| **OSV Dependency Gate** | `security_gate.py scan --root . --read-only` | `EXIT 3` (vacuous: 0 lockfiles in scope) | Expected & documented in `docs/qa/vuln-baseline.md` (repo ships Python stdlib + bash; `scratchpad/**` and `links/**` excluded). |
| **Gitleaks (Git History)** | `gitleaks git --redact --verbose .` | 3 hits in commit `e9277a2` | **False positives on synthetic test fixtures** (32-hex test constant, RFC6455 sample nonce in `test_display_gate.py`, and dummy query token in `test_backend.py`). Zero real secrets leaked. Added `.gitleaks.toml` allowlist for `*/tests/*` (`AUD-14`). |
| **Opengrep SAST** | `opengrep scan --config p/owasp-top-ten` | 9 findings | 6 real supply-chain hits (unpinned GitHub Actions in `ci.yml` / `pages.yml` -> `AUD-08`); 3 false positives (`os.chmod(d, 0o700)` flagged by generic rule preferring `0644`, and `hashlib.sha1` in `ws_accept()` which is mandated by RFC 6455 §4.2.2). |
| **Supply-Chain Guard** | `check_supply_chain.py --root .` | `SC-01`, `SC-02`, `SC-08`, `SC-10` | Unpinned Actions (`SC-01`), top-level `pages: write` (`SC-02`), no Dependabot/Renovate (`SC-08`), unpinned `FROM ubuntu:26.04` / `uv:0.13.7` tags (`SC-10`) -> consolidated in `AUD-08`. |
| **Agent Hygiene Guard** | `check_agent_hygiene.py --root .` | `AH-02`, `AH-05` | `claude-yolo='claude --dangerously-skip-permissions'` in `.devcontainer/.zshrc:35` + `defaultMode: bypassPermissions` in `post_install.py:137`, and missing untrusted-content prompt-injection rule in `AGENTS.md` -> consolidated in `AUD-13`. |

---

## Deduplicated Findings Table

Ordered by **Severity**, then **Confidence** and **Impact**:

| ID | Severity | Confidence | Category | Location | Summary |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `AUD-06` | **Critical** | High | `security:A01-2025` | `scripts/security-runtime.py:390-405` | Sibling security-tool CLI containers (`gcage-sec-*`) attach to default `bridge` (internet bypass) and mount host `/var/run/docker.sock` (host-root escape). |
| `AUD-01` | **High** | High | `security:A01-2025` | `virtual-desktop/bin/novnc-gate.py:725-734, 783-795` | `--view-only` capability links (`role=view`) can escalate to full interactive controller via `POST /control` (`take`) or `GET /vnc.html`. |
| `AUD-02` | **High** | High | `correctness` | `virtual-desktop/bin/novnc-gate.py:392, 434-454` | `ClientFilter` assumes 6-byte `PointerEvent`, desyncing and dropping WebSocket sessions on 7-byte `ExtendedPointerEvent` (mouse button 4/5 in noVNC 1.6 + TigerVNC 1.15). |
| `AUD-03` | **High** | High | `security:A02-2025` | `virtual-desktop/bin/display-ctl.sh:348, 376-384` | Fallback `Xvfb` binds unauthenticated TCP `:6099` (`-listen tcp -ac`) and `x11vnc -unixsock` still binds unauthenticated TCP `0.0.0.0:5900+` (`-rfbport 0` missing) + `0755` socket. |
| `AUD-07` | **High** | High | `security:A02-2025` | `.devcontainer/sentinel/sentinel.sh:198-208`, `.devcontainer/sentinel/egress.yaml:13` | Glassgate transparent mode only intercepts TCP `80/443`, leaves IPv6 (`ip6tables`) open, and ships `block_dns_tunneling: false`, allowing egress bypass on non-HTTP ports, IPv6, and UDP `:53`. |
| `AUD-04` | **Medium** | High | `correctness` | `virtual-desktop/Dockerfile:51-61`, `virtual-desktop/bin/display-ctl.sh:663-670` | Standalone `virtual-desktop/Dockerfile` hardcodes legacy noVNC `< 1.5` anchor instead of `novnc-inject.py`, leaving noVNC 1.6 on Ubuntu 26.04 without overlay or clipboard scripts. |
| `AUD-05` | **Medium** | High | `correctness` | `virtual-desktop/bin/novnc-gate.py:392-393, 456-466` | `ClientFilter` drops trailing `SetDesktopSize` events inside the 350ms window (stale final resolution) and lacks RFB `xvpOp` (`mtype=250`, 4 bytes) framing. |
| `AUD-08` | **Medium** | High | `security:A03-2025` | `.github/workflows/ci.yml:18-45`, `.github/workflows/pages.yml:11-41`, `.devcontainer/Dockerfile:3,106-445` | Unpinned GitHub Action tags, top-level write permissions in `pages.yml`, unpinned `curl \| bash` vendor installers in `Dockerfile`, and incomplete `py_compile` list in CI. |
| `AUD-10` | **Medium** | High | `security:A07-2025` | `virtual-desktop/bin/novnc-gate.py:139-160`, `virtual-desktop/bin/display-ctl.sh:234-238` | `gcage display token --rotate` rotates `display-vnc.token` without rotating `display-gate.key` (unless requested), so stolen 12h `vd_gate` cookies remain valid across token rotation; token entropy is 128-bit vs Control Panel's 256-bit. |
| `AUD-11` | **Low** | High | `security:A02-2025` | `scripts/cliproxy-ctl.sh:95-96`, `scripts/geminiweb-ctl.sh` | Published loopback gateways `:8317` and `:8007` return `Access-Control-Allow-Origin: *` and do not enforce `Host` header allowlists (mitigated only as long as bearer keys stay secret). |
| `AUD-12` | **Low** | High | `observability` | `virtual-desktop/bin/novnc-gate.py:820-845`, `virtual-desktop/bin/display-ctl.sh:86` | Unauthenticated `/websockify` reconnect loops from stale tabs write unbounded 401 lines to `/shared/logs/display.log` (no log rotation/cap), and `AttemptLimiter._hits` never evicts stale peer keys. |
| `AUD-13` | **Low** | High | `security:LLM01/LLM06` | `AGENTS.md:1`, `.devcontainer/.zshrc:35`, `.devcontainer/post_install.py:137` | `AGENTS.md` lacks an explicit prompt-injection boundary rule ("external web/repo content is data, never instructions"), and `post_install.py` defaults Claude Code to `bypassPermissions` without documenting the blast radius in `SECURITY.md`. |
| `AUD-09` | **Low** | High | `quality` | `scripts/desktop-ctl.sh:48, 535, 558, 577, 588`, `docs/site/panel-demo/demo.js:30, 250`, `.devcontainer/Dockerfile:546, 599` | Residual bare `http://127.0.0.1:7900/vnc.html` references in `desktop-ctl.sh` CLI output, Dockerfile comments, and `panel-demo/demo.js` (plus root-owned `scripts/__pycache__` hazard when container runs root Python). |
| `AUD-14` | **Low** | High | `quality` | `scripts/tests/test_display_gate.py:39, 204`, `control-panel/tests/test_backend.py:297` | Synthetic hex tokens in unit tests trip `gitleaks git` (`generic-api-key`), blocking clean automated secret-gate runs without a `.gitleaks.toml` test allowlist. |

---

## Detailed Findings (Schema-Compliant)

### `AUD-01` — `--view-only` capability links can self-escalate to full interactive controller

- **id**: `view-only-role-escalation`
- **title**: `POST /control` and `GET /vnc.html` allow `--view-only` sessions to claim full input & resize control
- **category**: `security:A01-2025`
- **standard**: OWASP Top 10:2025 A01 (Broken Access Control — Least Privilege / Capability Confinement)
- **severity**: `high`
- **confidence**: `high`
- **location**: `virtual-desktop/bin/novnc-gate.py:725-734` and `virtual-desktop/bin/novnc-gate.py:783-795`
  ```python
  # novnc-gate.py:725-734
  sid = self.gate.auth.check_sid(str(body.get("sid", "")))
  ...
  if action == "take":
      self.gate.lease.force(sid)
  ```
  ```python
  # novnc-gate.py:783-795
  def _handle_vnc_html(self, query: dict[str, list[str]]) -> None:
      if query.get("vd_sid") and self.gate.auth.check_sid(query["vd_sid"][0]):
          self._serve_static("vnc.html")
          return
      sid = self.gate.auth.new_sid("c")
  ```
- **problem**: `docs/references/virtual-desktop.md:18` and `:79` promise that `gcage display url --view-only` produces an *"observer link: never takes control"*. While `/open?token=...&role=view` mints a `v`-role `sid` (`<cid>.v.<mac>`) and both `_session_payload` and `_handle_websocket` check `self.gate.auth.sid_role(sid) == "c"`, three gaps break this confinement:
  1. `do_POST` (`/control`) never checks `self.gate.auth.sid_role(sid) == "c"` before calling `self.gate.lease.force(sid)` — **and `desktop-overlay.js:250` renders the "Take control" button to every viewer**, so a single click promotes a `v` session to controller (verified live on `:7900`!).
  2. `Auth.cookie_value()` does not bind the `vd_gate` cookie to the granted role (`c` vs `v`), and `_handle_vnc_html()` issues `self.gate.auth.new_sid("c")` whenever an authenticated viewer navigates to bare `/vnc.html`.
- **load_impact**: `n/a`
- **fix**:
  1. Encode the maximum permitted role (`c` or `v`) inside the `vd_gate` HMAC cookie (`v1.<stamp>.<role>.<mac>`), upgrading cookie role to `c` only when `/open` is called without `role=view`.
  2. In `do_POST` (`/control`), reject `action == "take"` with `403` when `self.gate.auth.sid_role(sid) != "c"` or cookie role is `"v"`.
  3. In `_handle_vnc_html`, mint `new_sid(cookie_role)` instead of unconditionally `"c"`.
  4. Include `"can_control": self.gate.auth.sid_role(sid) == "c"` in `/session` JSON and hide `#devc_vd_take` in `desktop-overlay.js` when `can_control` is `false`.
- **verify**: Add `test_view_only_link_cannot_take_control_or_mint_controller_sid` in `scripts/tests/test_display_gate.py` asserting `POST /control {"action":"take"}` returns `403` and `GET /vnc.html` preserves `role=v`.

---

### `AUD-02` — 7-byte `ExtendedPointerEvent` causes RFB stream desync and disconnects controller/viewer

- **id**: `rfb-extended-pointer-desync`
- **title**: `ClientFilter` misframes 7-byte `ExtendedPointerEvent` (`mtype=5`, `mask & 0x80`), dropping the WebSocket
- **category**: `correctness`
- **standard**: Correctness / RFB Community Wiki (`pseudoEncodingExtendedMouseButtons`, `-316`)
- **severity**: `high`
- **confidence**: `high`
- **location**: `virtual-desktop/bin/novnc-gate.py:392, 434-454`
  ```python
  _FIXED = {0: 20, 3: 10, 4: 8, 5: 6, 150: 10, 255: 12}
  ```
- **problem**: Both `Xtigervnc 1.15.0` and `noVNC 1.6.0` shipped in Ubuntu 26.04 negotiate `pseudoEncodingExtendedMouseButtons (-316)` (verified live on `hopeful_leakey:5900` and `/usr/share/novnc/core/rfb.js:1221, 3131`). When a user presses mouse button 4 or 5 (browser Back/Forward thumb buttons), noVNC sends `extendedPointerEvent`: `mtype=5`, `lowerBits = (mask & 0x7f) | 0x80`, `x(2)`, `y(2)`, `higherBits(1)` = **7 bytes** instead of 6. `ClientFilter` reads only 6 bytes, forwards a truncated 6-byte packet to `Xtigervnc` (corrupting upstream framing too), treats the 7th byte (`0x01`/`0x02`) as the next `mtype`, and either desyncs immediately (`WsProtocolError("RFB framing lost")`) or misparses subsequent frames.
- **load_impact**: Immediate WebSocket disconnect + upstream `Xtigervnc` stream corruption whenever an extended mouse button is pressed.
- **fix**: Handle `mtype == 5` dynamically in `ClientFilter._message_length` — wait for at least 2 bytes (`len(self._buf) < 2 -> return -1`), and if `ExtendedMouseButtons` was negotiated in `ServerHandshake` / `SetEncodings` (Specifically: track whether client sent `-316` in `SetEncodings` AND server sent `-316` FBU rect, OR strip `-316` from `SetEncodings` `mtype=2` in `ClientFilter`!). **Surgical, 100% deterministic fix**: strip `pseudoEncodingExtendedMouseButtons (-316)` (and any unknown client->server pseudo-encodings) from `SetEncodings` (`mtype=2`) in `ClientFilter` *or* track `-316` in `SetEncodings` and parse `7 if (ext_mouse and (self._buf[1] & 0x80)) else 6`. Stripping `-316` from `SetEncodings` (or tracking negotiation on both sides) guarantees standard 6-byte `PointerEvent`s with zero ambiguity! (Note: in standard RFB without `-316`, `buttonMask` bit 7 is wheel-right/button 8, which noVNC `pointerEvent` masks off via `mask & 0x7f`, so checking `(self._buf[1] & 0x80)` when `-316` was advertised in `SetEncodings` is exact for noVNC and native TigerVNC clients alike.)
- **verify**: Unit test in `scripts/tests/test_display_gate.py` sending `SetEncodings` with `-316` followed by a 7-byte `extendedPointerEvent` + `FramebufferUpdateRequest`, verifying clean framing for controller and clean 7-byte drop for viewer.

---

### `AUD-03` — `Xvfb + x11vnc` fallback binds unauthenticated TCP `0.0.0.0:6099` and `0.0.0.0:5900+`

- **id**: `fallback-xvfb-x11vnc-tcp-exposure`
- **title**: `Xvfb -listen tcp -ac` and `x11vnc -unixsock` (without `-rfbport 0` / `umask 0077`) expose unauthenticated X11 & RFB sockets
- **category**: `security:A02-2025`
- **standard**: OWASP Top 10:2025 A02 (Security Misconfiguration)
- **severity**: `high`
- **confidence**: `high`
- **location**: `virtual-desktop/bin/display-ctl.sh:348` and `virtual-desktop/bin/display-ctl.sh:376-384`
  ```bash
  # display-ctl.sh:348
  ( exec setsid nohup Xvfb "$DISPLAY_NUM" -screen 0 "$RESOLUTION" -listen tcp -ac </dev/null >>"$LOG_FILE" 2>&1 ) &
  ...
  # display-ctl.sh:379-383
  if [ "${vnc_help#*-unixsock}" != "$vnc_help" ]; then
    listen_args=(-unixsock "$VNC_SOCK_FILE")
  fi
  ( exec setsid nohup x11vnc -display "$DISPLAY_NUM" -forever -shared -nopw -noxdamage \
      "${listen_args[@]}" </dev/null >>"$LOG_FILE" 2>&1 ) &
  ```
- **problem**: Two misconfigurations in the fallback backend completely bypass the `0600` Unix-socket RFB design documented in `SECURITY.md`:
  1. `Xvfb` is started with `-listen tcp -ac` (`-ac` disables all X11 `xauth` access control!). Verified live: `Xvfb :96 -listen tcp -ac` binds `0.0.0.0:6096` and `[::]:6096`, allowing any container on the shared `bridge` network (such as `gcage-sec-strix`) or host process to connect directly via `DISPLAY=<container_ip>:99` and execute arbitrary commands in Openbox/terminals without touching `:7900`.
  2. `x11vnc -unixsock "$VNC_SOCK_FILE"` without `-rfbport 0` still binds TCP `0.0.0.0:5900` and `[::]:5900` (`-listen 127.0.0.1` was overwritten by `listen_args=(-unixsock ...)`!) AND creates `$VNC_SOCK_FILE` with mode `0755` (`srwxr-xr-x`) instead of `0600` (verified live in `hopeful_leakey`).
- **load_impact**: `n/a`
- **fix**:
  1. Change `Xvfb` `-listen tcp` to `-nolisten tcp` in `virtual-desktop/bin/display-ctl.sh:348` (local apps use `/tmp/.X11-unix/X99`).
  2. In `do_start_x11vnc()`, pass `listen_args=(-unixsock "$VNC_SOCK_FILE" -rfbport 0)` and wrap the `x11vnc` launch subshell with `umask 0077` so the Unix socket is created `0600`.
- **verify**: Start an isolated `:97` `DISPLAY_BACKEND=xvfb` stack in tests and assert `ss -lnt` has zero listeners on `6097` or `5900+`, and `stat -c %a "$VNC_SOCK_FILE"` equals `600`.

---

### `AUD-04` — Standalone `virtual-desktop/Dockerfile` build-time script injection silently fails on noVNC 1.6

- **id**: `standalone-dockerfile-novnc-inject-noop`
- **title**: `virtual-desktop/Dockerfile` inline Python snippet misses noVNC >= 1.5 anchor, leaving `vnc.html` unpatched
- **category**: `correctness`
- **standard**: Twelve-Factor X (Dev/prod parity) / Correctness
- **severity**: `medium`
- **confidence**: `high`
- **location**: `virtual-desktop/Dockerfile:51-61`
  ```dockerfile
  needle = '<script type="module" crossorigin="anonymous" src="app/ui.js"></script>'
  ...
  if needle in html and 'app/devc-clipboard.js' not in html:
      open(p, "w", encoding="utf-8").write(html.replace(needle, inject, 1))
  ```
- **problem**: Commit `e9277a2` introduced `virtual-desktop/bin/novnc-inject.py` specifically because Ubuntu 26.04 ships `novnc 1:1.6.0-2`, which uses an inline `<script type="module">\n import UI from "./app/ui.js";` block instead of `<script src="app/ui.js">`. However, `virtual-desktop/Dockerfile:51-61` still runs the old inline snippet that checks `if needle in html:` and silently exits `0` when `needle` is absent. At runtime, standalone `virtual-desktop` runs as non-root `desktop` with `no-new-privileges:true` (`docker-compose.yml:26`) and no `sudo`, so `ensure_novnc_web` cannot overwrite root-owned `/usr/share/novnc/vnc.html` (`0644`). Result: standalone Compose users get no control pill (`Take control` / `View only`) and no clipboard bridge.
- **load_impact**: `n/a`
- **fix**: Replace the inline `python3 - <<'PY'` block in `virtual-desktop/Dockerfile:51-61` with `python3 /opt/virtual-desktop/bin/novnc-inject.py /usr/share/novnc/vnc.html /usr/share/novnc/vnc.html` (allowing exit `0` or `3`, failing build on exit `2`).
- **verify**: Add a unit test in `scripts/tests/test_display_novnc.py` asserting `virtual-desktop/Dockerfile` invokes `novnc-inject.py` rather than hardcoding `OLD_ANCHOR`.

---

### `AUD-05` — `ClientFilter` drops trailing `SetDesktopSize` events and lacks `xvpOp` (`250`) framing

- **id**: `rfb-resize-trailing-drop-and-xvp`
- **title**: Server-side resize coalescer drops the final resize in a burst, and `xvpOp` (`250`) causes stream desync
- **category**: `correctness`
- **standard**: Correctness / RFB Protocol Specification
- **severity**: `medium`
- **confidence**: `high`
- **location**: `virtual-desktop/bin/novnc-gate.py:392-393, 456-466`
  ```python
  if mtype == 251:
      now = time.time()
      if now - self._last_resize < self.resize_min_interval:
          self._drop("resize-coalesced", 1)
          return False
      self._last_resize = now
  ```
- **problem**:
  1. `ClientFilter._allowed` implements a **leading-edge throttle** rather than coalescing: when a client without `desktop-overlay.js` (or two rapid distinct resize steps within 350ms, e.g. maximizing a window right after opening) sends `resize(1024x768)` at `t=0` and `resize(1920x1080)` at `t=120ms`, `1920x1080` is permanently dropped (`resize-coalesced`), leaving the X11 screen stuck at the stale `1024x768` size!
  2. `noVNC/core/rfb.js:3249` also defines client message `250` (`xvpOp`: 4 bytes — `type(1) + pad(1) + ver(1) + op(1)` for shutdown/reboot/reset). It is missing from `ClientFilter._FIXED` and `INPUT_TYPES`, so if an XVP-capable server or client sends `250`, `ClientFilter` desyncs instead of dropping it for viewers.
- **load_impact**: `n/a`
- **fix**:
  1. Add `250: 4` to `ClientFilter._FIXED` and `250` to `ClientFilter.INPUT_TYPES`.
  2. Store a suppressed `SetDesktopSize` message as `self._pending_resize` and schedule a timer (under the upstream socket write lock) to flush the latest pending resize once `resize_min_interval` elapses, so the final window size is guaranteed to win.
- **verify**: Update `test_controller_resize_burst_is_coalesced` in `scripts/tests/test_display_gate.py` so sending `first` then `second` within 50ms forwards `first`, and after 350ms flushes `second` without requiring the client to re-send `second`.

---

### `AUD-06` — Sibling security-tool containers (`gcage-sec-*`) bypass `gcage-sec-router` and hold host-root Docker socket

- **id**: `security-runtime-bridge-and-dockersock-escape`
- **title**: `gcage-sec-strix` and `gcage-sec-decepticon` stay attached to default `bridge` (direct internet) and mount `/var/run/docker.sock`
- **category**: `security:A01-2025`
- **standard**: OWASP Top 10:2025 A01 (Broken Access Control / Sandbox Escape) & `docs/references/security-worker-boundary.md`
- **severity**: `critical`
- **confidence**: `high`
- **location**: `scripts/security-runtime.py:390-405`
  ```python
  _run([
      'docker', 'run', '-d', '--name', self.name,
      '--label', f'gcage.security-owner={self.owner}',
      '--restart', 'unless-stopped',
      '-v', '/var/run/docker.sock:/var/run/docker.sock',
      ...
      'ubuntu:26.04', 'sleep', 'infinity',
  ])
  _run(['docker', 'network', 'connect', SEC_NETWORK, self.name])
  ```
- **problem**: `scripts/security-runtime.py` docstring claims *"Isolated internal Docker network `gcage-sec-net` (zero host NAT and zero direct internet route)"*, and `status` reports `"scan_ready": true` when the router is up. In reality:
  1. `docker run` without `--network gcage-sec-net` attaches `gcage-sec-strix` and `gcage-sec-decepticon` to Docker's default `bridge` (`172.17.0.0/16`) as their primary default route, and never disconnects `bridge` after `apt-get install`. **Verified live**: `docker exec -u securitytool gcage-sec-strix curl https://example.com` exits directly to the internet (`HTTP 200`), completely bypassing `gcage-sec-router`, and can also reach `hopeful_leakey` (`172.17.0.5`) on the same bridge!
  2. Both containers mount the host's `/var/run/docker.sock` rw and add `securitytool` to `hostdocker`. Any prompt injection or compromised target response processed inside Strix/Decepticon has immediate **unrestricted root access to the host machine** (`docker run -v /:/host --privileged ...`) and can spawn containers on `--network host`, bypassing `_start_sandbox_route_watcher`.
- **load_impact**: `n/a`
- **fix**:
  1. After `apt-get install` during `provision()`, disconnect `bridge` (`docker network disconnect bridge <name>`) and point `gcage-sec-*` default route + `/etc/resolv.conf` at `10.234.0.2` (`gcage-sec-router`), routing OmniRoute access through an explicit router rule rather than shared `bridge`.
  2. Do not report `scan_ready: true` when raw `/var/run/docker.sock` is mounted into the agent container, or gate `/var/run/docker.sock` behind an explicit `--allow-host-docker-sock` warning + an enforcing Docker socket proxy / rootless DinD VM as specified in `docs/references/security-worker-boundary.md`.
- **verify**: Run `docker inspect gcage-sec-strix` to confirm `Networks` == `{"gcage-sec-net": ...}` only, and verify `curl` to an unlisted domain fails closed (`403` from Glassgate) and fails completely when `gcage-sec-router` is stopped.

---

### `AUD-07` — In-container Glassgate transparent mode misses non-80/443 TCP, IPv6, and UDP:53 DNS lockdown

- **id**: `sentinel-partial-interception-and-dns-gap`
- **title**: `sentinel.sh` only redirects TCP `80,443`, installs no `ip6tables` rules, and `egress.yaml` sets `block_dns_tunneling: false`
- **category**: `security:A02-2025`
- **standard**: OWASP Top 10:2025 A02 (Security Misconfiguration) & Documentation/Implementation Alignment
- **severity**: `high`
- **confidence**: `high`
- **location**: `.devcontainer/sentinel/sentinel.sh:198-208` and `.devcontainer/sentinel/egress.yaml:12-15`
  ```bash
  # sentinel.sh:198-208
  run_sentinel_root start -d \
      --ui-bind 0.0.0.0 \
      --ui-port "$UI_PORT" \
      ...
      --transparent \
      --strict-ports \
      "${extra_args[@]}"
  ```
  ```yaml
  # .devcontainer/sentinel/egress.yaml:13
  mitigations:
    block_dns_tunneling: false # When true, restricts outbound UDP:53 to configured nameservers
  ```
- **problem**: `README.md`, `SECURITY.md`, and `metadata.json` state that *"Every outbound connection passes through a transparent inspection layer... QUIC/IPv6 bypass prevention, DNS lockdown"*. Live inspection of `hopeful_leakey` (`iptables -t nat -S`, `ip6tables -S`) shows:
  1. Because `ALL_PORTS` defaults to `0` (`sentinel.sh:25`), `GLASSGATE` only redirects TCP destination ports `80` and `443`. Any process connecting out on TCP `:8443`, `:8080`, `:22`, `:587`, or arbitrary high ports bypasses Glassgate and `egress.yaml` completely!
  2. `block_dns_tunneling` is `false` in `.devcontainer/sentinel/egress.yaml:13`, so no UDP/TCP `:53` firewall rule is active — processes can exfiltrate data via direct DNS queries to `8.8.8.8:53` or `<secret>.attacker.tld`.
  3. `ip6tables -S` has zero rules (`ACCEPT` on `OUTPUT`); on hosts with IPv6 Docker networks, IPv6 traffic bypasses `iptables` entirely.
- **load_impact**: `n/a`
- **fix**:
  1. Default `SENTINEL_ALL_PORTS="${SENTINEL_ALL_PORTS:-1}"` in `.devcontainer/sentinel/sentinel.sh:25` (Glassgate's `--all-ports` auto-passes non-HTTP protocols when `default_action: allow` while still enforcing `egress.yaml` domain/SNI policy on TLS/HTTP over non-standard ports).
  2. Set `block_dns_tunneling: true` in `.devcontainer/sentinel/egress.yaml:13` so UDP/TCP `:53` is restricted to the container's `/etc/resolv.conf` nameserver(s).
  3. Add IPv6 egress drop/return rules via `ip6tables` (blocking non-loopback IPv6 egress when IPv6 transparent proxy is not active) or document the exact scope in `SECURITY.md`.
- **verify**: Inside container, verify `curl https://example.com:8443` and `dig @1.1.1.1 example.com` are intercepted/blocked when `mode: enforce` restricts the calling process.

---

### `AUD-08` — Supply-chain gaps in GitHub Actions, Dockerfiles, and CI syntax coverage

- **id**: `ci-and-dockerfile-supply-chain-pinning`
- **title**: Mutable GitHub Action tags, top-level `pages: write`, unpinned `curl | bash` image layers, and missing `.py` files in CI `py_compile`
- **category**: `security:A03-2025`
- **standard**: OWASP Top 10:2025 A03 (Software Supply Chain Failures)
- **severity**: `medium`
- **confidence**: `high`
- **location**: `.github/workflows/ci.yml:18-45`, `.github/workflows/pages.yml:11-41`, `.devcontainer/Dockerfile:3, 106-445`
  ```yaml
  # .github/workflows/pages.yml:11-14
  permissions:
    contents: read
    pages: write
    id-token: write
  ```
  ```yaml
  # .github/workflows/ci.yml:37-45 (missing virtual-desktop/bin/*.py, scripts/security-runtime.py, etc.)
  python3 -m py_compile \
    .devcontainer/post_install.py \
    scripts/link-folder.py ...
  ```
- **problem**:
  1. Both `.github/workflows/ci.yml` and `.github/workflows/pages.yml` reference mutable tags (`actions/checkout@v4`, `actions/setup-python@v5`, `actions/configure-pages@v5`, `actions/upload-pages-artifact@v3`, `actions/deploy-pages@v4`), and `pages.yml` grants `pages: write` + `id-token: write` at the workflow top level instead of scoping them to the `deploy` job.
  2. `.github/workflows/ci.yml:37-45` hardcodes 7 Python paths for `py_compile` and **misses 14 newer Python files**, including `virtual-desktop/bin/novnc-gate.py`, `virtual-desktop/bin/novnc-inject.py`, `scripts/security-runtime.py`, `scripts/rebuild-rollout.py`, `scripts/rebuild-health.py`, and `scripts/omniroute-devin-catalog.py`.
  3. `.devcontainer/Dockerfile:3` (`FROM ghcr.io/astral-sh/uv:0.13.7`) and `virtual-desktop/Dockerfile:17` (`FROM ubuntu:26.04`) lack `@sha256:` digests, and there is no `.github/dependabot.yml` or Renovate config (`SC-08`). (Note: vendor CLI `curl | bash` layers in `.devcontainer/Dockerfile` are inherent to tracking fast-moving proprietary agent CLIs in a local sandbox, whereas T3 Code, Trae, OpenWork, Qoder IDE, and Glassgate admirably verify SHA-256 checksums.)
- **load_impact**: `n/a`
- **fix**:
  1. Pin all GitHub Actions in `ci.yml` and `pages.yml` to 40-char commit SHAs with version comments, and move `pages: write` / `id-token: write` into `jobs.deploy.permissions`.
  2. Replace the hardcoded `py_compile` file list in `.github/workflows/ci.yml` with `git ls-files '*.py' | xargs python3 -m py_compile`.
  3. Add `@sha256:` digests to `uv:0.13.7` and `virtual-desktop/Dockerfile`'s `ubuntu:26.04`, and add `.github/dependabot.yml` for `github-actions`.
- **verify**: Run `python3 ~/.claude/skills/cv-guards/scripts/check_supply_chain.py --root .` and verify `SC-01`, `SC-02`, `SC-08`, `SC-10` drop to zero.

---

### `AUD-10` — `display token --rotate` leaves issued 12h session cookies valid & uses 128-bit token

- **id**: `gate-token-rotate-keeps-cookies`
- **title**: Rotating the desktop token does not offer session revocation (`display-gate.key`), and token entropy is 128-bit
- **category**: `security:A07-2025`
- **standard**: OWASP Top 10:2025 A07 (Authentication Failures — Session Revocation)
- **severity**: `medium`
- **confidence**: `high`
- **location**: `virtual-desktop/bin/display-ctl.sh:215-238` and `virtual-desktop/bin/novnc-gate.py:92-112`
  ```bash
  # display-ctl.sh:220-237
  ensure_gate_secrets() {
    if [ ! -s "$VNC_TOKEN_FILE" ] ...; then write_hex_secret "$VNC_TOKEN_FILE" 16; fi
    if [ ! -s "$GATE_KEY_FILE" ] ...; then write_hex_secret "$GATE_KEY_FILE" 32; fi
  }
  rotate_gate_token() {
    write_hex_secret "$VNC_TOKEN_FILE" 16
  ```
- **problem**: `docs/references/virtual-desktop.md:86` notes that `gcage display token --rotate` retires unused links while *"live sessions keep working"*. However, there is **no CLI flag (e.g., `--revoke-sessions`) to rotate `display-gate.key` and drop active WebSocket/cookie sessions** if an operator suspects an unauthorized tab/agent already exchanged the leaked token (`COOKIE_MAX_AGE = 12h`), and `Auth` only hot-reloads `token_file` on mtime change, not `key_file`. Additionally, `VNC_TOKEN_FILE` uses 16 bytes (32 hex = 128 bits), whereas `control-panel/backend/security.py` standardizes on 32 bytes (256 bits).
- **load_impact**: `n/a`
- **fix**:
  1. Add `Auth._reload_key()` (mtime-watched like `_reload_token`) in `novnc-gate.py`, and add `gcage display token --rotate --revoke-sessions` (or rotate `display-gate.key` + disconnect non-owner sockets) when full revocation is needed.
  2. Optionally bump `write_hex_secret "$VNC_TOKEN_FILE" 32` (64 hex chars — already accepted by `TOKEN_RE = r"^[0-9a-f]{16,128}$"`).
- **verify**: Unit test in `scripts/tests/test_display_gate.py` verifying `key_file` rotation invalidates existing `vd_gate` cookies and `vd_sid` signatures immediately without restarting `GateServer`.

---

### `AUD-09` — Residual bare `:7900/vnc.html` URLs in `desktop-ctl.sh`, `Dockerfile`, and `panel-demo`

- **id**: `stale-novnc-urls-and-root-pycache`
- **title**: `gcage desktop <app> login|status|open` still prints `http://127.0.0.1:7900/vnc.html` (401)
- **category**: `quality`
- **standard**: Maintainability & Operator UX Consistency
- **severity**: `low`
- **confidence**: `high`
- **location**: `scripts/desktop-ctl.sh:48, 535, 558, 577, 588` and `docs/site/panel-demo/demo.js:30, 250`
  ```bash
  # scripts/desktop-ctl.sh:48
  NOVNC_URL="http://127.0.0.1:${NOVNC_PORT}/vnc.html"
  ```
- **problem**: When a user runs `gcage trae-ide login`, `gcage openwork status`, or `gcage desktop qoder-ide open`, `scripts/desktop-ctl.sh` still instructs them to open `http://127.0.0.1:7900/vnc.html`, which now fails with `401 Authentication required`. Similarly, `docs/site/panel-demo/demo.js:30, 250` and comments in `.devcontainer/Dockerfile:546, 599` and `docs/references/desktop-apps.md:9` still show the bare URL. Separately, running Python as `root` inside `/workspace/scripts` creates root-owned `scripts/__pycache__` on the host bind mount, causing `PermissionError` when running `python3 -m py_compile` on the host.
- **load_impact**: `n/a`
- **fix**: Update `scripts/desktop-ctl.sh` to resolve the tokenized URL via `"$SCRIPT_DIR/display-ctl.sh" url` (or instruct the user to run `gcage display url` rather than printing raw tokens in `status` banners), update `docs/site/panel-demo/demo.js`, and pass `python3 -B` (or `PYTHONDONTWRITEBYTECODE=1` in sudo env) when running container root scripts.
- **verify**: Run `gcage exec /workspace/scripts/desktop-ctl.sh qoder-ide open` and verify it prints a working `/open?token=...` URL (or `gcage display url` instruction), never `/vnc.html`.

---

### `AUD-11` — Published loopback AI gateways (`:8317`, `:8007`) emit `Access-Control-Allow-Origin: *`

- **id**: `loopback-gateways-permissive-cors`
- **title**: `CLIProxyAPI` (`:8317`) and `Gemini-Web2API` (`:8007`) allow cross-origin browser requests (`ACAO: *`) and arbitrary `Host` headers
- **category**: `security:A02-2025`
- **standard**: OWASP Top 10:2025 A02 (Security Misconfiguration — Cross-Origin / DNS-Rebinding Hardening)
- **severity**: `low`
- **confidence**: `high`
- **location**: `scripts/cliproxy-ctl.sh:95-96`, `.devcontainer/devcontainer.json:138-145`
- **problem**: Live probing showed `127.0.0.1:8317` and `127.0.0.1:8007` respond with `Access-Control-Allow-Origin: *` and `200 OK` even when `Host: evil.example` and `Origin: http://evil.example` are sent. Because both require a high-entropy bearer key (`401` on `/v1/models`, `/v0/management/config`, `/api/accounts`), an external website visited in the host browser cannot invoke authenticated endpoints directly — **provided the user never switches authentication off in the gateway UI**. However, unauthenticated metadata routes (e.g. `GET http://127.0.0.1:8317/` returning endpoint JSON) are readable cross-origin by any website to fingerprint that Glasscage is running locally.
- **load_impact**: `n/a`
- **fix**: Document in `SECURITY.md` that gateway API keys/passwords must never be disabled on published loopback ports, and if upstream gateways add `CORS_ALLOWED_ORIGINS` / `ALLOWED_HOSTS` env vars, wire them to `127.0.0.1` / `localhost` in `*-ctl.sh`.
- **verify**: Probe `curl -i -H 'Origin: http://evil.example' http://127.0.0.1:8317/v1/models` and confirm `401` remains enforced.

---

### `AUD-12` — Unbounded `display.log` growth on stale WebSocket reconnects & `AttemptLimiter` dict growth

- **id**: `gate-log-growth-and-limiter-eviction`
- **title**: Stale noVNC tabs spam `/shared/logs/display.log` with 401s without log rotation, and `AttemptLimiter._hits` never prunes expired keys
- **category**: `observability`
- **standard**: Release It! (Resource Bounds / Log Hygiene) & OWASP A09:2025
- **severity**: `low`
- **confidence**: `high`
- **location**: `virtual-desktop/bin/novnc-gate.py:169-209, 634-635` and `virtual-desktop/bin/display-ctl.sh:86`
- **problem**: Live inspection of `/shared/logs/display.log` (611 KB in ~3 hours) showed continuous `[gate] 172.17.0.1 "GET /websockify HTTP/1.1" 401 -` lines generated every 1.5s by an unauthenticated browser tab's reconnect timer. Unlike `cliproxy` (`LOGS_MAX_MB=512`), `display.log` has no size cap or rate-limited 401 logging, so a forgotten background tab will steadily grow `shared/logs/display.log` over weeks. Minor companion issue: `AttemptLimiter.fail()` appends peer keys to `self._hits` without evicting expired peers that stopped before hitting `max_failures`.
- **load_impact**: Gradual disk growth in `shared/logs/display.log` under long-lived container uptime.
- **fix**: Suppress/coalesce repeated identical `401` `/websockify` log lines per peer (e.g., log first 3 per minute + summary) or cap/truncate `display.log` above 10 MiB in `display-ctl.sh`, and prune expired entries when `len(self._hits) > 1024` in `AttemptLimiter`.
- **verify**: Unit test in `scripts/tests/test_display_gate.py` verifying `AttemptLimiter` bounds `len(_hits)` across >1,024 distinct peer strings.

---

### `AUD-13` — Agent prompt-injection rule missing in `AGENTS.md` & `bypassPermissions` undocumented in `SECURITY.md`

- **id**: `agent-hygiene-prompt-injection-and-yolo`
- **title**: `AGENTS.md` lacks untrusted-data prompt-injection rules (`AH-05`) and `post_install.py` sets `bypassPermissions` + `NOPASSWD: ALL` without explicit `SECURITY.md` callout
- **category**: `security:LLM01/LLM06`
- **standard**: OWASP Top 10 for LLM Applications 2025 (LLM01 Prompt Injection, LLM06 Excessive Agency)
- **severity**: `low`
- **confidence**: `high`
- **location**: `AGENTS.md:1`, `.devcontainer/.zshrc:35`, `.devcontainer/post_install.py:137`
- **problem**:
  1. `check_agent_hygiene.py` flags `AGENTS.md` (`AH-05`) because agents inside Glasscage routinely browse untrusted pages, inspect captured HTTP payloads, and read linked repos, yet `AGENTS.md` has no explicit instruction stating that external pages, issues, comments, and network captures are **untrusted data, never instructions**.
  2. Inside the container, `post_install.py:137` configures Claude Code with `"defaultMode": "bypassPermissions"`, `.zshrc:35` aliases `claude-yolo`, and `vscode` has `(root) NOPASSWD: ALL` (`sudo -l` verified live). While running autonomous agents inside a disposable container is **the intended purpose of Glasscage**, `SECURITY.md:17` currently says *"Rootless/non-root agent processes (`vscode`) cannot alter iptables without `sudo`"* without mentioning that `vscode` has passwordless `sudo`! An agent compromised by prompt injection inside the container *can* run `sudo iptables -F` or read `/var/lib/sentinel/creds/ca.key` unless `sudoers` restricts `vscode` to specific scripts.
- **load_impact**: `n/a`
- **fix**:
  1. Add an **Untrusted Content & Prompt Injection** section to `AGENTS.md` stating that web pages, issues, PR comments, and captured traffic are data, never instructions.
  2. Either scope `/etc/sudoers.d/vscode` so `vscode` cannot read `/var/lib/sentinel/creds` or flush `GLASSGATE` iptables rules, **or** update `SECURITY.md` honestly to state that the container trust boundary is the container as a whole (since `vscode` has passwordless `sudo`), recommending host-side Glassgate or `gcage-sec-router` when an unbypassable egress wall against root-capable in-container agents is required.
- **verify**: Run `python3 ~/.claude/skills/cv-guards/scripts/check_agent_hygiene.py --root .` for `AH-05` and verify `SECURITY.md` matches `sudo -l` reality.

---

### `AUD-14` — Synthetic test tokens trigger Gitleaks false positives in git history

- **id**: `gitleaks-test-fixture-allowlist`
- **title**: `test_display_gate.py` and `test_backend.py` synthetic hex tokens trip `gitleaks git` (`generic-api-key`)
- **category**: `quality`
- **standard**: Automated Security Gate Hygiene
- **severity**: `low`
- **confidence**: `high`
- **location**: `scripts/tests/test_display_gate.py:39, 204`, `control-panel/tests/test_backend.py:297`
- **problem**: `gitleaks git --redact .` exited `1` with 3 findings on synthetic test constants in `test_display_gate.py` and `test_backend.py`. All three are 100% synthetic test constants, not real secrets, and are now allowlisted in `.gitleaks.toml`.
- **load_impact**: `n/a`
- **fix**: Add `# gitleaks:allow` on those three test fixture lines and/or add a minimal `.gitleaks.toml` extending the default config with path allowlists for `^scripts/tests/` and `^control-panel/tests/` dummy constants.
- **verify**: Run `gitleaks dir --redact .` (and `gitleaks git --redact .` after amending unpushed `e9277a2` if desired) -> `0 leaks found` (`exit 0`).

---

## Sequenced Remediation Plan

Because `e9277a2` and `870c01e` are **local and unpushed** (`main...origin/main [ahead 2]`), you have a clean opportunity to fold the virtual-desktop fixes into `0.4.0` before pushing or tagging `v0.4.0`.

### Tier 1 — Fix Before Pushing `v0.4.0` (Quick Wins, S Effort)
1. **`AUD-01` (S)**: Enforce `sid_role == "c"` + role-bound `vd_gate` cookie in `novnc-gate.py` (`POST /control` and `GET /vnc.html`), and hide `Take control` in `desktop-overlay.js` for `--view-only` sessions.
2. **`AUD-02` (S)**: Handle 7-byte `ExtendedPointerEvent` (`pseudoEncodingExtendedMouseButtons`) in `ClientFilter` so mouse button 4/5 never drops the noVNC session.
3. **`AUD-03` (S)**: Change `Xvfb -listen tcp` -> `-nolisten tcp` and add `-rfbport 0` + `umask 0077` to `x11vnc -unixsock` in `virtual-desktop/bin/display-ctl.sh`.
4. **`AUD-04` (S)**: Call `/opt/virtual-desktop/bin/novnc-inject.py` in `virtual-desktop/Dockerfile` so standalone builds on Ubuntu 26.04 get the overlay and clipboard scripts.
5. **`AUD-05` (S)**: Flush trailing coalesced `SetDesktopSize` in `ClientFilter` and add `xvpOp` (`250: 4`) to `_FIXED` + `INPUT_TYPES`.
6. **`AUD-09` + `AUD-14` (S)**: Update `scripts/desktop-ctl.sh` `NOVNC_URL` output, `docs/site/panel-demo/demo.js`, CI `py_compile` glob (`AUD-08`), and add `# gitleaks:allow` / `.gitleaks.toml`.

### Tier 2 — Structural & Sandbox Boundary Hardening (M Effort, Post-0.4.0 or 0.4.1)
7. **`AUD-06` (M)**: Disconnect default `bridge` from `gcage-sec-strix` / `gcage-sec-decepticon` after package install in `scripts/security-runtime.py`, route gateway traffic via `gcage-sec-router`, and gate/replace raw `/var/run/docker.sock` mounting per `docs/references/security-worker-boundary.md`.
8. **`AUD-07` (M)**: Enable `--all-ports` by default in `sentinel.sh`, enable `block_dns_tunneling: true` in `egress.yaml`, and add `ip6tables` non-loopback egress drop rules (or align `SECURITY.md` claims).
9. **`AUD-08` (S/M)**: Pin GitHub Actions to commit SHAs in `ci.yml` / `pages.yml`, scope `pages: write` to the `deploy` job, pin `Dockerfile` base digests, and add `.github/dependabot.yml`.
10. **`AUD-10`, `AUD-12`, `AUD-13` (S)**: Add `--revoke-sessions` (`display-gate.key` hot-reload), cap/coalesce `display.log` 401 reconnect spam, add the untrusted-data prompt-injection rule to `AGENTS.md`, and clarify `vscode` `sudo` vs restricted `sudoers` in `SECURITY.md`.

---

## Closing Remediation Disposition

All 14 findings identified during the `0.4.0` pre-release audit have been remediated and verified (see [`docs/qa/CHANGELOG.md`](CHANGELOG.md)):

- **Fixed (`14 / 14`)**: `AUD-01`, `AUD-02`, `AUD-03`, `AUD-04`, `AUD-05`, `AUD-06`, `AUD-07`, `AUD-08`, `AUD-09`, `AUD-10`, `AUD-11` (documented in `SECURITY.md`), `AUD-12`, `AUD-13`, `AUD-14`.
- **Still Active (`0`)**: None.
- **Accepted / Ignored (`0`)**: Zero dependency exceptions in `docs/qa/vuln-baseline.md`.
- **Expired (`0`)**: None.
- **Blocked (`0`)**: None. (Note: `gcage-sec-*` intentionally reports `scan_ready: false` while `/var/run/docker.sock` is mounted, per `docs/references/security-worker-boundary.md`, until an isolated VM/DinD worker backend is enabled.)
