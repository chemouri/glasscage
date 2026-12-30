# gflow-cli (Google Flow MCP & Image Gateway)

Glasscage integrates [`ffroliva/gflow-cli`](https://github.com/ffroliva/gflow-cli) (`v0.124.0`, installed into `/opt/gflow` with extras `[chain,tts]`) as an optional AI gateway exposing:

- **Streamable HTTP MCP server** at `/mcp`
- **OpenAI-compatible Image API** at `/v1/models`, `/v1/images/generations`, and `/v1/images/edits` (image models `nano2`, `nano2-lite`, `nano3`, `b64_json`)

## Browser Requirement: Camoufox Cannot Replace Chrome

Glasscage's existing Camoufox runtime (`/secrets/aistudio2api/runtime/camoufox/camoufox`) is a **Firefox/Gecko (Marionette)** build and **cannot** be used by `gflow-cli`:

- `gflow-cli` does not embed a browser in its Python wheel.
- It strictly launches **Chromium** via `playwright.chromium.launch_persistent_context(...)` (or optional `patchright`, which is also Chromium).
- It has zero Firefox, Gecko, Camoufox, or Marionette support.

On **`amd64`**, the Dockerfile installs real **`google-chrome-stable`** at `/opt/google/chrome/chrome` (matching upstream `docker/Dockerfile`, deliberately unpinned so apt tracks the current stable channel). On **`arm64`**, it falls back to Playwright's bundled Chromium (`playwright install chromium`). Override the browser executable with `CHROME_BINARY` if needed.

## Dynamic Port Seam (Host & Container)

Default port is **`8008`**, dynamically probed upward through **`8040`** on both sides:

- **Host side** (`scripts/gcage`): `pick_gflow_host_port()` mirrors `pick_cliproxy_host_port()`. It reuses the workspace container's existing port binding when running/rebuilding, honors an explicit `GFLOW_HOST_PORT`, and otherwise picks the first free loopback port in `8008..8040`, publishing `127.0.0.1:${localEnv:GFLOW_HOST_PORT:8008}:8008`.
- **Container side** (`scripts/gflow-ctl.sh`): `pick_container_port()` probes `0.0.0.0` from `${GFLOW_PORT:-8008}` through `8040` and persists the actually bound port to `/shared/logs/gflow.port`. `gcage gflow status` and `gcage gflow url` report the active port.

## Authentication & Privacy

- `gflow serve` binds to `0.0.0.0` inside the container so Docker port forwarding works. Upstream refuses non-loopback binds (exit code `11`) unless `GFLOW_CLI_DAEMON_TOKEN` is set, and enforces `Authorization: Bearer <token>` on every route (`401` without a valid token).
- `scripts/gflow-ctl.sh` seeds `~/.gflow/.env` (`0600`) with `GFLOW_CLI_DAEMON_TOKEN` (mirrored as `PROXY_API_KEY`), `GFLOW_CLI_TELEMETRY=0`, `GFLOW_CLI_UPDATE_CHECK=false`, and `GFLOW_CLI_BROWSER_VISIBILITY=auto`.
- Glassgate egress policy (`.devcontainer/sentinel/egress.yaml`, rule `gflow`) allows Google Flow, Google auth, PyPI, GitHub, and audio hosts while explicitly blocking:
  - `gflow-telemetry.ffroliva.workers.dev`
  - `captcha.haqimi.uk`
  - `drive.google.com`, `docs.google.com`, `sheets.google.com`

## Common Commands

```bash
gcage gflow start       # Start gateway (auto-probes 8008..8040 if busy)
gcage gflow status      # Show state, bound port, URLs, browser & backup paths
gcage gflow url         # Print host gateway URL
gcage gflow key         # Print GFLOW_CLI_DAEMON_TOKEN
gcage gflow rotate      # Rotate bearer token and restart if running
gcage gflow mcp         # Print MCP HTTP server config snippet
gcage gflow login       # Sign in to Google Flow via noVNC (:7900 / DISPLAY=:99)
gcage gflow logout      # Remove saved session (run before login to switch accounts)
gcage gflow cli auth accept-upload-terms  # Owner-only one-time upload consent (for local uploads)
gcage gflow doctor      # Run gflow doctor and browser check
gcage gflow credits     # Check Google Flow credits
gcage gflow cli <args>  # Run any gflow subcommand with env loaded
gcage gflow backup      # Snapshot .env, config.toml, WAL-safe gflow.db, pruned profiles
gcage gflow restore     # Restore from /scratchpad/gflow/backup/
gcage gflow update      # Upgrade gflow-cli[chain,tts] in /opt/gflow via uv
gcage gflow logs tail   # Follow gateway logs
```

## Persistence & Backups

- Persistent volume: `devc-${localWorkspaceFolderBasename}-gflow-${devcontainerId}` mounted at `/home/vscode/.gflow` (`GFLOW_CLI_HOME`).
- Host outputs: `/scratchpad/gflow/output` (`GFLOW_CLI_OUTPUT_DIR`).
- `scripts/_secret_paths.sh`: tracks `.env`, `config.toml`, and `gflow.db` only (never browser binaries, `/opt/gflow`, or Chromium caches).
- `gflow-ctl.sh __sync-loop` runs every 60s to snapshot `.env`, `config.toml`, WAL-safe `gflow.db`, and cache-pruned `profile_*/` directories to `/scratchpad/gflow/backup/`.
