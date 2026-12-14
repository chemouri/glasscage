# fix(resilience): the 30s direct response-start bound silently undercuts FETCH_HEADERS_TIMEOUT_MS, producing self-inflicted 504s on slow-to-start upstreams

> **Status:** drafted 2026-09-02, not yet filed — the GitHub token in this sandbox
> has read-only access to `diegosouzapw/OmniRoute`. File it with:
>
> ```
> gh issue create --repo diegosouzapw/OmniRoute \
>   --title "$(head -1 docs/omniroute-direct-headers-timeout.md | sed 's/^# //')" \
>   --body-file <(sed -n '/^### OmniRoute Version/,$p' docs/omniroute-direct-headers-timeout.md)
> ```
>
> The settings this argues for are already applied here — see the default `.env`
> block in `scripts/omniroute-ctl.sh`.

### OmniRoute Version

3.8.50

### Installation Method

npm (global)

### Operating System

Linux (devcontainer, IPv4-only bridge network)

### Node.js Version

bundled

### Provider(s) Involved

`claude` (Anthropic OAuth), also observed against `api.apikey.fun` and `api.kimi.com`

### Model(s) Involved

`claude-sonnet-4-6` via the `cc/` route

### Client Tool

OpenAI-format client posting to `/v1/chat/completions`

### Description

`OMNIROUTE_DIRECT_HEADERS_TIMEOUT_MS` (default 30000, `open-sse/utils/directResponseStartTimeout.ts`)
bounds time-to-response-headers on the direct egress path. `.env.example` documents it as a guard
for #10214 — a silently-dropped pooled keep-alive socket that surfaces no transport error.

That failure mode fails on attempt 0 and **succeeds on the fresh no-keep-alive socket**. But when the
upstream is merely slow to start, both attempts fail, and three things go wrong:

**1. The retry reuses the same budget.** `proxyFetch.ts` retries once with
`directFetchWithBoundedResponseStart(..., directHeadersTimeoutMs)` — the *same* 30s, not an escalated
one. An upstream that needs 45s to first byte cannot succeed on either attempt. The bound is
effectively "give up at 30s, twice" rather than "detect a dead socket, then wait properly".

**2. It silently overrides the documented policy knob.** `FETCH_HEADERS_TIMEOUT_MS` defaults to 600000
and is presented in `.env.example` as *the* time-to-headers setting. On the direct path it is
unreachable: the 30s AbortController fires first, always. An operator who raises
`FETCH_HEADERS_TIMEOUT_MS` (or `REQUEST_TIMEOUT_MS`, as advised in #6354) sees no change, because the
transport bound is 20× tighter and undocumented outside one `.env.example` comment.

**3. The log reports the wrong number.** The resulting line is:

```
TIMEOUT  Fetch timeout after 600000ms on https://api.anthropic.com/v1/messages?beta=true
```

for a bound that fired at 30000ms. This is what makes the failure so hard to attribute — the operator
searches for a 600s timeout that never happened.

The error reaching the client is a 504 that OmniRoute mints itself, and its own
`chatCore/cooldownClassification.ts` classifies it as self-inflicted ("the connection is healthy, we
just gave up waiting") — correctly skipping the connection cooldown, but the client still gets a 504.

### Measured impact

One instance, ~3 day window, all against `api.anthropic.com`:

| metric | value |
| --- | --- |
| `ProxyEgress claude` outcomes | 2052 success / **229 timeout** / 16 error (**10.0%**) |
| response-start timeouts logged | 304 (299 anthropic, 32 apikey.fun, 3 kimi) |
| dispatch→result latency, successful calls | p50 4.7s · p90 15.7s · p95 20.0s · **p99 29.2s** |

The ceiling sits on the p99 of the healthy distribution. Environment causes were ruled out: no VPN or
TLS-intercepting proxy active in the window, IPv4-only bridge (so not the IPv6/PMTU class from #6354),
and 12 host probes to `api.anthropic.com` returned TTFB 0.29–0.39s.

Setting `OMNIROUTE_DIRECT_HEADERS_TIMEOUT_MS=180000` resolves it.

### Suggested directions

1. **Escalate on retry** — attempt 1 gets a larger budget (or falls through to
   `FETCH_HEADERS_TIMEOUT_MS`). A dead pooled socket is detected by the *fresh socket succeeding*, not
   by a second identical timeout, so this costs the guard nothing.
2. **Derive the default from the policy knob** rather than hardcoding 30000 — e.g.
   `min(30s, FETCH_HEADERS_TIMEOUT_MS)` only for attempt 0, so raising the documented setting has the
   effect operators expect.
3. **Fix the log line** to report the bound that actually fired, and name
   `OMNIROUTE_DIRECT_HEADERS_TIMEOUT_MS` in the message so it is greppable.

Related: #10214 (why the bound exists), #6354 (per-model header timeout; same symptom, different
layer), #1716 (phase-separated timeouts), #8020 (first-peek read bypassing body/idle timeouts).
