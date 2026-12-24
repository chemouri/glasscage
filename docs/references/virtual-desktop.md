# Virtual desktop (`:7900`) — authenticated noVNC

The GUI desktop (TigerVNC on `DISPLAY=:99`, Openbox, tint2, clipboard bridge)
is reachable over HTTP through `virtual-desktop/bin/novnc-gate.py`. There is no
anonymous way in: the gateway serves nothing without a capability token, and the
RFB server itself is not on the network.

```
browser ──HTTP/WS──▶ novnc-gate.py :7900 ──RFB──▶ Xtigervnc :99
                     (token, cookie, one        (0600 Unix socket,
                      resize owner)              no TCP listener)
```

## Get in

```bash
gcage display url              # http://127.0.0.1:7900/open?token=...  <- paste this
gcage display url --view-only  # observer link: never takes control (enforced server-side)
gcage display token            # the raw 32-hex token (agents, scripts)
gcage display token --rotate   # retire every previously issued link, no restart
gcage display token --rotate --revoke-sessions  # also invalidate live cookies & tab ids
gcage display status           # stack, socket/TCP mode, gateway pid, resolution
```

`/open?token=…` sets an `HttpOnly; SameSite=Strict` session cookie (12 h) and
redirects to `vnc.html`; the token disappears from the URL bar. After that the
desktop behaves normally — reload, resize, and reconnect are free.

Bookmarks and bare URLs (`…/`, `…/vnc.html`, `…/websockify`) return a 401 page
that explains how to get a link. That is intentional: the token is the only way
in, and it is printed by the CLI, not stored in the browser.

## One resize owner, by design

The desktop follows the size of **one** browser window. Extra windows connect as
view-only viewers: the gateway drops their `KeyEvent`, `PointerEvent`,
`ClientCutText`, `SetDesktopSize` and QEMU key events, so they cannot type, paste
or resize — even with a modified client.

- The control pill (bottom centre) shows `In control` / `View only` and
  `Dynamic` / `Fit`, plus the live resolution.
- A secondary controller-capable window shows **Take control**: one click moves
  input and sizing to that window; the previous owner drops to `View only`
  within a couple of seconds. Links minted with `--view-only` (`role=view`) are
  cryptographically scoped to observation and cannot claim control.
- Closing the owner promotes the longest-waiting controller-capable window back
  to control.
- Controller resize requests are coalesced (350 ms) with trailing-edge flush so
  dragging a window never resizes the X server on every intermediate pixel while
  guaranteeing the final window dimensions take effect.

Before this existed, every window negotiated its own size, so two tabs (or two
browsers) resized the desktop back and forth forever — apps like Qoder/Trae
re-laid-out continuously and the view appeared to blink.

## Agent automation

The CLI is the side channel; automation never needs a hard-coded secret:

```bash
# 1. a link or a bare token, on the host or inside the container
URL=$(gcage display url)                 # tokenized link
TOKEN=$(gcage display token)             # same credential, raw form

# 2. drive a real browser at it (Playwright, Selenium, CDP...)
python3 - <<'PY'
from playwright.sync_api import sync_playwright
import os, subprocess, time
tok = subprocess.check_output(["gcage", "display", "token"], text=True).strip()
with sync_playwright() as p:
    page = p.chromium.launch().new_page()
    page.goto(f"http://127.0.0.1:7900/open?token={tok}")
    page.wait_for_selector("#noVNC_container canvas")
    time.sleep(2)          # canvas is live: click/type through the page
PY

# 3. or drive the X server directly - no HTTP at all
gcage display click 400 300
gcage display type "hello"
gcage display screenshot /shared/captures/shot.png
```

Notes for automation:

- `gcage display url --view-only` gives a link that observes without stealing
  input — useful when a human is already working.
- **Streamable HTTP MCP (`/mcp`)**: Run `gcage display mcp` to print a
  ready-to-paste `.mcp.json` snippet for `POST http://127.0.0.1:7900/mcp`
  (`Authorization: Bearer <token>`). Follows Glassgate's `/mcp` pattern with
  boundary isolation (X11 computer-use, MP4/PNG capture, allowlisted app
  lifecycle, cross-toolkit AT-SPI2 accessibility for GTK/Qt/Firefox/LibreOffice,
  Gecko/Camoufox Marionette, and Electron CDP tools; token rotation/revocation
  and arbitrary shell execution stay CLI-only). Plain-text discovery lives at
  `/llms.txt` and `/skill.md`.
- **Authenticated Electron CDP & WebKitGTK Inspector (`/cdp/<app>`, `/inspector/<app>`)**:
  GUI apps keep their raw debugger ports bound to container `127.0.0.1`
  (`trae-ide` `:9335`, `openwork` `:9336`, `qoder-ide` `:9337`, `t3-code` `:9338`,
  or `DESKTOP_WEBKIT_INSPECTOR_PORT` for Tauri/WebKitGTK), and `novnc-gate.py`
  exposes them safely to the host under `http://127.0.0.1:7900/cdp/<app>` (or
  `/inspector/<app>`) with `Authorization: Bearer <token>`. Run
  `gcage display mcp --cdp qoder-ide` for a ready-to-use Playwright
  `connect_over_cdp` snippet.
- The token is a credential: do not paste it into logs, screenshots or tickets.
  Rotate with `gcage display token --rotate` when in doubt (live sessions keep
  working, new link exchanges are refused), or add `--revoke-sessions` to
  invalidate all issued cookies and signed tab ids immediately.

## Standalone (outside Glasscage)

```bash
docker compose -f virtual-desktop/docker-compose.yml up --build -d
docker compose -f virtual-desktop/docker-compose.yml exec virtual-desktop \
  virtual-desktop url          # prints /open?token=...
```

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `NOVNC_PORT` | `7900` | Gateway listener port |
| `NOVNC_BIND` | `0.0.0.0` | Gateway bind address (publish to `127.0.0.1` only) |
| `VD_GATE_ALLOWED_HOSTS` | `127.0.0.1:<port>,localhost:<port>` | Extra `Host` values (anti DNS-rebinding allowlist) |
| `DISPLAY_VNC_UNIX` | `auto` | `1` force 0600 Unix socket RFB, `0` force loopback TCP |
| `DISPLAY_RESIZE_INTERVAL` | `0.35` | Minimum seconds between controller resizes |
| `DISPLAY_GATE_PYTHON` | `python3` | Interpreter for the gateway (stdlib only) |
| `VD_GATE_IDLE_TIMEOUT` | `600` | WebSocket idle timeout (seconds) |
| `VD_GATE_CSP` | strict default | Override the gateway CSP if you re-theme noVNC |

Token (`display-vnc.token`) and HMAC key (`display-gate.key`) live beside the
display log (`/shared/logs` in the sandbox, `/tmp/virtual-desktop/logs` portable)
with mode `0600`.

## Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| "Authentication required" page | Bare URL or expired link. Run `gcage display url` and use that link. |
| Desktop opens as `View only` | Another window owns control. Click **Take control**, or close the other window. |
| Desktop resizes while I type elsewhere | Another window is still the owner; the pill shows `In control` only for the owner. |
| Link does not work after a rebuild | The token rotated with the container's log volume. Fetch a fresh `gcage display url`. |
| `gcage display status` says loopback TCP, not a socket | TigerVNC without `-rfbunixpath`. Still auth-gated; `gcage display restart` re-probes. |
| Blank page right after an upgrade | Stale `app/ui.js` in cache. The gateway sends `Cache-Control: no-cache`; hard-reload once. |
| `429` after failed attempts | Token brute-force lockout (60 s per peer). Wait, then use a fresh link. |
