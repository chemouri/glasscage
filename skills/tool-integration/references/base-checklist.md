# Base checklist (every shape)

Apply in order. Steps that do not apply to the shape are called out in that
shape's module; nothing here is optional because a tool is small.

1. **Switch** — one `INSTALL_<NAME>=1` line in `.devcontainer/tools.env`, and the
   name appended to `TOOL_NAMES` in `scripts/_tools.sh` in Dockerfile order.
   `tool_env_key` maps naming quirks (`decepticon` → `INSTALL_DECEPTION`). A `0`
   must skip the Dockerfile layer, the `startup.d` hook (via
   `tool_skip_if_disabled`) and `devc upgrade`; the start half reads the file
   live, so it takes effect before a rebuild. `tools.local.env` overrides stay
   git-ignored.
2. **Image layer** — one `INSTALL_<NAME>` block in `.devcontainer/Dockerfile`,
   tool-only, so flipping one switch rebuilds from there down. Large trees go
   outside `$HOME` (`/opt/<tool>`): the uid-remap `chown` layer duplicates
   `$HOME` content into the image (Strix ships ~360 MB this way). Verify
   browser-engine compatibility up front: the container's Camoufox runtime is
   Firefox/Gecko (Marionette) and cannot replace Chrome/Chromium. Place heavy
   apt layers (like `google-chrome-stable`) *before* `ARG <TOOL>_VERSION` so
   tool version bumps keep the browser layer cached. Add persistent named
   volumes to `CORE_MOUNTS` in `scripts/link-folder.py` and run
   `python3 scripts/link-folder.py sync` rather than hand-editing `mounts` in
   `.devcontainer/devcontainer.json`.
3. **Startup** — `startup.d/NN-<tool>.sh`, idempotent, guarded with
   `[ -f /workspace/scripts/_tools.sh ] && . … && tool_skip_if_disabled <tool>`
   then `exec /workspace/scripts/<tool>-ctl.sh start`. Output goes to
   `/shared/startup.log`. Never edit `.devcontainer/startup.sh`.
4. **Control script** — `scripts/<tool>-ctl.sh`, run inside the container,
   idempotent, with `info`/`warn`/`err` helpers carrying a `[<tool>]` prefix.
   Cover `start|stop|restart|status|logs|backup|restore|update|version|home`.
   State on a named volume, host working directory under `/scratchpad/<tool>`,
   logs under `/shared/logs/`. Route `ensure_config` messages to `stderr` so
   `gcage <tool> key` / `url` emit clean single-line stdout, and keep
   bootstrap-only vars (`*_HOME`) out of `~/.<tool>/.env` when `doctor` flags
   unknown keys. Never run `--version` when the binary launches a GUI; read
   `product.json` or `package.json`. Snapshot SQLite with `sqlite3 .backup`
   (or Python `sqlite3.Connection.backup()`) and prune browser caches
   (`Cache/`, `Code Cache/`, `GPUCache/`, `Crashpad/`) in profile backups.
5. **Secrets** — add `(container-path:secrets/relative-path)` pairs in
   `scripts/_secret_paths.sh`, **and** add `<tool>` to the pre-created
   `mkdir -p` brace list in `scripts/backup-secrets.sh` (enforced by
   `scripts/tests/test_t3_code.py`), **and** wire its scratchpad backup
   fallback and ctl-script mapping in `scripts/restore-secrets.sh`. Directory
   entries end with `/` on both sides. Never list executable trees or caches.
6. **Egress** — a fail-closed rule in `.devcontainer/sentinel/egress.yaml` under
   `services:` with `name`, `enabled`, `description`, `match.processes`
   (`/proc/<pid>/comm` values) and `source_ports`, `allowed_domains`, and
   explicit `blocked_domains` (telemetry, third-party captcha solvers, extra
   cloud-drive scopes). Glassgate matches process comm, not script path.
7. **CLI surface** — `cmd_<tool>()` in `scripts/gcage`, `DEVC_COMMANDS`,
   `cmd_complete`, `case` entry, `cmd_down` backup, `cmd_upgrade` (guarded by
   `tool_enabled`), and help block. For tools serving a host port, add
   `pick_<tool>_host_port()` and call it in `cmd_up` and `cmd_rebuild`.
8. **Control Panel & version probing** — update all three backend files:
   `control-panel/backend/actions.py` (`ALLOWLISTED_SERVICES`),
   `control-panel/backend/versions.py` (`UI_UPDATE_TOOLS`, `RELEASES` with
   `github`/`npm`/`pypi`/`qoder`, and fast `PROBE` preferring metadata files
   like `.dist-info/METADATA`, `package.json`, or `VERSION` — never ship
   `Version unknown`), and `control-panel/backend/collectors.py` (catalog,
   live health check, and dynamic host-port lookup).
