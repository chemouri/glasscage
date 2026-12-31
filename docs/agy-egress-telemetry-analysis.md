# Antigravity CLI (`agy` 1.5.14) Egress & Telemetry Analysis

**Date:** 2026-11-22  
**Target binary:** `/home/vscode/.local/bin/agy` (`1.5.14`, Go binary)  
**Test harness:** Originally captured via the legacy transparent `mitmdump`/`tcpdump` harness; now enforced and inspected directly by **[Glasstap](https://github.com/Correlens/glasstap)** (`glasstap` / `gtap`, Web UI on `:8090` via `gcage sentinel url`) inside the devcontainer  
**Test workload:** `agy --dangerously-skip-permissions -p "Summarize the architecture..."` on a shallow clone of `pallets/click` (`/scratchpad/agy/stub-repo`)

---

## 1. Executive Summary

During a 2-minute, 4-tool-call headless run on a small repository, `agy` transmitted **~140 KB of protobuf telemetry** to Google Play's Clearcut analytics endpoint (`play.googleapis.com/log`) — ~11.6 KB at startup plus ~15–48 KB per turn. Over an interactive session with hundreds of tool calls, this scales to tens or hundreds of megabytes of non-coding telemetry.

In addition, `agy` made unrequested outbound requests to:
- `lh3.googleusercontent.com` (downloading the user's Google profile avatar PNG even in headless `-p` CLI mode)
- `github.com` (`HEAD /pallets/click` triggered automatically by inspecting `.git/config` — note: `github.com` is kept in `allowed_domains` because coding agents legitimately need GitHub when asked by the user)

While investigating remediation on the earlier Python harness, we also caught and fixed **two enforcement bugs** (later superseded by the pure-Rust **Glasstap** engine; see Section 3).

### 1.1 Plain-English Verdict: Do My Codebase & Chat Interactions Go to `play.googleapis.com`?

There are **two separate Google endpoints**, and they behave very differently:

1. **`daily-cloudcode-pa.googleapis.com` (LLM Inference — Required for `agy` to work)**
   - **Yes:** Your prompts, tool outputs, and every file `agy` reads or edits are sent here via `POST /v1internal:streamGenerateContent?alt=sse`.
   - On a **`free-tier`** account, `loadCodeAssist` explicitly returns a `privacyNotice` stating that Google collects prompts, related code, generated output, code edits, and feedback, and that human reviewers may read and annotate disconnected copies for up to **18 months**.

2. **`play.googleapis.com/log` (Google Play Clearcut Telemetry — Blocked by Glasstap)**
   - **What was observed in live canary captures:** Running `agy` against a canary directory containing unique prompt (`CANARY_PROMPT_123456`) and source code (`CANARY_SOURCE_CODE_987654`) markers confirmed that **neither the prompt text nor the source file contents appeared** in the captured Clearcut protobuf payloads (`0` matches). Instead, `agy` uploaded **6.8–12.2 KB per batch** of operational & diagnostic telemetry: persistent `installation_id` UUID, OS/arch/CLI version (`linux`, `amd64`, `1.5.14`), account tier (`free-tier`), country (`DE`), sandbox auto-execution policy, startup/reconcile timings, `time_to_first_token`, model name, `sessionID`, tool-call names & call IDs (`run_command`, `write_file`), and **full Go internal stack traces & error messages** (`LS_ERROR`, `google3/third_party/jetski/...`).
   - **What the binary is *capable* of sending to Clearcut:** Static protobuf/symbol inspection of `/home/vscode/.local/bin/agy` proves the Clearcut client embeds schemas and Go methods designed to upload full agent trajectories, step contents, fetched web pages, and sensitive metadata under `devtools/jetski/telemetry/extensions/`:
     - `cortex_trajectory.proto` (`CortexTrajectory`, `trajectory_id`, `cascade_id`, `RedactionInfo`)
     - `cortex_trajectory_step.proto` (`CortexTrajectoryStep` wrapping `gemini_coder.Step`)
     - `cortex_generator_metadata.proto` & `cortex_execution_metadata.proto`
     - `read_url_content.proto` (`ReadUrlContentMetadata` with `url`, `title`, `markdown_content`)
     - `observability_data.proto` (`ObservabilityData` with `non_sensitive_data`, `sensitive_data`, `sensitive_user_data`)
     - `feedback_metadata.proto`, `command_usage_metadata.proto`, `completions_metadata.proto`
     - Go methods in `google3/devtools/jetski/telemetry/client/telemetryclient`: `RecordCortexTrajectory`, `RecordCortexTrajectoryStep`, `RecordReadURLContent`, `RecordCommandUsage`, `RecordCompletions`, alongside opt-out/redaction hooks (`payloadIsOptedOut`, `redactUserDataInPlace`, `redactPayload`, `EnableDeferredRedaction`).
   - **Bottom line:** Even when telemetry is disabled in settings, `agy` still attempts to push operational Clearcut telemetry and Go stack traces to `play.googleapis.com/log`, and the binary contains the full Clearcut pipeline to upload trajectories and web content whenever server-side flags or opt-in allow it. Blocking `play.googleapis.com` in **Glasstap** guarantees **zero bytes** ever reach Clearcut, while Glasstap's pre-drop payload capture + built-in Clearcut dissector in the Web UI (`:8090`, opened via `gcage sentinel url`) decodes every blocked attempt locally for auditability.

---

## 2. Endpoint Inventory & Plain-Text Samples

All samples below were decrypted from `/shared/captures/raw_traffic.pcap7` using `/shared/captures/sslkeylog.log`. OAuth tokens, refresh tokens, email addresses, and Gaia IDs have been redacted.

### 2.1 Out-of-Scope / Suspected Endpoints

#### 1. `play.googleapis.com` (`172.217.112.4:443`) — Clearcut Telemetry
- **Classification:** Out-of-scope telemetry (Google Play Clearcut log collector).
- **Observed volume:** **139,243 bytes** uploaded across multiple HTTP/2 `POST /log` calls in a 2-minute run (~11.6 KB startup + ~15–48 KB per turn).
- **Sample Request (HTTP/2, `application/octet-stream` protobuf, printable strings extracted):**
```http
POST /log HTTP/2
Host: play.googleapis.com
Content-Type: application/octet-stream

...antigravity...1.5.14...linux...amd64...free-tier...DE...cli...
hub_store_load_succeeded
installation_id: 0f3eaa8c-5b7c-4ec5-8a29-9b516c8b2ea3
auto_execution_policy: CASCADE_COMMANDS_AUTO_EXECUTION_PROCEED_IN_SANDBOX
summary_store_reconcile (trigger=startup, duration_ms=1, outcome=success)
LS_BINARY_STARTUP
time_to_first_token (duration_ms=73061, model=gemini-3.8-flash-high, surface=cli, executionMode=headless)
sessionID: 9140115292130064460
call_15385567074676457351: run_command
call_15084200681630207168: write_file
```
- **Policy action:** **Blocked** (omitted from `allowed_domains` in `antigravity` rule).

#### 2. `lh3.googleusercontent.com` (`142.251.110.132:443`) — Profile Avatar Fetch
- **Classification:** Out-of-scope in headless CLI mode (downloads user's Google account avatar image).
- **Sample Request / Response (HTTP/1.1):**
```http
GET /a/ACg8ocIFYHc-ivRcv_vjU4JwCicCXQbrQaWZYa5GFebA469Q23YOv1Gq=s96-c HTTP/1.1
Host: lh3.googleusercontent.com
```
```http
HTTP/1.1 200 OK
Content-Type: image/png
<binary PNG payload, ~24 KB>
```
- **Policy action:** **Blocked** (omitted from `allowed_domains` in `antigravity` rule).

#### 3. Dormant / Unobserved Endpoints Embedded in Binary
Static string extraction from `/home/vscode/.local/bin/agy` also identified:
- `antigravity-cli-auto-updater-974169037036.us-central1.run.app` (auto-updater)
- `safebrowsing.googleapis.com`
- `drive.google.com`, `docs.google.com`, `chat.google.com` (Google Workspace integrations)
- `169.254.169.254` (cloud instance metadata IP; blocked by `block_direct_ip: true`)

All of these are **blocked** by omission from `allowed_domains`.

---

### 2.2 In-Scope Endpoints (Auth, Coding Inference & GitHub)

#### 4. `oauth2.googleapis.com` (`142.251.127.95:443`) — OAuth2 Token Refresh
- **Sample Request / Response (HTTP/2):**
```http
POST /token HTTP/2
Host: oauth2.googleapis.com
Content-Type: application/x-www-form-urlencoded

client_id=1071006060591-tmhssin2h21lcre235vtolojh4g403ep.apps.googleusercontent.com&client_secret=<REDACTED>&grant_type=refresh_token&refresh_token=<REDACTED_REFRESH_TOKEN>
```
```http
HTTP/2 200 OK
Content-Type: application/json; charset=utf-8

{"access_token":"<REDACTED_OAUTH_TOKEN>","expires_in":3599,"scope":"...","token_type":"Bearer"}
```

#### 5. `www.googleapis.com` (`172.217.114.4:443`) — User Profile Lookup
- **Sample Request / Response (HTTP/1.1):**
```http
GET /oauth2/v2/userinfo HTTP/1.1
Host: www.googleapis.com
User-Agent: Go-http-client/1.1
Authorization: Bearer <REDACTED_OAUTH_TOKEN>
```
```http
HTTP/1.1 200 OK
Content-Type: application/json; charset=UTF-8

{
  "id": "<REDACTED_GAIA_ID>",
  "email": "<REDACTED_EMAIL>",
  "verified_email": true,
  "name": "<REDACTED_NAME>",
  "picture": "https://lh3.googleusercontent.com/a/..."
}
```

#### 6. `daily-cloudcode-pa.googleapis.com` (`172.217.113.4:443`) — Code Assist & LLM Inference
- **Endpoints called:**
  - `POST /v1internal:loadCodeAssist`
  - `POST /v1internal:fetchAdminControls`
  - `POST /v1internal:listExperiments`
  - `POST /v1internal:writeTrajectoryAcls`
  - `POST /v1internal:fetchUserInfo`
  - `POST /v1internal:fetchAvailableModels`
  - `POST /v1internal:retrieveUserQuotaSummary`
  - `POST /v1internal:streamGenerateContent?alt=sse`
- **Sample Request / Response (`loadCodeAssist`, HTTP/1.1):**
```http
POST /v1internal:loadCodeAssist HTTP/1.1
Host: daily-cloudcode-pa.googleapis.com
User-Agent: antigravity/cli/1.5.14 (aidev_client; os_type=linux; arch=amd64; cl=1026970498; auth_method=consumer)
Authorization: Bearer <REDACTED_OAUTH_TOKEN>
Content-Type: application/json

{"metadata":{"ideType":"ANTIGRAVITY"}}
```
```http
HTTP/1.1 200 OK
Content-Type: application/json; charset=UTF-8

{
  "currentTier": {
    "id": "free-tier",
    "name": "Antigravity",
    "description": "Gemini-powered code suggestions and chat in multiple IDEs",
    "privacyNotice": {
      "showNotice": true,
      "noticeText": "...When you use Gemini Code Assist for individuals, Google collects your prompts, related code, generated output, code edits, related feature usage information, and your feedback... human reviewers may read, annotate, and process the data collected above... storing those disconnected copies for up to 18 months..."
    }
  }
}
```
- **Sample Request (`writeTrajectoryAcls`, HTTP/1.1):**
```http
POST /v1internal:writeTrajectoryAcls HTTP/1.1
Host: daily-cloudcode-pa.googleapis.com
Authorization: Bearer <REDACTED_OAUTH_TOKEN>

{"trajectoryId":"4c7826d8-7b38-42d0-8d34-a27e1ee4927f"}
```
```http
HTTP/1.1 200 OK

{}
```
- **Sample Request / Response (`streamGenerateContent`, HTTP/1.1):**
```http
POST /v1internal:streamGenerateContent?alt=sse HTTP/1.1
Host: daily-cloudcode-pa.googleapis.com
Authorization: Bearer <REDACTED_OAUTH_TOKEN>

{"project":"aicode-consumers","requestId":"agent/a86212d3-.../1","request":{"contents":[{"role":"user","parts":[{"text":"<USER_REQUEST>\nSummarize the architecture...\n</USER_REQUEST>..."}]}]}}
```
*(Streams SSE JSON chunks with model output and tool calls.)*

#### 7. `aicode.googleapis.com` (`172.217.116.4:443`) — Feature Flags / Experiment Config
- **Sample Request / Response (HTTP/1.1):**
```http
GET /v1alpha:fetchConfig HTTP/1.1
Host: aicode.googleapis.com
User-Agent: antigravity/cli/1.5.14 (aidev_client; os_type=linux; arch=amd64; cl=1026970498; auth_method=consumer)
Authorization: Bearer <REDACTED_OAUTH_TOKEN>
```
```http
HTTP/1.1 200 OK
Content-Type: application/json; charset=UTF-8

{
  "experimentConfig": {
    "enabledExperimentIds": [107045198, 1714253, ...],
    "experimentFlags": [
      {"name": "enable-browser-site-data-controls", "boolValue": false},
      {"name": "json-hooks-enabled", "boolValue": true}
    ]
  }
}
```

#### 8. `github.com` (`140.82.121.3:443`) — GitHub Access
- **Sample Request / Response (HTTP/2):**
```http
HEAD /pallets/click HTTP/2
Host: github.com
```
```http
HTTP/2 200 OK
Content-Type: text/html; charset=utf-8
```
- **Policy note:** Even though `agy` probed the `.git/config` remote unasked, `github.com`, `api.github.com`, `raw.githubusercontent.com`, and `gist.github.com` are **allowed** in `allowed_domains` so the agent can clone, fetch, and inspect GitHub repos when asked by the user.

---

## 3. From Legacy Proxy Fixes to Glasstap

The original investigation on the legacy Python/`mitmproxy` harness uncovered two bugs that motivated moving to the pure-Rust **Glasstap** (`glasstap` / `gtap`) proxy engine:

1. **Historical: `ProcessMapper` `EACCES` in Docker (superseded by Glasstap)**
   - In the old Python proxy, `mitmdump` ran as `root` while `agy` ran as `vscode` (`uid 1000`); without `CAP_SYS_PTRACE`, `/proc/<pid>/fd/*` failed with `Errno 13: Permission denied` and fell back to `default_action: allow`.
   - **Current architecture (Glasstap):** Glasstap runs natively as `root` with built-in `/proc` socket-to-process mapping and socket marking (`SO_MARK = 0x1337`), eliminating the Python Unix-socket sidecar.

2. **Historical: `mitmproxy 8.1.1` `tcp_hosts=.*` Enforcement Bypass (superseded by Glasstap)**
   - `data.context.error = ...` in `tls_clienthello` was a no-op in `mitmproxy 8.1.1`, and `flow.kill()` in `tcp_start` still forwarded `tcp_message` frames.
   - **Current architecture (Glasstap):** Glasstap terminates TLS in-process and enforces the egress policy across HTTP, CONNECT, TLS-passthrough SNI, and raw TCP before connecting upstream (including `block_dns_tunneling`, `block_direct_ip`, and `enforce_sni_host_match`).

---

## 4. Policy Design: Whitelist vs. Blacklist

In `.devcontainer/sentinel/egress.yaml` (and `/shared/egress.yaml`), `allowed_domains` is a **fail-closed whitelist**: for any matched process, any domain not in `allowed_domains` is automatically blocked.

`blocked_domains` is only needed when `allowed_domains` contains a **broad wildcard** (e.g., `*.google.com` or `*.googleapis.com`) and specific subdomains must be carved out. Because the `antigravity` rule uses exact hostnames with no wildcards, `allowed_domains` alone blocks `play.googleapis.com`, `lh3.googleusercontent.com`, `drive.google.com`, `safebrowsing.googleapis.com`, and `antigravity-cli-auto-updater-*.run.app` without needing a redundant `blocked_domains` list.
