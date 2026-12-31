## Kimi Code and the Grok CLI

Two more coding agents alongside Claude Code, multica and Antigravity:
[Kimi Code](https://moonshotai.github.io/kimi-code/) (`kimi`, from Moonshot AI)
and the [Grok CLI](https://x.ai/cli) (`grok` — plus an `agent` alias; see note below — from xAI). Both are
installed natively in the Dockerfile, like every other tool here, and both are
wired into the same three conventions the rest of the sandbox follows.

### The split: binary in `/opt`, data in a volume

Both are single self-updating binaries in the 160-180 MB range, and both let you
configure the binary location and the data location independently. That's worth
using:

| | Kimi Code | Grok CLI |
| --- | --- | --- |
| Binary | `/opt/kimi-code/bin/kimi` | `/opt/grok/bin/{grok,agent}` → `/opt/grok/downloads` |
| Data | `~/.kimi-code` (named volume) | `~/.grok` (named volume) |
| Working dir | `/scratchpad/kimi` | `/scratchpad/grok` |
| Log | `scratchpad/kimi/logs/kimi-code.log` | `scratchpad/grok/logs/unified.jsonl` |
| Credential backup | `scratchpad/kimi/backup/` + `secrets/kimi/` | `scratchpad/grok/backup/` + `secrets/grok/` |
| Version pin | `KIMI_CODE_VERSION` build arg | `GROK_CLI_VERSION` build arg |

Keeping the binaries out of `$HOME` is the same disk-size fix as
`NPM_CONFIG_PREFIX` for OmniRoute: when the host uid:gid doesn't match the
image's `vscode`, the devcontainer CLI adds a derived image whose one layer is
`chown -R $HOME`, and a chown rewrites metadata on every file it touches - so
anything under `$HOME` at build time is stored **twice**. 334 MB of agent
binaries is not the 4.11 GB OmniRoute cost, but it's free to avoid.

Kimi takes `KIMI_INSTALL_DIR` and `KIMI_CODE_HOME` as two separate knobs, so
that split is native. Grok honours `GROK_BIN_DIR` for its entry points but
hardcodes `$HOME/.grok/downloads` for the payload and then symlinks the former
at the latter - so `~/.grok/downloads` is pre-created as a symlink into
`/opt/grok/downloads`. Every path the tool computes still resolves; the 160 MB
just isn't in `$HOME`. `grok-ctl.sh` re-asserts that link on every start.

The data directories are named volumes, so sessions, memory and logins survive
`gcage rebuild` and `gcage down`/`gcage up` the same way `~/.claude` does.

### Command collision: `agent` resolves to Grok CLI, not Cursor CLI

Both Grok CLI and Cursor CLI ship an `agent` command inside the container:

- `.devcontainer/Dockerfile` prepends `/opt/grok/bin` to `PATH` (where Grok CLI
  installs both `grok` and `agent`).
- Later in the build, Cursor CLI symlinks `/usr/local/bin/agent` and
  `/usr/local/bin/cursor-agent`.

Because `/opt/grok/bin` comes before `/usr/local/bin` on `PATH`, running bare
`agent` invokes **Grok CLI**, not Cursor CLI. Existing `PATH` ordering is kept
intact so Grok CLI users are not broken.

To avoid ambiguity, always call the tool-specific name:

| Tool | Unambiguous command | Bare `agent`? |
| --- | --- | --- |
| Grok CLI | `grok` | Yes (wins `PATH` precedence) |
| Cursor CLI | `cursor-agent` | No (shadowed by `/opt/grok/bin/agent`) |

See [`vibe-and-cursor.md`](vibe-and-cursor.md) for full Cursor CLI usage.

### Logs on the host

Neither CLI has a full-path override for its log directory that survives being
launched from an ordinary shell (Kimi's `KIMI_CODE_LOG_DIR_NAME` only renames
the leaf; Grok's `GROK_LOG_FILE` only applies to processes that inherit it), so
the control scripts symlink the directory instead. That catches every
invocation, however it was started:

```
~/.kimi-code/logs -> /scratchpad/kimi/logs
~/.grok/logs      -> /scratchpad/grok/logs
```

```
./scripts/gcage kimi logs tail      # follow kimi-code.log
./scripts/gcage grok logs json 20   # pretty-print the last 20 NDJSON lines
./scripts/gcage grok logs errors    # just the error/warn lines
```

The **conversations** aren't in there. Kimi keeps them in
`~/.kimi-code/sessions` (`gcage kimi sessions`, or `kimi -S` to resume) and Grok
in `~/.grok` (`grok sessions`) - both inside the named volumes, deliberately, so
they don't sprawl onto the host. If you want the prompts and completions in a
readable form, route the agent through one of the two gateways instead: that's
what their request logging is for.

### The Kimi web UI from a host browser

`kimi web` runs Kimi Code's local server and web UI on port 58627. Two things
stand between it and a browser on your machine, and only one of them is a real
obstacle:

- **The bind.** By default it listens on 127.0.0.1 *inside the container*, which
  nothing outside can reach. Pass `--host` to bind 0.0.0.0.
- **The DNS-rebinding check.** Not an obstacle in practice: Kimi allows
  `localhost`, `127.0.0.1`, `*.localhost` and **any bare IP** by default, so both
  routes below pass without `--allowed-host`. A wrong `Host` header gets a 403
  with the exact `KIMI_CODE_ALLOWED_HOSTS=` / `--allowed-host` fix in the body.

Every route stays behind the bearer token printed at startup, which is
persistent (`~/.kimi-code/server.token`, backed up like the rest), so the
`#token=` URL keeps working across restarts and rebuilds.

**Stable, and what the sandbox is set up for** - container port 58627 is in
`appPort`, published host-loopback-only on **host port 58628** (the host-side
`kimi` CLI always binds 58627 itself, so the map must not claim it or the
container cannot start while any kimi session runs on the host):

```
kimi web --host --no-open        # in the container
# then open http://localhost:58628/#token=<token> on the host
```

Like every Docker port map this is fixed at create time, so it applies from the
next rebuild onward.

**Right now, without a rebuild** - the host can reach the container on the
docker bridge directly (the ufw rule that blocks the bridge is for the
*container → host* direction, not this one). `kimi web --host` prints the URL
itself as `Network:`:

```
Network:  http://172.17.0.2:58627/#token=<token>
```

That IP changes on every container recreate, which is exactly why the `appPort`
map is worth having. It is also *wider* exposure than the map: binding 0.0.0.0
opens the port to anything that can reach the bridge, whereas the published map
is `127.0.0.1` on the host only.

On a non-loopback bind Kimi disables `POST /api/v1/shutdown` and the PTY
`/api/v1/terminals/*` routes (404). `--allow-remote-terminals` puts the web
UI's shell back; it is a remote shell into the sandbox, so decide deliberately.

### Credentials, backup and restore

Kimi's provider API key lives in plaintext in `~/.kimi-code/config.toml`; Grok's
OIDC access and refresh tokens live in `~/.grok/auth.json`. Both are covered
twice:

- `scripts/_secret_paths.sh` lists them, so `backup-secrets.sh`,
  `restore-secrets.sh` and `post_install.py` pick them up like every other
  credential. Kimi is listed file by file rather than as a directory - its data
  dir also holds the session store, a query cache and a telemetry spool, none of
  which belong in `secrets/`.
- `kimi-ctl.sh` / `grok-ctl.sh` snapshot them into `scratchpad/<tool>/backup/`
  on every container start and every 120 s, and restore anything **missing**
  into a fresh data dir on start - never overwriting a newer live login. Grok's
  access token rotates mid-session, which is why this is a loop rather than a
  one-off.

```
./scripts/gcage kimi backup     # snapshot now
./scripts/gcage grok restore    # push the snapshot back over live state
./scripts/backup-secrets.sh    # host-side pull into secrets/, covers both
```

### Day to day

```
./scripts/gcage kimi status     # version, paths, model, region, login state
./scripts/gcage grok status     # version, paths, payload size, login state
./scripts/gcage kimi update     # reinstall the binary (or `gcage upgrade` for everything)
./scripts/gcage grok update 1.0.5   # pin to a specific version live
```

First run needs a login inside the container - `gcage shell`, then `kimi login`
or `grok login`. Both use a device-code flow, so no callback port has to be
published; you paste the code into a browser on the host. After that,
`backup-secrets.sh` (or just waiting 120 s for the loop) makes it durable.

`startup.d/30-kimi.sh` and `35-grok.sh` run `ensure` on every container start,
which is what makes both come back by themselves after `gcage down` / `gcage up`,
and come back **logged in** after `gcage rebuild`.

