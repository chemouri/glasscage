# Desktop Apps & Openbox Menu Conventions

Read `docs/references/desktop-apps.md` before adding or editing desktop apps here; the integration workflow lives in `skills/tool-integration/references/use-case-desktop-gui.md`.

## Invariants

- **One `.conf` per managed GUI app**: `scripts/desktop-apps/<app>.conf` is auto-discovered by `scripts/desktop-ctl.sh`, `startup.d/39-desktop.sh`, and `scripts/display-ctl.sh` (which adds it to Openbox `menu.xml` and wires `DESKTOP_URL_PROTOCOL`).
- **Lightweight Openbox menu entries**: Drop `<item>` / `<menu>` XML fragments in `scripts/desktop-apps/openbox-menu.d/*.xml` rather than hand-editing `scripts/display-ctl.sh`. Always quote hex colors (`-bg "#1e2430"`) because GLib `g_shell_parse_argv()` treats unquoted `#` after whitespace as a comment.
- **No `umask` leaks in `.conf` hooks**: `desktop_seed_<app>()` runs inside `desktop-ctl.sh`'s shell — use `mktemp` + `chmod 600` + `mv`, never `umask 077`.
- **Mounts & secrets**: Any new `DESKTOP_CONFIG_DIR` / `DESKTOP_DATA_DIR` must be added to **both** `.devcontainer/devcontainer.json` and `CORE_MOUNTS` in `scripts/link-folder.py`, plus `scripts/_secret_paths.sh` (never add executable trees to `_secret_paths.sh`).
- **Egress**: Add a fail-closed rule in `.devcontainer/sentinel/egress.yaml`. Remember interactive browser logins run via `scripts/desktop-browser.sh` (`comm=devc-browser`), separate from `aistudio2api`/`gemini-web2api`'s `camoufox` rule.
