# Portable Virtual Desktop (`virtual-desktop/`)

A self-contained, security-hardened, high-performance Linux virtual desktop
layer designed to drop into any Docker, Compose, or DevContainer project.

## What's Included

- **Tier 2 Display Engine (`Xtigervnc`, with `Xvfb + x11vnc` fallback)**:
  - Native X11 + RFB server in one C++ process (`-CompareFB 2`, `-FrameRate 30`).
  - True **dynamic browser-window resolution resizing** (`-AcceptSetDesktopSize=1` + noVNC `resize=remote`) with automatic wallpaper re-fitting.
  - Native **RFB ExtendedClipboard (UTF-8)** via `vncconfig`.
  - Strict loopback-only VNC binding (`-localhost yes`), plus opt-in `VncAuth` password protection (`DISPLAY_REQUIRE_AUTH=1`).
- **Tier 1 Desktop UX**:
  - **Openbox** window manager (~15 MB RAM) + sleek dark diagonal-beam wallpaper (`feh`).
  - **tint2** bottom dock with clickable **Applications** grid menu, **Web Browser**, **Files** (`pcmanfm`), **Terminal** (`xfce4-terminal` with dark theme & tabs), and auto-discovered managed apps.
  - **noVNC web UI** (`http://127.0.0.1:7900/`):
    - Auto-connects (`index.html` -> `vnc.html?autoconnect=true&resize=remote`).
    - **Seamless Firefox / Chrome / Safari clipboard bridge** (`web/clipboard-bridge.js`) — `Ctrl+V` / `Cmd+V` / `Shift+Insert` and `Ctrl+C` work without opening the noVNC sidebar.
    - **Floating control pill** (`web/desktop-overlay.js`) — live `"In control"` / `"View only"` takeover toggle, `"Dynamic"` / `"Fit"` resize toggle, and live pixel resolution readout.
  - Persistent user D-Bus session + unlocked `gnome-keyring-daemon` (`org.freedesktop.secrets`) so headless Electron apps use a real `gnome_libsecret` `safeStorage` backend.
- **Computer-Use & QA Primitives (`bin/desktop-input.sh` + `bin/display-ctl.sh`)**:
  - E2B Desktop parity via `xdotool`, `wmctrl`, `xrandr`, `xclip`, and `ffmpeg`:
    - `geometry`, `mouse-pos`, `move`, `click`, `double-click`, `right-click`, `drag`, `scroll`, `type`, `key`, `windows [--json]`, `focus`, `resize <WxH>`, `clipboard [get|set]`, `open <path|url>`
    - `screenshot [path] [--size WxH]` and `record <start|stop|status>` (live RandR resolution aware, `/tmp`-staged, `SIGINT`-finalized MP4 with `ffprobe` validation).

---

## Usage Mode 1: Standalone Docker Compose (Port to Any Project)

Copy `virtual-desktop/` into any repo and run:

```bash
docker compose -f virtual-desktop/docker-compose.yml up --build -d
```

Open `http://127.0.0.1:7900/` in your browser.

With VNC authentication enabled:

```bash
DISPLAY_REQUIRE_AUTH=1 docker compose -f virtual-desktop/docker-compose.yml up -d
docker compose -f virtual-desktop/docker-compose.yml exec virtual-desktop virtual-desktop url --auth
```

Watch an agent drive the desktop safely in view-only mode:

```bash
docker compose -f virtual-desktop/docker-compose.yml exec virtual-desktop virtual-desktop url --view-only
```

Run computer-use commands inside the container:

```bash
docker compose -f virtual-desktop/docker-compose.yml exec virtual-desktop virtual-desktop windows --json
docker compose -f virtual-desktop/docker-compose.yml exec virtual-desktop virtual-desktop click 400 300
docker compose -f virtual-desktop/docker-compose.yml exec virtual-desktop virtual-desktop type "hello world"
docker compose -f virtual-desktop/docker-compose.yml exec virtual-desktop virtual-desktop key Return
docker compose -f virtual-desktop/docker-compose.yml exec virtual-desktop virtual-desktop resize 1600x900
docker compose -f virtual-desktop/docker-compose.yml exec virtual-desktop virtual-desktop screenshot
```

---

## Usage Mode 2: Reuse Inside Another Dockerfile / DevContainer

1. Copy `virtual-desktop/bin/install-packages.sh` (or the whole `virtual-desktop/` directory) into your image build and run `bash /path/to/install-packages.sh`.
2. Invoke `virtual-desktop/bin/display-ctl.sh start` from your container's startup script.
3. Optional environment variables:
   - `DISPLAY_BACKEND=auto|tigervnc|xvfb` (default `auto`)
   - `DISPLAY_RESOLUTION=1920x1080x24`
   - `DISPLAY_FPS=30`
   - `DISPLAY_REQUIRE_AUTH=0|1`
   - `DISPLAY_WALLPAPER=/path/to/wallpaper.png`
   - `DESKTOP_APPS_DIR=/path/to/desktop-apps` (auto-adds `.conf` apps to dock, Openbox menu, and XDG URI handlers)
   - `DESKTOP_CTL_BIN=/path/to/desktop-ctl.sh`
   - `DESKTOP_BROWSER_BIN=/path/to/browser-launcher.sh`
   - `DESKTOP_FILES_ROOT=/scratchpad`
