# Desktop apps on the virtual display (generic controller)

Any GUI / Electron app can run inside the sandbox on the virtual display -
the same stack that drives the Trae IDE (`trae-ide`), OpenWork (`openwork`) and T3 Code (`t3-code`):

- **Portable virtual-desktop stack (`virtual-desktop/`)**: self-contained Docker/Compose module (`virtual-desktop/Dockerfile`, `virtual-desktop/docker-compose.yml`, `virtual-desktop/bin/display-ctl.sh`, `virtual-desktop/bin/desktop-input.sh`, `virtual-desktop/web/`). Copy `virtual-desktop/` into any project to get the exact same desktop.
- **TigerVNC (`Xtigervnc`) `:99` (with `Xvfb + x11vnc` fallback)**: native X11 + RFB server in one C++ process with **dynamic XRandR browser-window resolution resizing** (`resize=remote`, automatic `feh` wallpaper re-fitting), **UTF-8 ExtendedClipboard** (`vncconfig`), RFB on a `0600` Unix socket (no TCP listener), and authenticated noVNC behind a capability token (`gcage display url`, `gcage display token`).
- **Desktop shell & UX**: **Openbox** WM + dark diagonal-beam wallpaper (`feh`) + **tint2** dock with clickable **Applications** grid menu, **Web Browser**, **Files** (`pcmanfm`), **Terminal** (`xfce4-terminal`, dark theme), and auto-discovered managed desktop apps (`DESKTOP_ICON` in `scripts/desktop-apps/<app>.conf`).
- **noVNC web UI (`gcage display url` on `:7900`)**: auto-connects with dynamic 1:1 resize (`index.html`), seamless Firefox/Chrome/Safari bidirectional clipboard (`virtual-desktop/web/clipboard-bridge.js`), and a floating **In control / View only** + **Dynamic / Fit** pill (`virtual-desktop/web/desktop-overlay.js`; also supports `gcage display url --view-only`).
- **Computer-use CLI & QA capture (`gcage display ...`)**:
  - `gcage display geometry | mouse-pos | resize <WxH> | windows [--json] | focus <id|title>`
  - `gcage display move <x> <y> | click [x y] | double-click | right-click | drag | scroll | type | key | clipboard [get|set] | open <path|url>`
  - `gcage display screenshot [path] [--size WxH]` and `gcage display record <start|stop|status>` (tracks live RandR resolution automatically, staged via `/tmp` into `/shared/captures/`, finalized with `SIGINT` + `ffprobe`).
- **Default desktop browser** (`scripts/desktop-browser.sh`): wired as `$BROWSER` and XDG `http`/`https`/`text/html` handler. Reuses Camoufox (or system Firefox/Chromium) in an isolated profile (`~/.config/devc-browser/profile`). Apps that set `DESKTOP_URL_PROTOCOL` in `scripts/desktop-apps/<app>.conf` get an automatic XDG `x-scheme-handler/<proto>` entry routed to `desktop-ctl.sh <app> open-url %u` for OAuth callbacks (e.g. `trae://`, `openwork://`).
- **`devc-browser` isolation**: When reusing Camoufox, `desktop-browser.sh` launches it via a `devc-browser` hardlink so `/proc/<pid>/comm` is `devc-browser` rather than `camoufox`, keeping interactive desktop logins isolated from `aistudio2api` / `gemini-web2api`'s strict Google-only `egress.yaml` rules.
- **Crash-only auto-heal**: `scripts/desktop-ctl.sh` tracks the app's exit code; closing a desktop app window cleanly (`exit 0`) keeps it closed instead of force-reopening on the next sync tick, while non-zero crashes auto-heal.
- **Openbox right-click menu & custom entries**: `scripts/display-ctl.sh` auto-populates the Openbox menu from `scripts/desktop-apps/*.conf`, plus any XML `<item>`/`<menu>` fragments in `scripts/desktop-apps/openbox-menu.d/*.xml` (repo-wide) or `~/.config/openbox/menu-custom.xml` (container-local). Quote hex colours inside `<execute>` (`-bg "#1e2430"`): Openbox parses with GLib `g_shell_parse_argv()`, which treats an unquoted `#` after whitespace as a comment. Escape `&` as `&amp;`.
- **Interactive terminal (`xterm`)**: Configured in `~/.Xresources` with `selectToClipboard: true`, `Ctrl+Shift+C` / `Ctrl+Shift+V` clipboard bindings, and a 5,000-line scrollbar.

