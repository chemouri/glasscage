# Use case — GUI desktop app

Read `docs/references/desktop-apps.md` and `scripts/desktop-apps/AGENTS.md`
first; this module only lists what integration adds. Canonical confs: `scripts/desktop-apps/trae-ide.conf`, `qoder-ide.conf`,
`openwork.conf`, `t3-code.conf`.

## Fixtures it needs

- The X11 desktop (`DISPLAY=:99`, noVNC `7900`) and Openbox; the app runs as a
  managed desktop entry, not a daemon.
- One `scripts/desktop-apps/<app>.conf`, auto-discovered by `desktop-ctl.sh`,
  `startup.d/39-desktop.sh` and `display-ctl.sh`.
- Mounts in **both** `.devcontainer/devcontainer.json` and `CORE_MOUNTS` in
  `scripts/link-folder.py`, plus `_secret_paths.sh` — three places or the login
  dies on rebuild.
- `DESKTOP_CDP_PORT`, `DESKTOP_URL_PROTOCOL`, a version source
  (`DESKTOP_VERSION_FILE` + `DESKTOP_VERSION_JQ`) and `DESKTOP_LOGIN_NOTE`.

## Steps

1. Research: Electron or not, install dir, login model, telemetry hosts, update
   channel, which dirs hold credentials.
2. Write the `.conf`; add a menu fragment in
   `scripts/desktop-apps/openbox-menu.d/*.xml` (quote hex colours).
3. `desktop_seed_<app>()` for first-run config — `mktemp` + `chmod 600` + `mv`,
   never `umask`.
4. Egress rule naming the app's comm, plus its telemetry sinkholes (Qoder is the
   worked example).
5. Verify: launch in noVNC, login survives rebuild, menu entry works.

## Pitfalls

- Running the binary with `--version` when it starts the full app (Trae).
- Unquoted `#` colours in Openbox XML (GLib treats them as comments).
- A mount added to devcontainer.json but not to `link-folder.py`.
