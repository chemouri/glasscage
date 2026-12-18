# Use case — local AI gateway

Canonical: `scripts/geminiweb-ctl.sh`, `scripts/aistudio2api-ctl.sh`,
`scripts/cliproxy-ctl.sh`, `scripts/omniroute-ctl.sh`, plus
`docs/references/cliproxy.md` and `omniroute.md`.

## Fixtures it needs

- State dir `~/.<tool>/.env` (0600) holding `PROXY_API_KEY` and the admin
  password; generated once, never re-rolled silently.
- A loopback port **chosen at start**, not hardcoded: probe for a free one
  (CLIProxyAPI probing upward from 8317 is the precedent), publish it in
  `.devcontainer/devcontainer.json`, print the chosen value from `status`, and
  record it in the docs. A pinned port is a deliberate override, never a default.
- `/scratchpad/<tool>/backup` for accounts + key, with the watchdog.
- A model catalog endpoint (`/v1/models`, ideally `/v1beta/models`) and an
  agent-side consumer: `playground-and-tools/scripts/sync-agent-models.py`
  writes `~/.pi/agent/models.json`, its sync config, and
  `~/.config/opencode/opencode.jsonc`.

## Steps

1. Research: upstream image/release, port, config file shape, account import,
   key semantics (header name, rotation).
2. `scripts/<tool>-ctl.sh` with
   `start|stop|restart|status|url|key|apikey|rotate|update|version|backup|restore|logs`,
   plus `accounts` / `refresh` where it imports accounts.
3. `status` prints API base, the port actually bound, host UI link, account
   count; `rotate` warns that clients must re-read the key.
4. Point the agent sync script at the gateway and run it once; keep client
   configs referencing the key at use time (`gcage <tool> key`), never a copied
   literal.
5. Verify: fresh start, backup/restore without re-login, model list in pi;
   inspect the real traffic with `skills/sentinel-network-monitor/SKILL.md` and
   the policy shape in `skills/glassgate/SKILL.md`.

## Pitfalls

- Copying the gateway key into tracked config; it drifts on `rotate`.
- A busy port presented as a crash instead of a probe result.
- Two gateways claiming the same host port mapping.