See [`skills/tool-integration/references/use-case-desktop-gui.md`](../../skills/tool-integration/references/use-case-desktop-gui.md) and `scripts/desktop-apps/AGENTS.md` for the full checklist on adding UI tools and Openbox entries.
- **CDP loopback & authenticated host proxy** per app (`--remote-debugging-address=127.0.0.1
  --remote-debugging-port=<port>`) inside the container, e.g.
  `http://127.0.0.1:9335/json/version` (`trae-ide`) and
  `http://127.0.0.1:9336/json/version` (`openwork`), plus Bearer-authenticated
  host access at `http://127.0.0.1:7900/cdp/<app>` (`gcage display mcp --cdp <app>`)
  and Streamable HTTP MCP at `http://127.0.0.1:7900/mcp` (`gcage display mcp`).
- **Graphics-safe Electron flags & secret `.env` loading**: Electron apps launch with `ELECTRON_DISABLE_SANDBOX=1` and `--no-sandbox --disable-gpu --disable-dev-shm-usage --enable-unsafe-swiftshader`, and automatically source any `*.env` files placed in `/scratchpad/<app>/backup/env/*.env`.
- Apps are launched with `setsid ... </dev/null` (and `start_new_session=True, close_fds=True` for URI callbacks) so they survive the
  `docker exec` session that started them.

## Coding agents (profile: coder)

`qoder-cli`, `qoder-ide` and `t3-code` are disabled by default. Enable them
with `gcage profile coder` (or `gcage tools enable <tool>` one by one, or
`full`), then rebuild. Vendor commands remain `qodercli` and `qoder`; T3
Code's launcher is `t3-code`. See [Qoder setup and state isolation](qoder.md)
and [T3 Code](t3-code.md).

## Control

```
gcage desktop list                 # registered apps (trae-ide, openwork, t3-code)
gcage desktop ensure-all           # what startup.d/39-desktop.sh runs
gcage desktop <app> start|stop|restart|status|login|open|open-url|run|logs|backup|restore|update|version|home
gcage <app> <cmd>                  # per-app shim, if one exists (trae-ide, openwork, t3-code)
```

`login` just makes sure the app is running and prints the noVNC instructions -
desktop apps log in through their own GUI in the noVNC window.

## Adding a new desktop app

1. **Image**: a Dockerfile layer behind `INSTALL_<APP>` - download the
   release artifact, verify sha256, unpack to `/opt/<app>`, symlink
   `/usr/local/bin/<app>`, install runtime libs (Electron needs libgtk-3-0,
   libnss3, libasound2t64 on noble, ...). Build-time check must NOT run the
   binary with `--version` if it's Electron - that hangs; check the ELF
   header instead.
2. **App definition**: one file `scripts/desktop-apps/<app>.conf` with the
   `DESKTOP_*` variables (see the header of `scripts/desktop-ctl.sh` or
   `trae-ide.conf` for the full list) and optionally `desktop_seed_<app>()`
   (enforce privacy/settings on every start) and `desktop_update_<app>()`
   (download + sha256 + swap for `update`). Function suffix = app name with
   `-` -> `_`.
3. **Switch**: `INSTALL_<APP>=1` in `.devcontainer/tools.env` (note: tool
   names with `-` map to `_` in the key - handled in `_tools.sh`).
4. **Volumes**: mount the app's config dir in `.devcontainer/devcontainer.json`
   AND add the same mount to `CORE_MOUNTS` in `scripts/link-folder.py`
   (the mounts array is regenerated from it - without this the volume is
   silently dropped on the next `gcage up`); add its state paths to
   `scripts/_secret_paths.sh`; add `/scratchpad/<app>` to initializeCommand.
5. **Egress**: a fail-closed sentinel entry in
   `.devcontainer/sentinel/egress.yaml` matched on the app's process name.
6. **Startup**: nothing to add - `startup.d/39-desktop.sh` loops over
   `desktop-apps/*.conf` and ensures every enabled app.

trae-ide (`docs/references/trae-ide.md`), openwork (`docs/references/openwork.md`) and t3-code (`docs/references/t3-code.md`) are the reference implementations.
