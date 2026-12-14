---
name: desktop-ui-tools
description: Add, configure, or launch GUI/TUI tools on the sandbox virtual X11 desktop (:99 / noVNC :7900), Openbox context menu, default desktop browser ($BROWSER / xdg-open), and custom URI protocol handlers. Trigger when asked to add a desktop app, add an item to the Openbox right-click menu, register an OAuth URI handler, or debug GUI apps/browsers in noVNC.
---

This devcontainer provides a persistent, portable virtual X11 desktop on `DISPLAY=:99` backed by the standalone `virtual-desktop/` module (`Xtigervnc` with dynamic XRandR resizing & UTF-8 clipboard + `Xvfb` fallback, `openbox`, `tint2` clickable dock, dark wallpaper via `feh`, `xfce4-terminal`, `pcmanfm`, `xdotool`/`wmctrl`, persistent D-Bus + unlocked `gnome-keyring`, and an authenticated noVNC gateway on `127.0.0.1:7900` - open the tokenized link from `gcage display url`, never a bare `http://127.0.0.1:7900/`).

## 1. Adding a Managed Desktop App (Full GUI / Electron / Qt / GTK)

1. **Image layer (`.devcontainer/Dockerfile`)**:
   - Add an `ARG INSTALL_<APP>=1` layer unpacking into `/opt/<app>` and symlinking `/usr/local/bin/<app>`.
   - Container OS is Ubuntu 26.04 (Resolute): use `t64` library names (`libgtk-3-0t64`, `libasound2t64`, `libatk1.0-0t64`, `libatk-bridge2.0-0t64`, `libcups2t64`).
   - Do **not** run `<electron-bin> --version` as a build check if it launches the GUI; check the ELF header instead (`file` / `readelf -h`).
   - Put cheap `apt-get` additions in the bottom desktop layer so earlier expensive build layers stay cached.
2. **App definition (`scripts/desktop-apps/<app>.conf`)**:
   - Declare `DESKTOP_DISPLAY_NAME`, `DESKTOP_ICON`, `DESKTOP_BIN`, `DESKTOP_CONFIG_DIR`, optional `DESKTOP_DATA_DIR`, optional `DESKTOP_EXTRA_DIRS` (`"<label>:<dir>"` array), `DESKTOP_CDP_PORT`, `DESKTOP_ELECTRON`, `DESKTOP_URL_PROTOCOL` (e.g. `trae`, `openwork`, `t3code`), and optional `desktop_seed_<app>()` / `desktop_update_<app>()` hooks (`-` maps to `_`).
   - Use `scripts/desktop-apps/trae-ide.conf`, `scripts/desktop-apps/openwork.conf` and `scripts/desktop-apps/t3-code.conf` as references.
   - `virtual-desktop/bin/display-ctl.sh` (via `scripts/display-ctl.sh`) automatically adds every `scripts/desktop-apps/*.conf` to the `tint2` dock, the Openbox menu (`devc-managed`), and registers `x-scheme-handler/<proto>` -> `desktop-ctl.sh <app> open-url %u`.
   - Drop optional provider secret files into `/scratchpad/<app>/backup/env/*.env` to have `desktop-ctl.sh` source them automatically before launch.
3. **Switches, mounts, secrets, egress**:
   - Add `INSTALL_<APP>=1` to `.devcontainer/tools.env` (and a commented default to `tools.env.example`), plus the `devcontainer.json` build arg (`"INSTALL_<APP>": "${localEnv:INSTALL_<APP>:0}"` for opt-ins). Register profile membership in `.devcontainer/profiles/*.json` (`include`/`exclude` lists; `coder.json` groups the coding agents, `default.json` excludes opt-ins), not in `scripts/gcage`.
   - Mount its config/data dirs in **both** `.devcontainer/devcontainer.json` and `CORE_MOUNTS` in `scripts/link-folder.py` (`link-folder.py` regenerates `devcontainer.json` `mounts`).
   - Add state paths to `scripts/_secret_paths.sh` (and `SERVICE_OWNERS` / `SCRATCHPAD_BACKUP_MAP` in `scripts/restore-secrets.sh`). Never include executable trees in `_secret_paths.sh`.
   - Add a fail-closed rule in `.devcontainer/sentinel/egress.yaml`.

## 2. Adding Lightweight Openbox Menu Items (TUI Launchers, Web Shortcuts, Custom Tools)

