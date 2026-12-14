# /scratchpad

Read-write working space, bind-mounted at `/scratchpad` and visible on the
host. This is where agents should create projects and throwaway work - not in
the sandbox repo itself, and not in a linked repo unless that's the task.

```
scratchpad/
  claude/    Claude Code's working directory
  agy/       Antigravity (agy)'s working directory
  multica/   multica's daemon-managed task workspaces
  kimi/      Kimi Code's working directory (+ its logs/ and backup/)
  grok/      Grok CLI's working directory (+ its logs/ and backup/)
  common/    Shared space when agents hand work to each other
  vpn/       RiseupVPN's log + config backup (not a work dir)
  cliproxy/  The AI gateway's own logs + config backup (not a work dir)
  omniroute/ The second gateway's logs + config backup (not a work dir)
  aistudio2api/ Google AI Studio gateway's logs + config backup (not a work dir)
```

One directory per agent so parallel runs don't overwrite each other's files,
plus `common/` for anything deliberately shared.

## The gateways keep their state here too

`cliproxy/` and `omniroute/` are not working directories - they're where the
two AI gateways write, put here because the alternative (their own state dirs)
are named volumes that are invisible from the host and die with
`devc destroy`:

```
cliproxy/
  logs/      One plain-text file per LLM call: prompt, translated upstream
             payload, response, usage, errors. Capped at 512 MB total.
  backup/    config.yaml, the two gateway keys and every provider OAuth
             token, refreshed on start/stop and every 60s, and restored
             automatically into a fresh container.
```

Both are written by `scripts/cliproxy-ctl.sh` (`devc cliproxy logs|backup`).

```
omniroute/
  logs/      app.log - OmniRoute's application log (server lifecycle, routing
             decisions, errors), rotated by OmniRoute itself at 64 MB x 10.
             The prompts and completions are NOT here: they go to the
             call_logs table inside the database, read with
             `devc omniroute logs calls`.
  backup/    .env (JWT/API-key/storage-encryption secrets), the dashboard
             password, the client API key and a WAL-safe copy of
             storage.sqlite, refreshed on start/stop and every 60s, and
             restored automatically into a fresh container.
```

Those are written by `scripts/omniroute-ctl.sh` (`devc omniroute logs|backup`).

```
aistudio2api/
  backup/    .env (PROXY_API_KEY, ADMIN_PASSWORD), auth/ (Google accounts and
             leases), and runtime SQLite databases, refreshed on start/stop and
             every 60s, and restored automatically into a fresh container.
```

Written by `scripts/aistudio2api-ctl.sh` (`devc aistudio2api backup|restore`).

All gateways' logs hold complete prompts and completions and backups hold
API keys - same handling as `shared/captures/`, so don't ship any of it
anywhere. `omniroute/backup/.env` in particular holds the only copy of the key
that decrypts `storage.sqlite`; losing it loses every provider credential.

## Kimi and Grok keep their logs and credentials here too

`kimi/` and `grok/` are genuine working directories - unlike `cliproxy/` and
`omniroute/`, you can put files there. Each one also carries two subfolders that
belong to the tool:

```
kimi/
  logs/      kimi-code.log. Kimi has no full-path override for its log
             directory, so ~/.kimi-code/logs is a symlink to this.
  backup/    config.toml (which holds the provider API key), the device
             identity, TUI prefs and per-workspace trust, refreshed on every
             container start and every 120s, and restored automatically into a
             fresh container.

grok/
  logs/      unified.jsonl - Grok's NDJSON log (`devc grok logs json` pretty
             -prints it). ~/.grok/logs is a symlink to this.
  backup/    auth.json (the OIDC access + refresh tokens) and the config
             files, on the same schedule. Grok rotates its access token
             mid-session, which is why this is a loop and not a one-off.
```

Those are written by `scripts/kimi-ctl.sh` / `scripts/grok-ctl.sh`
(`devc kimi logs|backup`, `devc grok logs|backup`). Both `backup/` folders hold
live credentials - same handling as the gateways', so don't ship them anywhere.

The conversations themselves are not in `logs/`: Kimi keeps them in
`~/.kimi-code/sessions` (`devc kimi sessions`) and Grok in `~/.grok`
(`grok sessions`), both named volumes.

## The VPN keeps its log and config here too

```
vpn/
  logs/      openvpn.log - connection lifecycle, reconnects, DNS swaps.
  backup/    prefs (chosen country, autostart, kill switch) plus the
             anonymous client certificate and cached gateway list.
```

Written by `scripts/vpn-ctl.sh` (`devc vpn logs|backup`). `prefs` living here
rather than only in the named volume is deliberate: it is what lets
`devc vpn autostart off` survive the rebuild it is meant to affect.

## multica manages its own subtree

multica's daemon creates a workspace per task and handles their lifecycle
itself, so treat `multica/` as its territory rather than somewhere to put
files by hand. It lands here rather than in `~/multica_workspaces` because
`MULTICA_WORKSPACES_ROOT` is set in `devcontainer.json` - which keeps all
three agents under one convention and makes multica's output visible on the
host. `multica daemon disk-usage` lists what's there.

## Contents aren't tracked

Everything here except this README and the `.gitkeep` files is git-ignored:
it's agent output, not part of the sandbox. It *is* real content on your host
though - back it up yourself if it matters.
