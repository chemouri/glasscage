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
   `$HOME` content into the image (Strix ships ~360 MB this way).
3. **Startup** — `startup.d/NN-<tool>.sh`, idempotent, guarded with
   `[ -f /workspace/scripts/_tools.sh ] && . … && tool_skip_if_disabled <tool>`
   then `exec /workspace/scripts/<tool>-ctl.sh start`. Output goes to
   `/shared/startup.log`. Never edit `.devcontainer/startup.sh`.
4. **Control script** — `scripts/<tool>-ctl.sh`, run inside the container,
   idempotent, with `info`/`warn`/`err` helpers carrying a `[<tool>]` prefix.
   Cover `start|stop|restart|status|logs|backup|restore|update|version|home`.
   State on a named volume, host working directory under `/scratchpad/<tool>`,
   logs under `/shared/logs/`. Never run `--version` when the binary launches
   the GUI (Trae starts the whole app); read `product.json` or `package.json`.
5. **Secrets** — one `(container-path:secrets/relative-path)` pair in
   `scripts/_secret_paths.sh`, the single source of truth for
   `backup-secrets.sh`, `restore-secrets.sh` and `post_install.py`. A path
   missing here is silently lost on rebuild. Directory entries end with `/` on
   both sides. Never list executable trees.
6. **Egress** — a fail-closed rule in `.devcontainer/sentinel/egress.yaml` under
   `services:` with `name`, `enabled`, `description`, `match.processes`
   (`/proc/<pid>/comm` values) and `source_ports`, then `allowed_domains`.
   Glassgate matches the process comm, not the script path.
7. **CLI surface** — `cmd_<tool>()` in `scripts/gcage`
   (`check_devcontainer_cli; devcontainer exec --workspace-folder
   "$(get_workspace_folder)" /workspace/scripts/<tool>-ctl.sh "$@"`), a `case`
   entry, and a help block. `gcage <tool> status` must work from the host.
8. **Docs** — `docs/references/<tool>.md`; a GUI app also updates
   `docs/references/desktop-apps.md`.
9. **Skill** — only when agents must operate the tool: `skills/<name>/SKILL.md`
   with `name` and a `Use when …` description. `skills/sync-skills.sh` ships it,
   and the control panel `#integrations` lists every `skills/*/SKILL.md`
   automatically (`control-panel/backend/collectors.py`).
10. **Prove it** — run every check under [Verify](#verify) below.

## Verify

Run these before calling a tool integrated. Each one is cheap; skipping one is
how a tool ships that nobody can start after a rebuild.

1. **Fresh start** — `gcage down && gcage up`: `/shared/startup.log` shows the
   hook ran once, `gcage <tool> status` is green, and a second `up` is a no-op
   (idempotency).
2. **Switch off** — set `INSTALL_<NAME>=0`, start the container: no install
   layer, no startup hook, `devc tools` reports it off, the state volume and its
   `secrets/` files still exist.
3. **Backup round-trip** — `gcage <tool> backup`, remove the state volume,
   `gcage <tool> restore`, and prove the login still works (no re-auth).
4. **Egress** — from inside, request a host the rule does not allow; the request
   fails and `/shared/logs/egress-violations.log` names the process comm.
5. **Host surface** — `gcage <tool> status|url|key` from the host works; a UI
   opens through the printed tokenised link, not a bare loopback URL.
6. **No secret in git** — `git status` clean; the key appears only in
   `~/.<tool>/.env` and `secrets/`.
7. **Docs and skill** — `docs/references/<tool>.md` exists, and the control
   panel `#integrations` lists the skill (it reads every `skills/*/SKILL.md`
   frontmatter).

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