Without writing a `.conf` or editing `display-ctl.sh`, drop Openbox `<item>` / `<menu>` XML snippets into either:

- **Repo-wide (shared across rebuilds)**: `scripts/desktop-apps/openbox-menu.d/*.xml`
- **Container-local (per-instance)**: `~/.config/openbox/menu-custom.xml`

Example `scripts/desktop-apps/openbox-menu.d/cli-tools.xml`:

```xml
<item label="Claude Code (xterm)">
  <action name="Execute"><execute>xterm -fa "DejaVu Sans Mono" -fs 11 -bg "#1e2430" -fg "#e6edf3" -sb -rightbar -sl 5000 -e zsh -lic "cd /scratchpad/claude &amp;&amp; claude"</execute></action>
</item>
```

**XML & Openbox quoting rules**:
- Always **double-quote** hex colors in `<execute>` (e.g. `"-bg" "#1e2430"` or `-bg "#1e2430"`); Openbox uses GLib `g_shell_parse_argv()`, which treats an unquoted `#` after whitespace as a comment and strips the rest of the line.
- Escape `&` as `&amp;` inside XML.
- Refresh immediately with `gcage display start` (rebuilds `menu.xml` and runs `openbox --reconfigure`).

## 3. Desktop Browser, OAuth Flows & Clipboard

- **Default browser**: `BROWSER=/workspace/scripts/desktop-browser.sh` and XDG `http`/`https`/`text/html` point to `scripts/desktop-browser.sh`.
  - It reuses Camoufox in an isolated profile (`~/.config/devc-browser/profile`) and launches it via a `devc-browser` hardlink so `/proc/<pid>/comm` is `devc-browser` (isolated from `aistudio2api` / `gemini-web2api`'s Google-only `camoufox` egress rules).
  - Never use bare `setsid ... &` when launching GUI windows from `devc` / `devcontainer exec`; `desktop-browser.sh` double-forks (`os.fork` + `os.setsid`) so PTY `SIGHUP` on exec teardown cannot kill the browser.
- **Crash vs clean-close**: `scripts/desktop-ctl.sh` tracks the app's exit code; closing a desktop app window cleanly (`exit 0`) leaves it closed, while non-zero crashes auto-heal.
- **Clipboard**: `autocutsel` + `vncconfig` + `virtual-desktop/web/clipboard-bridge.js` (symlinked at `scripts/novnc-clipboard.js`) syncs `CLIPBOARD` bidirectionally with Firefox, Chrome, and Safari (intercepts `Ctrl+V`/`Cmd+V`/`Shift+Insert` natively and flushes `Ctrl+C` on `keyup`/`pointerup`).
- **Control Pill, One Resize Owner & View-Only Mode**: `virtual-desktop/web/desktop-overlay.js` adds a floating bottom-center pill to switch live between `"In control"` and `"View only"` (or open `gcage display url --view-only`) and between `"Dynamic"` (1:1 XRandR resize) and `"Fit"` scaling. Exactly one window owns input and desktop size; extra windows are server-side view-only and show **Take control**. To open the desktop as an agent, take the token from the CLI (`gcage display token`) and load `http://127.0.0.1:7900/open?token=...` in the automation browser - see `docs/references/virtual-desktop.md`.
- **Computer-Use & Visual QA (`gcage display ...`)**:
  - Input & windows (`xdotool` / `wmctrl` / `xrandr` / `xclip`): `geometry`, `mouse-pos`, `move <x> <y>`, `click [x y]`, `double-click`, `right-click`, `drag`, `scroll`, `type`, `key`, `windows [--json]`, `focus <id|title>`, `resize <WxH>`, `clipboard [get|set]`, `open <path|url>`.
  - `gcage display screenshot [output.png] [--size WxH]` captures live `:99` dimensions via `ffmpeg -f x11grab` (staged in `/tmp`, written to `/shared/captures/`).
  - `gcage display record start [--output path.mp4] [--fps 15] [--size WxH]` / `gcage display record stop` / `gcage display record status` records `:99` to H.264 MP4 and finalizes cleanly with `SIGINT` + `ffprobe` duration validation.
- **Porting to another project**: copy `virtual-desktop/` and run `docker compose -f virtual-desktop/docker-compose.yml up --build` (see `virtual-desktop/README.md`).
