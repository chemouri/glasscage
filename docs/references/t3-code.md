# T3 Code (coding-agent control plane)

Managed slug: **t3-code** (vendor binary `t3code`, launcher symlink
`/usr/local/bin/t3-code`). T3 Code is the open-source control plane for
coding agents (<https://t3.codes>, `pingdotgg/t3code`): an Electron desktop
app with a bundled server (loopback `127.0.0.1:3773`) that drives the agent
CLIs already installed in the sandbox (Claude Code, Codex, Grok Build, ...)
through their own subscriptions.

The switch ships off (`INSTALL_T3_CODE=0` canonical default); enable with
`gcage profile coder`, `gcage tools enable t3-code`, or `full`, then rebuild.

```sh
gcage profile coder                 # coding agents: qoder-cli, qoder-ide, t3-code
gcage tools enable t3-code          # only T3 Code
gcage t3-code login                 # prints the noVNC sign-in instructions
gcage t3-code start|status|open
gcage t3-code update               # pinned .deb, sha256 verified, swaps /opt/t3-code
gcage t3-code backup|restore
```

## Layout and state

- `/opt/t3-code` - official `.deb` unpacked by the `INSTALL_T3_CODE` image
  layer, sha256-pinned per arch (`T3_CODE_VERSION`, default `0.1.16`).
  `version.json` carries the version for `t3-code version`.
- `~/.config/t3code-v2` - Electron profile (the app overrides userData; it
  is NOT the productName). Carries the sign-in (Chromium cookies/storage)
  plus `Local State` (os_crypt metadata, so restored cookies decrypt).
- `~/.t3` - bundled server state: `userdata/secrets/` (the cloud-link
  ed25519 key pair, MCP-OAuth and server signing keys, request salt),
  `userdata/clerk/clerk-tokens.json` (the Clerk sign-in session),
  `userdata/` also holds settings and thread state; `worktrees/`
  (per-thread git checkouts), `bin/` + `caches/` (bundled binaries and
  caches - executable/derivable trees, pruned from backups).
- `~/.config/t3code-backend-recovery` - server recovery state.
- Automation: CDP loopback on `127.0.0.1:9338` (`T3_CODE_CDP_PORT`).

## Credentials, backup and restore

T3 Code credentials ride on the same two layers as every other tool:

- **Rebuild survival** - `gcage backup-secrets` copies
  `secrets/t3-code/{config,data}/` out of the container: Cookies (as a
  checkpointed sqlite3 snapshot, never a torn live copy), `Local State`,
  Network/Local Storage/Session Storage/IndexedDB, Preferences, the whole
  `userdata/` tree (all signing keys + the Clerk session) and
  `usage-host-id`. On a rebuilt container `gcage restore-secrets` pushes
  them back (anti-clobber guard: a live copy newer than `secrets/` is
  never rolled back - re-capture first or pass `--force`).
- **Live sync** - the desktop controller mirrors config + data to
  `scratchpad/t3-code/backup/` on every start (`gcage t3-code backup` to
  force), pruning `bin/`, `caches/`, `worktrees/` and Chromium caches;
  `gcage t3-code restore` pushes it back into live state.

Executable/derivable trees (`bin/`, `caches/`, `worktrees/`) never enter
either backup; `scripts/_secret_paths.sh` is the single source of truth
and `scripts/tests/test_t3_code.py` enforces the contract.

## Egress and privacy

The sentinel rule `t3-code` (process `t3code` incl. children) is fail-closed:
T3's own hosts (`t3.codes`, `app.t3.codes`), GitHub (release self-update and
provider installs) and npmjs are allowed; crash/telemetry hosts are blocked.
Provider CLIs T3 spawns run under their own comm names with their own rules.
Remote access from phone/web (T3 Connect relay) needs additional domains -
review upstream `docs/user/remote-access.md` and extend the allowlist
explicitly before enabling it.
