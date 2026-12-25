## AI Gateway (OmniRoute)

[OmniRoute](https://github.com/diegosouzapw/OmniRoute) is the **second** AI
gateway in this sandbox, running **alongside** CLIProxyAPI rather than replacing
it. Same job - one endpoint that fans out to whatever providers you log it into -
but a much larger surface: ~300 providers, routing strategies with automatic
fallback, prompt compression, per-key spend quotas, and a full dashboard. Having
both means you can point one agent at each and compare them on real traffic;
nothing about the cliproxy setup changed.

It's an npm package (a prebuilt Next.js bundle), installed globally in the image -
this container has no Docker, so their published image isn't an option. Be aware
it is **big**: ~3.3 GB installed, ~950 MB of which is the ML compression runtime
you can strip (see below). See "Why this doesn't cost you double on rebuild"
for what that meant for image size, and the fix.

**One port does everything.** Inside the container OmniRoute listens on
**`:20128`**, and that one port serves:

| Surface | Path |
| --- | --- |
| Dashboard | `/` |
| OpenAI-compatible | `/v1/chat/completions`, `/v1/models`, `/v1/embeddings`, `/v1/responses`, … |
| Anthropic-compatible | `/v1/messages`, `/v1/messages/count_tokens` |
| Gemini-compatible | `/v1beta/models/...` |
| Management API | `/api/...` |

It's published to the **host loopback only** at **`127.0.0.1:20128`** (via
`appPort`) - the numbers match on both sides because, unlike 8317, nothing on the
host claims 20128. Keep `OMNIROUTE_HOST_PORT` in `devcontainer.json` in sync if
you change it. Like every Docker port map this is fixed at container-create time,
so it applies from the next **rebuild** onward. Its live-monitoring WebSocket
(`LIVE_WS_PORT` 20129) stays on the container's loopback and is not published.

Two **credentials**, not two ports:

- **Dashboard password** - generated on first run, seeded via `INITIAL_PASSWORD`.
- **Client API key** (`sk-…`) - what an LLM client sends as its bearer token.
  `REQUIRE_API_KEY=true` is set deliberately: the published port is host-loopback
  only, but anything *inside* the container can also reach `:20128`, so the LLM
  API is not left open.

Both are created on first start by `startup.d/25-omniroute.sh` →
`scripts/omniroute-ctl.sh`, which generates `~/.omniroute/.env`, launches the
gateway, mints the client key through the management API and prints everything to
the startup console (and `/shared/logs/startup.log`):

```
[omniroute] Dashboard (host browser)    : http://localhost:20128
[omniroute] API base - from host        : http://localhost:20128/v1
[omniroute] API base - in the container : http://localhost:20128/v1   (point agents here)
[omniroute] Dashboard password          : <password>
[omniroute] Client API key (LLM calls)  : sk-<client-key>
```

Control it from the host without opening a shell:

```
./scripts/gcage omniroute status        # running? paths/URLs/credentials/ml-pack
./scripts/gcage omniroute password      # print the dashboard password
./scripts/gcage omniroute apikey        # print the client API key
./scripts/gcage omniroute url           # print the host dashboard URL
./scripts/gcage omniroute restart       # e.g. after editing .env
./scripts/gcage omniroute rotate all    # new password + new client key
./scripts/gcage omniroute update        # pull the latest npm release + restart
./scripts/gcage omniroute logs          # follow the application log
./scripts/gcage omniroute logs calls    # the captured prompts + replies
./scripts/gcage omniroute logging on    # full request/response capture on|off|status
./scripts/gcage omniroute backup        # snapshot .env + credentials + database
./scripts/gcage omniroute restore       # push that snapshot back + restart
./scripts/gcage omniroute ml-pack status # is LLMLingua-2 available?
./scripts/gcage omniroute devin-bridge  # Devin CLI Agentic Bridge wiring (dva/* models)
./scripts/gcage omniroute devin-catalog # sync the dva/* model list to Devin's live catalog
./scripts/gcage omniroute claude-setup  # snippet to point Claude Code at it
./scripts/gcage omniroute doctor        # OmniRoute's own diagnostics
```

