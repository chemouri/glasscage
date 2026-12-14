## AI Gateway (CLIProxyAPI)

[CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) runs inside the
container as an **AI gateway** - a single OpenAI/Anthropic/Gemini-compatible
endpoint that fans out to whatever providers you log it into. Because this
container has no Docker, it runs as a native binary (installed in the image), not
via their `docker-compose`.

**One port does everything.** Inside the container the gateway listens on
**`:8317`**, and that one port serves the provider-compatible **LLM API**
(`/v1/chat/completions`, `/v1/messages`, Gemini endpoints), the **management
API** (`/v0/management/...`), and the
[Management Center **WebUI**](https://github.com/router-for-me/Cli-Proxy-API-Management-Center)
(`/management.html`) - there is no separate LLM/management port.

It's published to the **host loopback only** at **`127.0.0.1:${CLIPROXY_HOST_PORT}`**
(default **`8317`**; `glasscage up` and `glasscage rebuild` automatically probe
`8317..8350` on `127.0.0.1` and pick the first free host port — e.g. `8318` if
another service already holds `8317` on your machine — or honor an explicit
`CLIPROXY_HOST_PORT` env var). Nothing on the LAN can reach it, and both keys
below are required. Run `glasscage cliproxy url` to print the live host URL.

Two **keys**, not two ports:

- **Management key** - for the WebUI / admin API (`remote-management.secret-key`).
- **Client API key** (`sk-…`) - what an OpenAI/Anthropic/Gemini client sends as its
  bearer token to the LLM endpoints (config `api-keys`).

Both are generated on first start by `startup.d/20-cliproxy.sh` →
`scripts/cliproxy-ctl.sh`, which seeds `~/.cli-proxy-api/config.yaml`, launches the
gateway, and prints them to the startup console (and `/shared/logs/startup.log`):

```
[cliproxy] Management UI (host browser): http://localhost:8318/management.html
[cliproxy] API base - from host        : http://localhost:8318
[cliproxy] API base - in the container : http://localhost:8317   (point agents here)
[cliproxy] Management key (WebUI/admin) : <mgmt-key>
[cliproxy] Client API key (LLM calls)  : sk-<client-key>
```

Open the WebUI at `http://localhost:8318/management.html` and paste the management
key (the API address auto-detects to `http://localhost:8318`). An LLM client on the
host points at `http://localhost:8318/v1` with the client API key; an **agent
inside the container** points at `http://localhost:8317` (same key).

Control it from the host without opening a shell:

```
./scripts/gcage cliproxy status     # running? config/log/URLs/keys
./scripts/gcage cliproxy key        # print the management key
./scripts/gcage cliproxy apikey     # print the client API key
./scripts/gcage cliproxy url        # print the host UI URL
./scripts/gcage cliproxy restart    # e.g. after editing config.yaml
./scripts/gcage cliproxy rotate     # new management key + restart
./scripts/gcage cliproxy update     # pull the latest release + restart
./scripts/gcage cliproxy logs       # newest per-request logs (prompts + replies)
./scripts/gcage cliproxy logging on # full request/response logging on|off|status
./scripts/gcage cliproxy backup     # snapshot config.yaml + keys to scratchpad
./scripts/gcage cliproxy restore    # push that snapshot back + restart
```

### Its own scratchpad folder: `scratchpad/cliproxy/`

Left alone, the gateway writes everything into its auth dir - which here is a
named **volume**, so its logs are invisible from the host and its config dies
with `gcage destroy`. Both are redirected to one host-visible folder instead:

```
scratchpad/cliproxy/          # /scratchpad/cliproxy in the container
├── logs/                     # one .log file per LLM call (see below)
└── backup/                   # config.yaml + .management-key + .api-key
```

That works through `WRITABLE_PATH`, the gateway's own "where may I write" knob,
which `cliproxy-ctl.sh` exports as it launches. (`MANAGEMENT_STATIC_PATH` pins
the WebUI asset back to the state dir, which `WRITABLE_PATH` would otherwise
move too.) Override with `CLIPROXY_SCRATCH_DIR`.

**Config + credential backup/restore.** `backup/` holds `config.yaml`, both
gateway keys, and **every provider OAuth token** (`claude-<email>.json`,
`xai-….json`, …). It's refreshed on every start and stop and by a 60s loop while
the gateway runs (`CLIPROXY_SYNC_INTERVAL=0` disables it, `gcage cliproxy backup`
forces one). The loop is what makes it trustworthy: the WebUI rewrites
`config.yaml` whenever you add a provider, and the gateway rewrites token files
continuously as it auto-refreshes them, both with no hook to react to - a
snapshot from two days ago can hold refresh tokens that have since rotated out.

On start into an **empty** state dir - a fresh container, or after `gcage destroy`
dropped the volume - the backup is copied back in before anything is generated,
so the keys, provider logins and model setup all come back untouched. Restoring
never clobbers live files unless you ask: `gcage cliproxy restore` is the explicit
overwrite-and-restart. Logging a provider *out* is mirrored too, so a removed
credential doesn't reappear - but only while the live dir still has tokens, so
one tick against a wiped state dir can never empty the backup.

`secrets/cliproxy/` still exists and `gcage backup-secrets` still works; this just
means you no longer have to remember to run it.

**Auto-heal.** The same loop supervises the gateway - nothing else did, so a
crash meant it stayed down until the next container start. If the process is
gone it relaunches it and appends a line to `/shared/logs/cliproxy-heal.log`:

```
[2026-08-18T08:30:57+00:00] gateway is down - restarting (attempt 1/2)
[2026-08-18T08:30:59+00:00] restarted, pid 7129
```

After `CLIPROXY_HEAL_MAX` (default 5) failed restarts it stops trying and says
so, rather than relaunching a broken binary every minute; the budget refills
after ten consecutive healthy checks. `CLIPROXY_HEAL=0` turns it off, and
`gcage cliproxy status` shows the last heal line. Gateway stdout is appended to
`/shared/logs/cliproxy.log` rather than truncated, so the previous run's last
words survive the restart.

### Logging what the models actually see

`request-log: true` (seeded by default) makes the gateway log the **AI traffic**,
not just admin calls: for every request through `/v1/chat/completions`,
`/v1/messages`, the Gemini endpoints and the rest, one file capturing the
inbound prompt/messages/params, the payload as translated for the upstream
provider, the response including streaming chunks, token usage, finish reason,
and any upstream error.

```
./scripts/gcage cliproxy logging status   # request-log / logging-to-file / size cap
./scripts/gcage cliproxy logging on       # or off - edits config.yaml + restarts
./scripts/gcage cliproxy logs             # newest 20 files
./scripts/gcage cliproxy logs last        # dump the most recent one
./scripts/gcage cliproxy logs tail        # follow live
./scripts/gcage cliproxy logs errors      # only the error-*.log ones
./scripts/gcage cliproxy logs clean       # delete them all
```

Or just read them on the host - they're plain text in
`scratchpad/cliproxy/logs/`, named
`v1-chat-completions-2026-08-18T142233-<request-id>.log`.

Two knobs that are easy to confuse:

| Key | What it does |
| --- | --- |
| `request-log` | The AI traffic: prompts, completions, streaming chunks, usage. One file per request. |
| `logging-to-file` | Only the gateway's **own** application log. Left `false` so that keeps going to `/shared/logs/cliproxy.log`. |

`logs-max-total-size-mb: 512` caps the directory (the gateway's own default is
unlimited, and full-prompt logs grow fast); the oldest files are deleted first.
Raise it with `CLIPROXY_LOGS_MAX_MB` before the config is seeded, or edit the
key. **These logs contain complete prompts and completions** - same privacy
posture as `shared/captures/`, so don't ship them anywhere.

**Staying current.** The project ships near-daily releases. The image installs
the latest at build (set `CLI_PROXY_API_VERSION` to pin), `gcage rebuild` lands on
latest again, and `gcage upgrade` updates the gateway alongside Claude/multica/agy.
The WebUI panel auto-updates from GitHub at runtime, so a restart refreshes it.

### Folding providers into `openai-compatibility`

One aggregator often hands you several keys, and it's tempting to spread them
over `openai-compatibility`, `codex-api-key` and `claude-api-key`. Those three
are not flavours of the same thing - they speak different upstream protocols:

| Config section | Upstream call |
| --- | --- |
| `openai-compatibility` | `POST {base-url}/chat/completions` |
| `codex-api-key` | `POST {base-url}/responses` |
| `claude-api-key` | `POST {base-url}/v1/messages?beta=true` |

So folding them all into `openai-compatibility` is fine **if** the provider
serves those models over `/v1/chat/completions` (any OpenAI-compatible
aggregator does), and the `base-url` has to gain the `/v1` that the Claude
executor used to append itself. What you give up: `/v1/messages/count_tokens`
for Claude-format clients and `/responses`+`responses/compact` for Codex ones.
If a reasoning model then misbehaves through a Claude client, set
`is-compat: true` on that model to preserve its thinking blocks.

`api-key-entries` takes as many keys as you like - each one becomes its own
credential, picked by weighted round-robin - but **they are pooled across every
model in their block**. Keys that are each valid for a different set of models
therefore need one block each:

```yaml
openai-compatibility:
  - name: acme-kimi
    base-url: https://api.example.com/v1
    api-key-entries:
      - api-key: sk-...aaa          # only this key is used for the models below
      - api-key: sk-...bbb          # a second key for the same models
        weight: 3                   # weighted share; default 1, max 1,000,000
    models:
      - name: kimi-k3               # upstream name
        alias: fun-kimi-k3          # what clients see; "" exposes the name as-is
  - name: acme-glm                  # different key, different models -> own block
    base-url: https://api.example.com/v1
    api-key-entries:
      - api-key: sk-...ccc
    models:
      - name: glm-5.3
        alias: ""
```

Edit `~/.cli-proxy-api/config.yaml` and the file watcher hot-reloads it - no
restart - and the startup log tells you whether it took:
`… 3 clients (… + 3 OpenAI-compat)`, one per key entry. `gcage cliproxy logs` is
the fastest way to see what a folded model actually sent upstream.

### Telling duplicate models apart

Once several providers are merged behind one endpoint, two of them can advertise
the same model name and `/v1/models` gives you one ambiguous entry. Aliases are
one fix, but not the only one - there are three mechanisms, and they compose:

| Mechanism | Where | Effect |
| --- | --- | --- |
| `models[].alias` | per model | Renames it for clients (`kimi-k3` → `fun-kimi-k3`). |
| `prefix` | per provider entry | Adds a namespaced id (`a/glm-5.3`) without renaming anything. |
| `force-model-prefix` | global | Makes the *bare* name resolve only to unprefixed credentials. |

Prefixes are additive by default: a provider with `prefix: a` is reachable as
both `a/glm-5.3` **and** the bare `glm-5.3`, so the bare name stays ambiguous
across providers. Setting `force-model-prefix: true` is what makes it strict -
then the bare name reaches only the credential that has no prefix, and every
other one must be addressed through its prefix. Three providers all exposing
`glm-5.3`, two prefixed, one not:

```
force-model-prefix: false        force-model-prefix: true
  glm-5.3    → ambiguous           a/glm-5.3  → vendorA
  a/glm-5.3  → vendorA             b/glm-5.3  → vendorB
  b/glm-5.3  → vendorB             glm-5.3    → vendorC (the unprefixed one)
```

`owned_by` in the `/v1/models` response also names the provider entry the model
came from, which is the quickest way to check what a merged list resolved to -
but most clients ignore it, so it's a diagnostic, not a routing mechanism. Use
aliases when you want clients to see a friendly name, prefixes when you want a
whole provider namespaced without touching its model list.

**Seeded configs set `force-model-prefix: true`**, because a prefix that only
*adds* a name isn't a namespace. It's a no-op until you set a prefix somewhere,
so it costs nothing to have on from the start. Two things worth knowing:

- Several provider entries may **share** one prefix, so a vendor selling models
  through three blocks still presents one namespace (`apikeyFun/kimi-k3`,
  `apikeyFun/glm-5.3`, `apikeyFun/deepseek-v4-pro`). Aliases become redundant at
  that point - set `alias: ""` and the upstream name is used.
- OAuth credentials can be namespaced too: add `"prefix": "…"` to the auth JSON
  in `~/.cli-proxy-api/` and every model that credential serves moves under it.
  The gateway preserves the field when it rewrites the file to refresh tokens.

**Finding collisions.** `/v1/models` won't show you one: duplicate ids collapse
into a single entry, so the shadowed provider is simply invisible. Ask each
credential what it serves instead:

```
curl -sG http://localhost:8317/v0/management/auth-files/models \
  --data-urlencode "name=antigravity-you@example.com.json" \
  -H "Authorization: Bearer $(./scripts/gcage cliproxy key)"
```

A real example from this sandbox: both an Antigravity login and a Claude
subscription offer `claude-sonnet-4-6` - and they are not the same model
(Antigravity's is the *Thinking* variant). Four identical requests to that name
went to two different upstreams, alternating:

```
api.anthropic.com                    ← Claude subscription
daily-cloudcode-pa.googleapis.com    ← Antigravity
api.anthropic.com
daily-cloudcode-pa.googleapis.com
```

Not "one gets ignored" - round-robin across two accounts, two quotas and two
behaviours under one name. Adding `"prefix": "agy"` to the Antigravity auth JSON
fixed it: the bare name now resolves only to the subscription (4/4 requests),
and Antigravity's variant stays reachable as `agy/claude-sonnet-4-6`. The
`/v1/messages` request logs are what proves which upstream actually served a
call - `gcage cliproxy logs last`.

That prefix-on-OAuth is a **breaking** change though, so leave OAuth credentials
unprefixed unless you actually have a collision: with `force-model-prefix: true`
a prefixed credential stops answering to the bare name entirely, so every client
pointed at `claude-opus-5` has to be updated to the prefixed id, and a fresh
OAuth login writes a new file without your hand-added prefix. Prefixing a
paid aggregator's block is free; prefixing the credentials your daily clients
use is not.

### Thinking effort, in one syntax across providers

**The standard fields work, and are the first choice.** Send
`reasoning_effort` on an OpenAI-shaped request or `thinking.budget_tokens` on an
Anthropic-shaped one and the gateway translates it for whichever upstream it
routes to. All three of these arrive at the same place - `effort: low` on
Anthropic's adaptive thinking:

```
client sent reasoning_effort: "low"            -> "thinking":{"type":"adaptive"}, "effort":"low"
client sent thinking.budget_tokens: 1024       -> "thinking":{"type":"adaptive"}, "effort":"low"
client sent model: "claude-opus-5(low)"        -> "thinking":{"type":"adaptive"}, "effort":"low"
```

That third form is **CLIProxyAPI's own convention, not part of any provider's
API** - `internal/thinking/suffix.go`, undocumented in `config.example.yaml`.
It exists because most chat clients let you pick a model string and nothing
else: no way to add `reasoning_effort` to the body. Encoding the effort in the
model name is the escape hatch for those. If your client *can* set the body
field, use the standard field.

Either way, one suffix or field is translated into whatever the chosen upstream
speaks - measured on this sandbox:

| You send | The upstream actually receives |
| --- | --- |
| `claude-opus-5(low)` | `"thinking":{"type":"adaptive"}` + `"effort":"low"` |
| `claude-opus-5(none)` | `"thinking":{"type":"disabled"}` |
| `agy/claude-sonnet-4-6(low)` | `"thinkingLevel":"low"` (Antigravity dialect) |
| `apikeyFun/glm-5.3(high)` | `"reasoning_effort":"high"` (OpenAI dialect) |

Accepted values are the levels `none`, `auto`, `minimal`, `low`, `medium`,
`high`, `xhigh`, `max`, or a raw token budget - `claude-opus-5(16384)`. Levels
and budgets are two views of one scale, and a budget is snapped to the nearest
level for providers that only take levels (`(8192)` arrived as `effort: medium`):

```
none 0 · auto -1 · minimal 512 · low 1024 · medium 8192
high 24576 · xhigh 32768 · max 128000
```

It composes with everything else: `agy/claude-sonnet-4-6(low)` applies the
prefix *and* the effort. A level a model doesn't support is clamped to the
nearest one it does, and `thinking: levels: [...]` on a config model entry
narrows the allowed set (the WebUI calls this "Allowed thinking levels").

The suffix is **request-time only - it never appears in `/v1/models`**, so a
client with a fixed model dropdown can't pick one. Pin a variant as its own
client-visible id instead, by putting the suffix in the upstream name:

```yaml
models:
  - name: glm-5.3(high)      # what the gateway resolves and strips
    alias: glm-5.3-high      # what clients see and select
```

Verified end to end: the client calls `glm-5.3-high`, the upstream sees model
`glm-5.3` with high reasoning effort.

**Try it.** No configuration is needed for any of this - it's gateway
behaviour, not a setting. From the host (`:8318`; use `:8317` inside the
container):

```bash
KEY=$(./scripts/gcage cliproxy apikey)

# 1. the suffix - the client only chooses a model string
curl -s http://localhost:8318/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model":"claude-opus-5(minimal)","max_tokens":100,
       "messages":[{"role":"user","content":"Reply with one word: ok"}]}'

# 2. the standard OpenAI field, same effect
curl -s http://localhost:8318/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model":"claude-opus-5","reasoning_effort":"low","max_tokens":2000,
       "messages":[{"role":"user","content":"Reply with one word: ok"}]}'

# 3. the standard Anthropic field, on /v1/messages
curl -s http://localhost:8318/v1/messages \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model":"claude-opus-5","thinking":{"type":"enabled","budget_tokens":1024},
       "max_tokens":4000,"messages":[{"role":"user","content":"Reply with one word: ok"}]}'
```

To see what any of them actually sent upstream - the whole point of the request
logs - read the newest one:

```
./scripts/gcage cliproxy logs last | grep -A3 thinking
```

Two things to keep in mind when testing: a budget must stay below `max_tokens`,
and a level costs tokens whether or not the answer is long (`(low)` is 1024
thinking tokens), so start at `(minimal)` or `(none)`.

**For your own client, `reasoning_effort` is the one knob.** Send it on
`/v1/chat/completions` and it reaches whatever protocol the model routes to -
measured across three of them:

| Sent to the gateway | Model | Upstream received |
| --- | --- | --- |
| `reasoning_effort: minimal` | `claude-opus-5` | `effort: low` (clamped - adaptive has no minimal) |
| `reasoning_effort: xhigh` | `claude-opus-5` | `effort: max` |
| `reasoning_effort: high` | `agy/gemini-3-flash` | `thinkingConfig:{thinkingLevel:"high",includeThoughts:true}` |
| `reasoning_effort: max` | `apikeyFun/glm-5.3` | `reasoning_effort: high` (clamped to declared levels) |

It accepts the full vocabulary, not just OpenAI's three:
`none|minimal|low|medium|high|xhigh|max|auto`. Anything a model doesn't support
is **clamped to the nearest level it does**, so sending `max` everywhere is safe
- you never get a 400 for asking too much.

Clamping has one gotcha worth knowing, because it is silent apart from a log
line. A config model with no `thinking:` block defaults to levels
`["low","medium","high"]` - **no `none`** - so asking for `none` clamps *up* to
`low` and you keep paying for thinking:

```
WARN  thinking: budget zero not allowed | model=glm-5.3 original_value=0 clamped_to=0
DEBUG thinking: processed config to apply | model=glm-5.3 mode=none level=low
```

Declare the level explicitly to make `none` mean off:

```yaml
models:
  - name: glm-5.3
    alias: ""
    thinking:
      levels: ["none", "low", "medium", "high"]
```

Measured on this gateway before and after: `reasoning_effort: none` went from
59 reasoning tokens (silently `low`) to 0. With `debug: true`, that
`processed config to apply` line is the reliable way to see the level a request
actually ran with - `reasoning_tokens` in the response is only reported by some
providers.

A minimal client, no SDK required:

```python
def chat(key, model, prompt, effort=None, max_tokens=300):
    body = {"model": model, "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}]}
    if effort:                       # none|minimal|low|medium|high|xhigh|max|auto
        body["reasoning_effort"] = effort
    req = urllib.request.Request(
        "http://localhost:8318/v1/chat/completions", method="POST",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)["choices"][0]["message"]["content"]
```

With the official `openai` SDK, pass it as
`extra_body={"reasoning_effort": "max"}` rather than the typed `reasoning_effort=`
argument - the SDK's type hints only allow OpenAI's own values and will reject
`xhigh`/`max`/`none` before the request is ever sent.

**Provider secrets.** The whole `~/.cli-proxy-api/` state dir - `config.yaml` (with the
hashed management key), the plaintext `.management-key`, and every provider OAuth
token file - is a named volume (survives up/rebuild) **and** is backed up to
`secrets/cliproxy/` by the usual `gcage backup-secrets` / restored by
`post_install.py` on a fresh container, exactly like the other tools (see below).
Run `gcage backup-secrets` after you log providers in so the snapshot isn't stale.

**Logging providers in** (OAuth) is interactive. Start a login from the WebUI, or
inside the container with the binary's flags
(`gcage exec cli-proxy-api -claude-login`, `-codex-login`, `-antigravity-login`, …),
open the printed auth URL in your host browser, and authorize.

The catch: each provider's OAuth **callback port is hardcoded in the binary**
(Claude/Anthropic → `http://localhost:1455/auth/callback`, Codex → `:54545`, etc.)
- there is no config key to change it. So after you authorize, the browser is
redirected to `http://localhost:1455/...`, which won't load (nothing on the host
listens there). That's fine - **copy that redirected URL from the address bar**
(it carries `?code=…&state=…`) and hand it back to the gateway:

```
curl -X POST http://localhost:8318/v0/management/oauth-callback \
  -H "Authorization: Bearer $(./scripts/gcage cliproxy key)" \
  -H 'Content-Type: application/json' \
  -d '{"provider":"anthropic","redirect_url":"http://localhost:1455/auth/callback?code=…&state=…"}'
```

The callback route needs no local listener, so **no callback ports are published**
- everything goes through the gateway port you already have. (If you'd rather a
provider's login complete automatically without the copy-paste, publish its exact
hardcoded callback port in `appPort`, on the same host port, e.g.
`127.0.0.1:1455:1455`.)


## Plugins

CLIProxyAPI v8 loads native c-shared plugins (`.so`). Glasscage installs them
from three places, always SHA-256 verified before the gateway loads them:

- GitHub releases: `gcage cliproxy plugin add <owner/repo> [version]`
  (e.g. `kiro4cpa` → `AkkunYo/kiro4cpa-plugin`, Kiro accounts behind `kiro/...`).
- Tracked vendored plugins: `.devcontainer/cliproxy/plugins/<id>/`.
- Personal, untracked plugins: `.devcontainer/cliproxy/plugins.local/<id>/`
  (gitignored), or extra dirs listed in `CLIPROXY_EXTRA_PLUGINS_DIRS`.

Each plugin dir is `<id>/VERSION`, `<id>/bin/<id>-vX.Y.Z.so` + `.so.sha256`, and
an optional `<id>/factory/` of helper files copied next to the auth files.

```bash
gcage cliproxy plugin list
gcage cliproxy plugin vendor-update [id]   # install from vendored/local dirs
gcage cliproxy plugin enable|disable <id>
gcage cliproxy plugin on|off               # global master switch
```

A plugin that crashes the gateway on start triggers one automatic retry with
plugins disabled ("safe mode"), so the LLM API stays up.