9. **Docs, skill, `llms.txt` & MCP discovery** — update `docs/references/<tool>.md`
   (and `docs/references/desktop-apps.md` for GUI apps), `skills/<name>/SKILL.md`
   with `name` and a `Use when …` description (`skills/sync-skills.sh` syncs it
   and `#integrations` lists it automatically), `README.md`, `llms.txt`, and
   for tools exposing `/mcp`: add `gcage <tool> mcp` (token-safe snippet) and
   cross-link in `virtual-desktop/bin/desktop_mcp.py` (`/llms.txt` & `/skill.md`).
10. **Prove it** — run every check under [Verify](#verify) below.

## Verify

Run these before calling a tool integrated. Each one is cheap; skipping one is
how a tool ships that nobody can start after a rebuild.

1. **Isolated sibling-container seam test** — if the user is actively using
   their devcontainer, do not restart it: build a throwaway image `FROM
   <current-devcontainer-image>` with the new Dockerfile layers and run
   ephemeral sibling containers with fresh `/shared` and `/scratchpad` mounts
   (`--init`, `--shm-size=2g`, `-p 127.0.0.1:<host_port>:<container_port>`).
   Prove real browser launch (if needed), startup hook idempotency, host auth
   (`401`/`200`), and key rotation; clean up temp containers, image, and dirs.
2. **Dynamic port collision (both sides)** — occupy the default port inside
   the container and verify upward probing plus `/shared/logs/<tool>.port`;
   occupy it on the host and verify `pick_<tool>_host_port()` selects the next
   free port and forwards traffic cleanly.
3. **Switch off** — set `INSTALL_<NAME>=0`, verify the install layer and
   startup hook skip cleanly while state volume and `secrets/` remain.
4. **Backup round-trip** — populate a WAL-mode SQLite DB and dummy profile
   `Cookies` + `Cache/`; run `backup`, verify `PRAGMA integrity_check` = `ok`
   and `Cache/` was pruned, wipe state, run `restore`, and confirm DB, cookies,
   and token survive.
5. **Egress** — run `scripts/egress-ctl.sh test <host> <comm>` against
   `.devcontainer/sentinel/egress.yaml` for both allowed and blocked domains
   (telemetry, third-party solvers, extra scopes); remember live enforcement
   requires syncing/reloading `/shared/egress.yaml`.
6. **Host surface & Control Panel version** — `gcage <tool> status|url|key`
   prints clean single-line `url`/`key` stdout; `installed_versions()` returns
   the real version (not `Version unknown`); `release('<tool>')` resolves
   upstream if listed in `UI_UPDATE_TOOLS`.
7. **Full suites & hygiene** — run `python3 -m unittest discover -s
   scripts/tests`, `python3 -m unittest discover -s control-panel/tests`, and
   `python3 scripts/check-repo-hygiene.py`. No secrets in git.
8. **Discovery & release metadata** — verify `docs/references/<tool>.md`,
   `skills/<name>/SKILL.md`, `README.md`, `llms.txt`, and any MCP discovery
   entries exist and reference real paths. Keep `## [Unreleased]` in
   `CHANGELOG.md` while other release items are pending; promote and bump
   `metadata.json` root + modified component versions when cutting a release.

If a step cannot run here, say which one and why — never mark it done.

## Remove or rename

- Set the switch to `0` in `.devcontainer/tools.env`. Keep the volume and the
  `secrets/` files: re-enabling the switch restores the login with no re-auth.
- Drop the `gcage` help block and `cmd_<tool>` only when the name really goes
  away; a rename updates `TOOL_NAMES`, `tool_env_key`, the Dockerfile layer
  name, `startup.d/NN-<tool>.sh`, `scripts/<tool>-ctl.sh`, the `_secret_paths.sh`
  pairs, the egress rule, the `gcage` wrapper, the docs and `desktop-apps/*.conf`.
- Re-run [Verify](#verify) with the switch at `0` and with it back at `1`.

## Anti-patterns

- Editing `.devcontainer/startup.sh` instead of adding a `startup.d/` hook.
- A tool that bypasses `tools.env`, so `devc tools disable` and `devc upgrade`
  lie about what ships.
- Executable trees in `scripts/_secret_paths.sh`; `umask` inside `.conf` hooks;
  unquoted hex colours in Openbox XML.
- Launching an Electron binary with `--version`; copying a gateway key into a
  tracked config file; assuming the first `python3` on `PATH` is the kernel
  interpreter.
- Egress rules with no denial test, or matched on a script path instead of the
  process comm.
- A skill without a frontmatter `description` — it still appears in
  `#integrations` with no trigger text.