### Pointing tools at it

Everything except Claude Code takes the `/v1` suffix:

```
OPENAI_BASE_URL=http://localhost:20128/v1
OPENAI_API_KEY=$(./scripts/gcage omniroute apikey)
```

**Claude Code is the exception** - it wants the Anthropic gateway *root*, with no
`/v1`. Getting this wrong 404s every request. `gcage omniroute claude-setup`
prints the snippet:

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://localhost:20128",
    "ANTHROPIC_AUTH_TOKEN": "sk-<client-key>"
  }
}
```

From a host-side tool swap `localhost:20128` for the host publish (same number
here); from an agent inside the container use it as-is.

### Its own scratchpad folder: `scratchpad/omniroute/`

Left alone, OmniRoute writes everything into `~/.omniroute` - which here is a
named volume: invisible from the host and gone with `gcage destroy`. So the
control script pushes both the logs and a backup out to the scratchpad bind
mount instead:

```
scratchpad/omniroute/
  logs/      app.log - server lifecycle, routing decisions, errors. OmniRoute
             rotates and prunes it itself (64 MB x 10 files, 7 days).
  backup/    .env, .dashboard-password, .api-key and storage.sqlite - refreshed
             on start/stop and every 60s, and restored automatically into a
             fresh container.
```

`APP_LOG_FILE_PATH` in `.env` is what redirects the application log there; the
rest is copied by the same 60s loop that supervises the gateway.

**The database backup is not a `cp`.** `storage.sqlite` runs in WAL mode, so the
newest pages can still be sitting in `storage.sqlite-wal` and a plain copy comes
out torn. The loop uses `sqlite3 ".backup"`, which takes a consistent snapshot of
a live database. That is also why `gcage backup-secrets` - which does a `docker cp`
of the whole directory - is the coarse safety net here and `scratchpad/omniroute/
backup/` is the authoritative copy.

**`.env` is the part you cannot lose.** `STORAGE_ENCRYPTION_KEY` in there is what
decrypts every provider credential in the database, and OmniRoute deliberately
**refuses to generate a replacement** once a database exists - a fresh key could
not read the old rows, so it would lock you out rather than silently corrupt
things. The control script therefore restores the backup *before* it generates
anything, and refuses to start if it finds a database with no `.env` beside it.
Both copies (`scratchpad/omniroute/backup/` and `secrets/omniroute/`) exist for
exactly this.

**Auto-heal.** The same loop restarts the gateway if it dies, up to
`OMNIROUTE_HEAL_MAX` (default 5) times, with the budget refilling after ten
consecutive healthy checks; attempts are appended to
`/shared/logs/omniroute-heal.log`. `omniroute serve` already supervises its own
child process, so this only catches the wrapper going away. `OMNIROUTE_HEAL=0`
disables it.

### Logging what the models actually see

Two different streams, and it's worth keeping them straight:

| | Where it goes | How to read it |
| --- | --- | --- |
| **Application log** | `scratchpad/omniroute/logs/app.log` (JSON lines) | `gcage omniroute logs` |
| **Per-call prompts + replies** | the `call_logs` table inside `storage.sqlite` | `gcage omniroute logs calls` |

This is the one real difference from cliproxy, which writes one plain-text file
per call. OmniRoute puts the captured requests in the database instead, which is
what lets the dashboard filter and cost them - but it means `ls` won't show you
anything.

```
./scripts/gcage omniroute logs            # tail -F the application log
./scripts/gcage omniroute logs errors     # just the error lines
./scripts/gcage omniroute logs calls --follow   # live prompts + replies
./scripts/gcage omniroute logging status  # what is being captured
./scripts/gcage omniroute logging off     # stop capturing prompt content
```

Capture is **on** by default (`ENABLE_REQUEST_LOGS=true`), bounded by
`CALL_LOG_RETENTION_DAYS=7` and `CALL_LOGS_TABLE_MAX_ROWS=100000` so it can't
grow the database without limit. Those rows hold complete prompts and
completions - same handling as `shared/captures/`.

### When the gateway 504s on itself

A `504` with `type: upstream_timeout` and code `DIRECT_RESPONSE_START_TIMEOUT`
is **OmniRoute giving up, not the provider failing**:

```
[504]: Direct response did not start within 30000ms - retrying on a fresh socket
```

`OMNIROUTE_DIRECT_HEADERS_TIMEOUT_MS` caps time-to-first-byte on the direct
(no-proxy) egress path. It exists to catch a silently-dropped pooled keep-alive
socket, which fails once and then succeeds on a fresh one. But the retry gets the
same budget, not a bigger one, so an upstream that is merely *slow to start*
fails twice and the client gets a 504 - roughly 10% of Claude traffic here at the
stock 30s, whose p99 time-to-first-byte was 29.2s. OmniRoute's own code calls
this a self-inflicted timeout and skips the account cooldown for it.

The stock value also makes the documented `FETCH_HEADERS_TIMEOUT_MS` (600s)
unreachable on that path, which is why the log then reports a 600000ms timeout
for a bound that fired at 30000ms. Raising the documented knob does nothing; the
one to raise is the bound above. The `.env` this repo writes sets it to 180000,
along with `STREAM_READINESS_TIMEOUT_MS` (120000 - anything below OmniRoute's own
80000 default aborts slow-but-alive upstreams) and `OMNIROUTE_CHAT_ADMISSION_QUEUE_MS`
(15000, since a heavy lease is held for the whole SSE lifetime). See the default
block in `scripts/omniroute-ctl.sh`, and `docs/omniroute-direct-headers-timeout.md`
for the full analysis.

`.env` is only written when the state dir is empty, so changing that block does
**not** touch a running install - edit `~/.omniroute/.env` and restart for that.

Before blaming the ceiling, check whether the account is simply saturated:

```
grep -c "Direct response-start timeout" scratchpad/omniroute/logs/app.log
grep -c "OAuth endpoint returned 429" scratchpad/omniroute/logs/app.log
```

If the first keeps climbing with the raised number in it, the ceiling was never
the constraint - the provider account is, and the fix is another account.

### Compression, and the ML opt-out

OmniRoute's headline feature after routing is **prompt compression**: a registry
of engines that can run alone or as a deterministic stacked pipeline. The image
installs the **full** feature set, ML runtime included, so LLMLingua-2 works out
of the box.

That runtime is most of the install's weight, and it powers exactly **one**
engine:

| Engine | Needs the ML runtime? |
| --- | --- |
| RTK (49 JSON filters), Caveman, CCR, session-dedup, headroom, omniglyph, ultra, stacked pipelines | no - pure JS |
| LLMLingua-2 (semantic token pruning via an ONNX classifier) | yes |

Measured on a clean build: **3.3 GB installed, of which ~950 MB** is
`@tensorflow/tfjs` (272 MB), `onnxruntime-node` (536 MB), `onnxruntime-web`
(92 MB), `@huggingface/transformers` (47 MB) and `@atjsh/llmlingua-2`. Removing
them reclaims ~814 MB (the set shares some files).

To build without it:

```
OMNIROUTE_PRUNE_ML=1 ./scripts/gcage rebuild
```

or flip it on a running container:

```
./scripts/gcage omniroute ml-pack status    # is it there, and how big?
./scripts/gcage omniroute ml-pack remove    # reclaim ~620 MB
./scripts/gcage omniroute ml-pack install   # put it back
```

Removing it is safe: LLMLingua-2's dependency probe fails and the engine
**fail-opens silently** - selecting it returns the text unchanged instead of
erroring - and no other engine is affected. `gcage omniroute update` remembers
which way you had it, so a version bump never silently reinstalls the stack you
removed.

Prefer the build arg over `ml-pack remove` + `ml-pack install` if you know you
want the ML runtime: putting it back needs `--legacy-peer-deps` (the package's
own tree carries an unresolvable `marked`/`marked-terminal` peer conflict), and
that re-resolve doesn't dedupe the way the original install did - measured at
4.5 GB afterwards versus 3.3 GB for a build that never pruned. A rebuild
restores the tidy layout.

### Why this doesn't cost you double on rebuild

Adding 3.3 GB to the image turned up a pre-existing disk problem worth writing
down, because it applies to anything large added to this image - not just
OmniRoute.

When the host's `uid:gid` doesn't match the image's `vscode` user, the
devcontainer CLI builds a second, derived image tagged `…-uid` whose entire
content is one layer:

```
RUN ... chown -R $NEW_UID:$NEW_GID $HOME_FOLDER
```

A `chown` rewrites metadata on every file it touches, and in an overlay
filesystem that means the layer **contains a full copy of them**. Here the host
is `1000:1003` and the image's `vscode` was `1000:1000` - only the group differs,
but that is enough to trigger the whole recursive chown. With OmniRoute's npm
tree sitting in `/home/vscode`, that layer went from ~0.95 GB to **4.11 GB**:
the entire install, stored a second time, rebuilt on every `gcage rebuild`.

The fix is in the Dockerfile - global npm packages go to **`/opt/npm-global`**
instead of `/home/vscode`:

```dockerfile
ENV NPM_CONFIG_PREFIX="/opt/npm-global"
ENV PATH="/opt/npm-global/bin:$PATH"
```

`chown -R $HOME` no longer sees them, so they are stored once. Two details worth
knowing:

- Those `ENV` lines sit immediately **before** the OmniRoute install, not next to
  the first `PATH` line. An `ENV` invalidates every layer below it, and up top
  that would rebuild Claude Code, multica, agy and CLIProxyAPI every time this
  block is touched.
- Global packages now live outside fnm's per-version directory, so they survive a
  node version bump. The trade-off: natively-compiled deps (`better-sqlite3`) are
  built against one node major, so after a major bump run
  `gcage omniroute update`.

If you want the `-uid` layer gone entirely rather than merely small, make the
image's `vscode` group match your host's (`id -g`) so the CLI's own
`OLD_GID = NEW_GID` check short-circuits and it never runs the chown at all.

**Build cache**: `gcage rebuild` already prunes dangling images, and BuildKit's
cache is what grows. `gcage prune --build-cache` clears it, but note that most of
it is usually *in use* (`docker system df` shows `0B` reclaimable) - that portion
is what makes rebuilds fast and clearing it only means the next build is slower,
not that space was leaking.

Two caveats worth knowing, both found the hard way:

- **`npm --omit=optional` does not work here.** Those packages are declared as
  `optionalDependencies` but are reached as regular dependencies of the shipped
  bundle, so npm installs them regardless. Removing the directories is the only
  thing that actually shrinks the install.
- The TinyBERT model LLMLingua-2 uses (~57 MB) is **not** in the image - it
  downloads lazily into `~/.omniroute/models/llmlingua` on the first call, which
  puts it on the named volume rather than in the image.

### Kimi: the gateway is patched onto `kimi.ai`

Kimi split its domains, and OmniRoute hasn't caught up:

| Domain | Page title | Who it serves |
| --- | --- | --- |
| `www.kimi.ai` | *Kimi AI with K3 \| Built for Agentic Coding & Knowledge Work* | international |
| `www.kimi.com` | *Kimi AI 官网 - K3 上线…* | China mainland |

OmniRoute 3.8.49 - and `main` as of 2026-08-22 - hardcodes `www.kimi.com` and
its own comment still calls that "International consumer chat". There is no
issue or PR upstream about it, and no per-connection override: it is
`const BASE_URL` in `open-sse/executors/kimi-web.ts`, inlined into ~180 places
in the compiled bundle. So this sandbox patches it.

It matters for the **web-cookie** provider specifically. A browser session
captured on `kimi.ai` is scoped to that domain and will not authenticate
against `kimi.com`, so with stock OmniRoute an international account simply
cannot connect. (OAuth is unaffected - both `auth.*` hosts share one backend.)

```
./scripts/gcage omniroute kimi-host                 # what is it pointing at?
./scripts/gcage omniroute kimi-host www.kimi.ai     # international (default)
./scripts/gcage omniroute kimi-host www.kimi.com    # China mainland
```

The choice is stored as `OMNIROUTE_KIMI_WEB_HOST` in the gateway's `.env`, so
it is backed up and survives a rebuild, and it is re-applied automatically on
every start and after `gcage omniroute update` - an npm reinstall restores
upstream's `www.kimi.com` otherwise.

Two details, both learned by getting them wrong first:

- The rewrite is scoped **by file content**, to files that also mention the
  `kimi.gateway.chat.v1.ChatService` RPC path or the `kimi-web` provider id -
  the compiled chunk filenames are content hashes that change every release.
  The dashboard's i18n bundles move too - they describe the provider as
  "consumer chat via www.kimi.com (international)", in ~43 languages, which is
  now simply the wrong domain.
- The hostname is rewritten with **and without** a scheme, because the bare
  form appears in the "log in at … and capture access_token" instruction -
  leaving that on the other domain sends you to capture a session that cannot
  work.
- The `/code?aff=omniroute` affiliate URL moves with the host too. That looks
  like collateral damage but is required: upstream's own comment notes the
  dashboard's **Open {host}** button is built from that URL and that "origin,
  not path, decides localStorage access". Pin it to `.com` while the gateway
  points at `.ai` and the dialog sends you to copy a token that cannot
  authenticate. The referral rides on the `aff=omniroute` query parameter,
  which the hostname rewrite leaves intact.
- The swap is **whole-domain**, so every subdomain moves together:
  `www.kimi.com` (web chat + the Open button), `api.kimi.com` (the Kimi Coding
  API base) and `auth.kimi.com` (the OAuth device flow). Verified equivalent
  first: the Connect-RPC endpoint returns the same `unauthenticated` payload on
  both, `/coding/v1/messages` the same `401`, and the OAuth endpoints the same
  `client_id is required`. `platform.kimi.*` serves on both, so switching back
  doesn't invent a host that isn't there.
- `kimi.moonshot.cn`, the legacy China host, is a different domain and is left
  alone.

After switching, **hard-reload the dashboard** (Ctrl+Shift+R) - the Add-token
dialog is served from hashed static chunks your browser has already cached.

Verified before patching: both hosts serve the same
`/apiv2/kimi.gateway.chat.v1.ChatService/Chat` endpoint and return the same
`unauthenticated` payload, so the swap is a straight substitution rather than a
different API.

### The Devin CLI Agentic Bridge (`dva/*` models)

OmniRoute ships a built-in **Devin CLI Agentic Bridge** provider that shells out
to the locally-installed `devin` binary (installed natively in the image; see
`gcage devin`). It runs that child with `HOME` forced to `$DEVIN_AGENTIC_HOME`,
and its executor (`open-sse/executors/devin-cli-agentic.ts`) **refuses to run**
unless that variable is an absolute path that is either exactly `/home/bridge`
or contains `/.sandbox/` - otherwise every `dva/*` request 500s with
`DEVIN_AGENTIC_HOME must be an absolute path inside the bridge sandbox`. Stock
OmniRoute never sets it, so the provider is dead on arrival.

This sandbox wires it on every start:

```
./scripts/gcage omniroute devin-bridge         # show the wiring + devin login state
./scripts/gcage omniroute devin-bridge apply    # re-apply without a restart
```

`ensure_devin_bridge` (in `omniroute-ctl.sh`) points `DEVIN_AGENTIC_HOME` at
`~/.sandbox/devin` - under the `vscode` home, so it satisfies the `/.sandbox/`
rule while needing no root, no chown and no rebuild - creates it, and **symlinks
the real Devin login into it** (`.config/devin` and `.local/share/devin` -> the
user's actual dirs) so the bridged child authenticates with one shared session
that stays fresh as tokens refresh. The value is stored as `DEVIN_AGENTIC_HOME`
in the gateway's `.env`, so it is backed up and survives a rebuild, and it is
re-applied on every start (an install provisioned before this wiring existed
self-heals on its next start). Because OmniRoute reads the variable at process
start, a change only takes effect after a **restart** - which you time, since
the gateway serves live agent traffic.

One prerequisite the wiring can't supply: `devin` itself must be logged in
(`~/.local/share/devin/credentials.toml`). If it isn't, the bridge stops 500ing
but 401s instead; `devin-bridge` reports this and points you at `gcage devin
login`.

#### Model catalog sync

OmniRoute validates every `dva/*` request against a **hand-curated model catalog
baked into its compiled Webpack chunks**. It checks this list before forwarding
the request.

Because this list drifts from the live models your account can access, many models
(like `swe-2-flash-medium` and `swe-1-6-slow`) are rejected with `400 unknown_devin_model`
before they ever reach Devin.

```
./scripts/gcage omniroute devin-catalog          # counts + whether we've synced
./scripts/gcage omniroute devin-catalog sync     # pull the live catalog now
```

`ensure_devin_catalog` pulls your live catalog using `devin models list --format json`
and uses a Python script (`scripts/omniroute-devin-catalog.py`) to safely inject the
array into OmniRoute's anonymous Webpack modules without disabling validation. 
It re-applies on every start and after `gcage omniroute update`. A synced catalog 
only takes effect after a **restart** (the chunks load at process start).

Two caveats. It needs `devin` logged in (same login as the bridge); if it can't
read the catalog it leaves the shipped one untouched. And it does **not** fix
OmniRoute's separate reasoning-effort quirk: its core strips `-low/-medium/-high`
from `claude-opus-5-*` / `claude-sonnet-5-*` ids, so those tiers 400 even once
they're in the catalog. The `swe-*`, `gpt-*`, `gemini-*` and fusion families are
unaffected.

### How the control script authenticates

Worth recording, because it is not the mechanism upstream documents first.
OmniRoute's default for local CLI auth is an HMAC of the machine ID sent as
`x-omniroute-cli-token`. That **does not work in this image**: `node-machine-id`
finds nothing usable (the base image ships an empty `/etc/machine-id`), so
`getCliToken()` returns an empty string and every management call goes out
unauthenticated - including `omniroute api ...`.

So `omniroute-ctl.sh` uses the other supported path: the password → scoped-token
exchange that `omniroute connect` performs. On first start it exchanges the
generated dashboard password for an **admin-scoped token**, saved as the CLI
context `sandbox` in `~/.omniroute/config.json`, and every later management call
(minting the client key, reading the logs) rides on that. `config.json` is in the
backup set, so a restored container is already authenticated and never has to
re-connect.

### Which gateway should I use?

Both are running; pick per tool by pointing it at one port or the other.

- **CLIProxyAPI (`:8318` on the host)** - smaller, a Go binary, provider logins by
  OAuth through the Management Center. Mature here, and it's what the existing
  sections above document.
- **OmniRoute (`:20128` on the host)** - far more providers and free tiers, real
  routing/fallback policies, prompt compression, spend quotas, usage analytics,
  an MCP server and an Anthropic-native `/v1/messages` surface.
- **AIStudio2API (`:2048` on the host)** - specialized gateway that converts
  Google AI Studio Playground and Build sessions into standard OpenAI, Anthropic,
  and Gemini-compatible API endpoints with its own WebUI.

They keep entirely separate state, credentials, logs and backups, so nothing you
do in one affects the other. When you're ready to retire one, its integration is
self-contained: the Dockerfile install block, the `appPort` entry, the volume
(in **both** `devcontainer.json` and `scripts/link-folder.py`), the `startup.d`
script, the `_secret_paths.sh` line, the `gcage` subcommand and these sections.

