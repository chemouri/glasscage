# Trae IDE (TraeCode) - international desktop build

[Trae](https://www.trae.ai/) (ByteDance's VS Code fork) ships **no CLI for
international (personal) accounts**: the `traecli` binary on the public CDN
is the mainland (trae.cn) build whose login is enterprise-only
(`console.enterprise.trae.cn`), and trae.ai has no web IDE. So for a
personal trae.ai account the **desktop app is the only supported client**,
and this sandbox runs it inside the container on the virtual display.

## How it runs here

```
gcage trae-ide start        # launch on the virtual display (idempotent)
gcage trae-ide status       # version, process, CDP, login-state, paths
gcage trae-ide login        # prints the noVNC sign-in instructions
gcage trae-ide open         # prints the two endpoints (noVNC URL, CDP URL)
gcage trae-ide stop|restart
gcage trae-ide update       # re-download TRAE_IDE_VERSION, sha256-checked, swap /opt/trae-ide
gcage trae-ide logs|backup|restore|version|home
gcage trae-ide run -- <args>  # pass args straight to the IDE binary
```

- **Human use**: open the tokenized link from `gcage display url` (noVNC, published by
  the devcontainer on the host at the same port) and sign in inside the Trae
  window with your **personal trae.ai account** (`trae://` OAuth callbacks
  route back via XDG `devc-app-trae-ide.desktop` -> `desktop-ctl.sh trae-ide open-url`).
  The virtual display is Xvfb `:99` + Openbox + `tint2` + `autocutsel`/noVNC
  bidirectional clipboard + x11vnc `127.0.0.1:5900` (`gcage display status`).
  Closing the window exits cleanly and stays closed until restarted; only
  non-zero crashes trigger auto-heal.
- **Automation**: the IDE is launched with
  `--remote-debugging-address=127.0.0.1 --remote-debugging-port=9335`, so
  CDP answers on `http://127.0.0.1:9335/json/version` (loopback only -
  deliberate; reach it from the host via `gcage exec`/`gcage shell`, or tunnel
  it with ssh -L). Verified live: `/json/list` shows the `workbench.html`
  page target.

## Install / layout

- Image layer behind `INSTALL_TRAE_IDE=1` (tools.env): downloads
  `TRAE-linux-{x64,arm64}.tar.gz` from the **SG (Singapore = international)
  release bucket** `https://lf-cdn.trae.ai/obj/trae-ai-sg/pkg/app/releases/stable/<version>/linux/`,
  pinned to `TRAE_IDE_VERSION=2.3.106769` with a per-arch sha256
  (override root: `TRAE_IDE_CDN`), unpacks to `/opt/trae-ide` (outside the
  chowned `$HOME`), symlink `/usr/local/bin/trae-ide`, plus the Electron
  runtime libs (libgtk-3-0, libnss3, libasound2t64, ...). The build check
  only verifies the ELF header - do NOT run `trae --version` there, this
  Electron build starts the full app instead of printing and exiting.
- Volumes (survive rebuild): `~/.config/Trae` (the Electron profile - **the
  login lives here**: Cookies / Local Storage / `User/globalStorage/state.vscdb`),
  `~/.trae` (rules / `mcp.json` / skills).
- Managed by the **generic desktop controller**: app definition in
  `scripts/desktop-apps/trae-ide.conf`, engine `scripts/desktop-ctl.sh`,
  started for every enabled app by `startup.d/39-desktop.sh`
  (`TRAE_IDE_AUTOSTART=0` to only prepare), 120 s credential backup loop
  into `/scratchpad/trae/backup/`, host-side secrets seam via
  `scripts/_secret_paths.sh` (`trae-ide/config/...` + `trae-ide/home/...`).
  Control via `gcage desktop trae-ide <cmd>` (or the `gcage trae-ide` shim,
  which just execs the generic controller); profile presets include
  `trae-ide` (on in default/full, off in lean), Glasstap egress entry `trae-ide`.
  Adding another desktop app = one conf file, see
  `docs/references/desktop-apps.md`.

## Privacy (three layers - research showed the toggle alone is not enough)

Public analyses (Unit 221B 2025, The Register/Cybernews 2025) found the IDE
keeps reporting to ByteDance monitoring hosts (byteoversea.com,
byteintlapi.com, bytednsdoc.com) **even with the settings telemetry toggle
off**, with a hardware-derived machine ID that survives reinstalls.

1. **Seeded settings** (`desktop_seed_trae_ide` in `scripts/desktop-apps/trae-ide.conf`, merged via
   jq on every start, never clobbering other keys) in
   `~/.config/Trae/User/settings.json`:
   `"telemetry.telemetryLevel": "off"` (VS Code framework),
   `"trae.telemetry.enabled": false` (Trae product telemetry),
   `"update.mode": "none"` (no surprise restarts; use `gcage trae-ide update`).
   Trae does NOT honor `DO_NOT_TRACK`.
2. **Account-level Privacy Mode** (https://docs.trae.ai/ide/privacy-mode) -
   a per-account toggle inside the IDE that only applies **while logged in**;
   with it on, chats/code snippets are not used for analytics, product
   improvement or model training. Note: **codebase embeddings are uploaded
   regardless** (plaintext is deleted server-side after embedding, only the
   embeddings are kept) - disable codebase indexing in IDE settings for
   sensitive repos.
3. **Glasstap (network-level backstop)**: the `trae-ide` entry in
   `.devcontainer/sentinel/egress.yaml` matches process `trae` fail-closed;
   allowed are the `*.trae.ai` realm (login/API/portal), `*.traeapi.us`
   (model API), `lf-cdn.trae.ai` / `update.trae.ai` (releases), the VS Code
   marketplaces and GitHub; blocked are `*.byteoversea.com`,
   `*.byteintlapi.com`, `*.bytednsdoc.com`, `mon.zijieapi.com`,
   `argos-data-collector.zijieapi.com`, `argos.byted.org`, `gator.volces.com`.

## Notes

- The old mainland `traecli` integration was removed (enterprise-only login,
  not usable with a personal account); its `~/.trae` volume is kept and now
  serves the IDE's rules/MCP/skills.
- The IDE's own auto-updater cannot replace root-owned `/opt/trae-ide`; use
  `gcage trae-ide update` (re-runs the Dockerfile download flow live).
- The app runs as the unprivileged `vscode` user with `--no-sandbox`
  (no user namespaces in the container).
