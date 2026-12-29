# Use case — local AI gateway

Canonical: `scripts/geminiweb-ctl.sh`, `scripts/aistudio2api-ctl.sh`,
`scripts/cliproxy-ctl.sh`, `scripts/omniroute-ctl.sh`, plus
`docs/references/cliproxy.md` and `omniroute.md`.

## Fixtures it needs

- State dir `~/.<tool>/.env` (0600) holding `PROXY_API_KEY` and the admin
  password; generated once, never re-rolled silently.
- A loopback port **chosen at start on both sides**, not hardcoded: probe
  upward on the host via `pick_<tool>_host_port()` in `scripts/gcage`
  (`8317+` for CLIProxyAPI, `8008+` for `gflow-cli`), probe upward inside the
  container saving the bound port to `/shared/logs/<tool>.port`, publish
  `127.0.0.1:${localEnv:<TOOL>_HOST_PORT:<base>}:<base>` in
  `.devcontainer/devcontainer.json`, and read live bindings in
  `control-panel/backend/collectors.py`.
- Verify browser engine up front: container Camoufox is Firefox/Gecko and
  cannot replace Chrome/Chromium (`channel="chrome"` or Playwright Chromium).
- Non-loopback `--host 0.0.0.0` binds must enforce a bearer token outermost
  (`401` without token) so Docker port forwarding stays authenticated.
- `/scratchpad/<tool>/backup` for accounts, key, WAL-safe SQLite DB, and
  cache-pruned browser profiles, kept current by a 60s `__sync-loop` watchdog.
- Model catalog (`/v1/models`) and, when serving Streamable HTTP MCP (`/mcp`),
  a `gcage <tool> mcp` helper printing a token-safe client config snippet.

## Steps

1. Research: upstream release + PyPI/npm/GitHub check URL, browser engine,
   port, config shape, telemetry hosts, account import, key rotation, and MCP.
2. `scripts/<tool>-ctl.sh` with
   `start|stop|restart|status|url|port|key|apikey|rotate|update|version|backup|restore|logs`,
   plus `accounts` / `refresh` / `login` / `doctor` / `mcp` as needed. Send
   `ensure_config` output to `stderr` so `key`/`url` print cleanly.
3. `status` prints API/MCP bases, bound container & host ports, browser status,
   token presence (never raw secret), and backup dir; `rotate` invalidates the
   old key and restarts if running.
4. Wire `control-panel/backend/versions.py` (`UI_UPDATE_TOOLS`, `RELEASES`,
   and fast `PROBE`), `actions.py`, and `collectors.py`.
5. Update `docs/references/<tool>.md`, `skills/<tool>/SKILL.md`, `README.md`,
   `llms.txt`, and `virtual-desktop/bin/desktop_mcp.py` (`/llms.txt` &
   `/skill.md` cross-link for MCP servers).
6. Verify in an isolated sibling container: host/container port-collision
   fallback, `401`/`200` on `/v1/models` and `/mcp`, key rotation, WAL-safe &
   cache-pruned backup/restore, `egress-ctl.sh test`, and `installed_versions()`.

## Pitfalls

- Copying the gateway key into tracked config; it drifts on `rotate`.
- Writing bootstrap-only env vars (`*_HOME`) into `~/.<tool>/.env` when `doctor`
  flags unknown keys, or printing config logs to `stdout` during `key`.
- Assuming Camoufox can substitute for Google Chrome/Chromium.
- Leaving a UI-updatable gateway out of `RELEASES` or `PROBE` (`Version unknown`).
- A busy port presented as a crash, or two gateways claiming one host port.
