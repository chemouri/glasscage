# Mistral Vibe CLI and Cursor CLI

Two more vendored agent CLIs on the same seam as kimi/grok/kiro: image install
behind an `INSTALL_*` switch, a named volume for the login, a scratchpad work
dir + credential backup, `gcage <tool>` control, `gcage upgrade` support, and a
fail-closed Glasstap egress policy.

> **Amazon Q Developer CLI is deliberately absent**: AWS deprecated it —
> "no longer actively maintained... now available as Kiro CLI" — and its
> successor (Kiro CLI) is already integrated here (see
> [kiro.md](kiro.md)). Don't add Q back.

## Mistral Vibe CLI (`vibe` / `vibe-acp`)

Mistral's agent CLI for the Devstral model family - agents, skills, hooks, MCP
connectors, parallel tasks, PR review.

```bash
gcage vibe login     # headless: pastes your Mistral API key into ~/.vibe/.env
                    # (or export MISTRAL_API_KEY first and run login)
gcage vibe status
vibe                # run it from /scratchpad/vibe (gcage shell)
```

- **Auth**: either headless API key (`gcage vibe login`, which writes
  `~/.vibe/.env`), `MISTRAL_API_KEY` in the environment, or interactive
  browser OAuth via `vibe` on the virtual desktop (`console.mistral.ai` via
  `$BROWSER` / `xdg-open` on noVNC).
- The uv-managed tool + its CPython live in `/opt/vibe` (image build), the
  shims in `/usr/local/bin` — nothing lands in the chowned `$HOME`.
- `~/.vibe` is a named volume, snapshotted to `scratchpad/vibe/backup/`
  every 120s and carried in `secrets/vibe/` across rebuilds.
- Version pin: `VIBE_VERSION` in the environment before a rebuild, or
  `gcage vibe update [X.Y.Z]` live.

## Cursor CLI (`cursor-agent`, binary name `agent`)

Cursor's terminal agent - interactive TUI or headless
 (`cursor-agent -p "..."` with `--output-format stream-json` for scripting).

> **Name collision, resolved:** the binary's primary name is `agent`, but the
> Grok CLI also ships an `agent` command and sits earlier on PATH, so in this
> sandbox Cursor's agent is reached as **`cursor-agent`** - same binary,
> legacy name, unshadowed.

```bash
gcage cursor login   # device-code style: prints a URL, open it on the host
                    # (or phone) browser and approve - no browser needed
                    # inside the container
gcage cursor status
cursor-agent        # run it from /scratchpad/cursor (gcage shell)
```

- The ~1.6 GB payload is installed at image build with `HOME=/opt/cursor`,
  keeping it out of the uid-remap-chowned `$HOME`; `/usr/local/bin/agent` is
  a symlink. At runtime the binary self-updates into the real `$HOME`
  (not persisted across rebuilds, but the image binary keeps working).
- `~/.cursor` (agent-cli-state.json + dev-auth.json, the login) is a named
  volume with the usual backup seams. `CURSOR_API_KEY` works as an
  alternative to the browser flow.
- Cursor's installer always ships the latest dated lab build — there is no
  version pin, so `gcage cursor update` just re-runs it.

## Keeping the sandbox cheap: `gcage profile`

The image is heavy (Cursor ~1.6 GB, OmniRoute ~3.3 GB). The
`gcage profile` presets rewrite the `INSTALL_*` switches in
`.devcontainer/tools.env` so a task-scoped spawn doesn't pay for everything:

```bash
gcage profile show     # what's on right now
gcage profile lean     # Claude Code + CLIProxyAPI gateway only, rest off
gcage profile default  # the shipped state (all standard tools + sentinel on; strix/decepticon off)
gcage profile security # default + strix + decepticon on
gcage profile full     # everything on
gcage rebuild          # presets apply from the next image build
```

## Glasstap (Egress Policy)

Both CLIs have fail-closed entries in `shared/egress.yaml` (seed:
`.devcontainer/sentinel/egress.yaml`): `vibe`/`vibe-rs`/`vibe-acp` may reach
`api.mistral.ai`, `console.mistral.ai`, `chat.mistral.ai`, `auth.mistral.ai`,
PyPI (uv tool management) and GitHub; `agent`/`cursor-agent` may reach
`api2.cursor.sh`, `cursor.com`, `downloads.cursor.com` and GitHub. Everything
else is blocked when Glasstap runs (`INSTALL_SENTINEL=1` by
default).
