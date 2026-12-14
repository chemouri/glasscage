# Google Gemini Web vs. AI Studio: Upstream Protocol & Model Downgrade Analysis

## Overview

When developing agent harnesses and integrating reverse-engineered model gateways, ensuring that the model executing upstream matches the requested model is critical. 

This document details findings from a deep packet inspection (DPI) and protocol audit comparing **consumer Gemini Web** (used by gateways such as `Gemini-Web2API`) against **Google AI Studio** (used by `AIStudio2API`). It explains the underlying WebChannel protocol, analyzes Google's entitlement locking mechanisms, and reveals how consumer endpoints can silently downgrade requests to lower-tier models without notifying the client.

---

## 1. Consumer Gemini Web Architecture (`gemini.google.com`)

### 1.1 The Transport Layer: WebChannel Protocol
Consumer Gemini Web does not expose a standard REST API. Instead, it operates over Google's internal **WebChannel** duplex protocol via `https://geminiweb-pa.clients6.google.com/v1/processSession`:

1. **Authentication**:
   - Web session cookies (`SID`, `HSID`, `SSID`, `APISID`, `SAPISID`, `__Secure-1PSID`, `__Secure-3PSID`).
   - Dynamic `Authorization` header containing an hourly `SAPISIDHASH`:
     $$\text{SAPISIDHASH } = \text{timestamp} + \text{"\_"} + \text{SHA1}(\text{timestamp} + \text{" "} + \text{SAPISID} + \text{" https://gemini.google.com"})$$
   - Multi-account routing via `X-Goog-AuthUser: <index>` (`0` for primary, `1` for secondary).
2. **Session Handshake**:
   - `POST /v1/processSession?VER=8&RID=<id>&CVER=22&$httpHeaders=...` with `count=0`.
   - The server establishes the session, returning a session token (`SID`) and `X-HTTP-Session-Id` (`gsessionid`).
3. **Turn Generation**:
   - An uplink HTTP/2 `POST` with `count=2` sends:
     - `req0___data__`: Configuration array.
     - `req1___data__`: User prompt array.
4. **Downlink Long-Polling**:
   - A concurrent HTTP/2 `GET` with `RID=rpc&TYPE=xmlhttp` streams back gzipped UTF-16 length-prefixed chunks containing generation deltas, code execution blocks, citations, and model metadata.

### 1.2 The 99-Slot JSPB Generation Array
Google structures generation parameters in an internal 99-slot array (`buildGeneratePayload`):

| Slot | Parameter | Description |
| :---: | :--- | :--- |
| **`Slot 0`** | `InputContext` | Input context block and language parameters |
| **`Slot 59`** | `RequestID` | UUID tracking the turn |
| **`Slot 68`** | `ActiveFlag` | Set to `1` for active interactive turns |
| **`Slot 79`** | **`ModelMode`** | **Internal model selector integer** (e.g. `1` = Hydrogen, `3` = Neon, `8` = Carbon) |
| **`Slot 80`** | **`ThinkingLevel`** | **Reasoning intensity** (`0` = Low, `1` = Medium, `2` = High) |
| **`Slot 96`** | **`ModelSwitched`** | Toggled to `1` when switching models in a conversation |

---

## 2. Upstream Entitlement Locking & The Silent Downgrade

### 2.1 Account Model Catalogs & Entitlement Discovery
When an account connects, the Google backend returns an entitlement policy catalog. For standard Google One AI Premium (Pro) subscriptions, Google returns:

```json
{
  "tier": "pro",
  "entries": [
    {"position": "chat/8", "id": "gemini-4-carbon"},
    {"position": "chat/1", "id": "gemini-4-hydrogen"},
    {"position": "chat/3", "id": "gemini-4-neon"},
    {"position": "chat/6", "id": "gemini-auto"},
    {"position": "tool/2", "id": "gemini-canvas"},
    {"position": "tool/1", "id": "gemini-deep-research"}
  ],
  "locked": [
    "gemini-4-carbon"
  ]
}
```

Notice the critical distinction:
- **`gemini-4-carbon` is present in the UI catalog**, but Google tags it with `upgrade: true`, placing it in the **`locked`** list.
- Google treats Carbon as an upsell item on consumer web accounts unless specifically provisioned with higher-tier access.

### 2.2 The Silent Fallback Behavior
When an agent or client requests `gemini-4-carbon`:
1. The gateway sets `Slot 79: 8` (`ModelMode = 8`) and sends it over WebChannel.
2. Google's server checks the session's entitlement tier.
3. Because Carbon is locked for that account, **Google does NOT reject the request with an HTTP 403 or error code**.
4. Instead, Google **silently falls back to its default baseline engine**: **`3.5 Flash-Lite`**.

### 2.3 The Gateway Validation Vulnerability
Reverse-engineered gateway implementations often attempt to protect against model downgrades via a guard check (e.g. `modelGuard`):

```go
// Vulnerable implementation pattern
func (m Model) ServedBy(metadata EventMetadataData) bool {
    if m.Variant == "" {
        return metadata.ModelHash == m.Hash
    }
    return metadata.ModelName == m.DisplayName
}
```

#### Why the Guard Fails:
- Google returns `ModelHash` as the hash of the account's *default* baseline model (e.g., `95a4c0...`).
- Because `metadata.ModelHash == m.Hash` evaluates to `true`, the gateway mistakenly marks the response as valid.
- The gateway completely ignores `metadata.ModelName`, which explicitly reads `"3.5 Flash-Lite"`.
- As a result, the gateway transforms the `3.5 Flash-Lite` output into a simulated OpenAI response stamped with `"model": "gemini-4-carbon"`.

---

## 3. Wire-Level Verification & Decrypted Evidence

By decrypting TLS sessions recorded during a test request using the pre-master secrets keylog (`sslkeylog.log`), the exact wire conversation was captured:

### Client Handshake & Uplink Request (HTTP/2 Stream 5)
```http
POST /v1/processSession?VER=8&RID=5354&AID=0&zx=... HTTP/2
Host: geminiweb-pa.clients6.google.com
Authorization: SAPISIDHASH 1795135915_...
X-Goog-AuthUser: 0
Content-Type: application/x-www-form-urlencoded

count=2&ofs=0&req0___data__=[[[..., Slot 79: 8, Slot 80: 1, ...]]]&req1___data__=[null,[..., ["ping"]]]
```

### Google's Raw Decompressed Response (HTTP/2 Stream 3)
```json
[
  [5, [
    [null, [
      "3", null, null, null, null, null,
      [
        [0, ["r_77d0a13c241e3e3c"], null, [
          null, null, null, [
            null, ["c_479807a5ef9c25db", "r_77d0a13c241e3e3c"], null, null,
            [["rc_6b54d12fa618fe25", ["Pong! How can I help you today?"], null, null, null, null, null, null, [1]]],
            null, null, null, null, "en", null, null, null, 1,
            null, null, null, null, null, null,
            "95a4c0abcba24364", null, null, "3.5 Flash-Lite", null
          ]
        ]]
      ]
    ]]
  ]]
]
```

At the tail of Google's candidate metadata block:
- **`Field 39 (ModelHash)`**: `"95a4c0abcba24364"`
- **`Field 42 (ModelName)`**: **`"3.5 Flash-Lite"`**

Google's server explicitly confirmed that `3.5 Flash-Lite` generated the answer.

---

## 4. Architectural Comparison: Consumer Web vs. Developer AI Studio

| Dimension | **Gemini-Web2API** (Consumer Web) | **AIStudio2API** (Developer AI Studio) |
| :--- | :--- | :--- |
| **Upstream Domain** | `gemini.google.com` | `aistudio.google.com` |
| **Backend RPC** | `geminiweb-pa.clients6.google.com` (WebChannel) | `alkalimakersuite-pa.clients6.google.com` (MakerSuite API) |
| **Protocol Type** | State-driven consumer chat sessions | Stateless developer API |
| **Model Entitlements** | Tier-locked; subject to silent fallback | Direct access to all unmasked developer models |
| **Frontier Models** | Carbon often locked on Pro; drops to Flash-Lite | `gemini-2.5-pro`, `gemini-2.0-flash-thinking` run natively |
| **Function Calling** | Prompt-injected simulation (`tool_bridge.go`) | **Native Layer 7 tool call schemas** directly from the model |
| **Reliability for Agents** | Susceptible to silent downgrades & CAPTCHAs | **Deterministic execution & strict schema validation** |

---

## 5. Verification Methodology for Engineers

To independently verify what model engine executes upstream in any environment:

1. **Capture Traffic with Pre-Master Secrets**:
   Ensure your interceptor dumps TLS secrets via `SSLKEYLOGFILE`.
2. **Inspect HTTP/2 Data Streams**:
   Locate the WebChannel connection to `geminiweb-pa.clients6.google.com` (TCP Port 443).
3. **Decompress Response Frames**:
   Google responses are chunked GZIP streams (`content-encoding: gzip`). Reassemble the incoming `DATA` frames for the downlink stream and decompress them using `zlib`.
4. **Locate Candidate Metadata**:
   Search for the candidate response array containing your prompt output. Inspect the string immediately following the model hash:
   - If it contains `["4 Carbon"]`, the Carbon reasoning engine was engaged.
   - If it contains `["3.5 Flash-Lite"]` or `["4 Hydrogen"]`, Google downgraded the execution.

---

## 6. `Gemini-Web2API` Account Session Handling & Avoiding 10-Minute Cookie Expiration

Unlike `AIStudio2API` (which launches an isolated Camoufox browser per login via WebUI LiveView, giving each account its own independent Google `SID`, `accounts.google.com` cookies, and fingerprint), `Gemini-Web2API` on Linux/Docker relies on imported cookies and runs a background `CookieRotator` (`accounts.google.com/RotateCookies`) every 10 minutes per account to rotate `__Secure-1PSIDTS`.

If multiple accounts are imported from the same multi-login Chrome session (`authUser=1/2/3` sharing one `SID`) or remain open in a host browser, their 10-minute `RotateCookies` calls collide and invalidate each other with `HTTP 401` (`刷新登录 Cookie时官网返回 HTTP 401`). To give each account an isolated, long-lived session without Camoufox login:

### Steps (repeat once per account)

1. **Remove the 3 existing accounts** in the `Gemini-Web2API` WebUI first so none of the shared `authUser=1/2/3` sessions stay active.
2. **Make sure zero Incognito windows are currently open** (Chrome shares one session across all simultaneously open Incognito windows).
3. Open **one** fresh Chrome Incognito window and sign in at `https://gemini.google.com/app` with **only one Google account**.
4. Grab the cookies from that Incognito session:
   - **Option A (DevTools):** Open DevTools → **Network** → click a request to `gemini.google.com` → copy the full `Cookie:` request header value.
   - **Option B (Extension / JSON):** Export cookies as JSON (note `Gemini-Web2API` accepts both a raw `Cookie:` header and JSON cookie exports in the Cookie box).
5. Paste into **Import → Cookie** in the `Gemini-Web2API` WebUI, confirm **only that 1 email** is listed, and click **Import Selected**.
6. Wait for the account to show **Ready**, then **close the Incognito window without clicking "Sign out"**.
   - Closing Incognito drops Chrome's copy locally without revoking the session on Google's side, leaving `Gemini-Web2API` as the sole holder of that `SID` and `__Secure-1PSIDTS`.
7. Repeat steps **2–6** for the second and third accounts.

### Rules to Keep Sessions Alive

- **Never share a session with `AIStudio2API` or your main Chrome profile:** Do not import from a regular daily-use Chrome profile and do not copy `~/.aistudio2api/auth/*/storage-state.json` into `Gemini-Web2API`. Any shared `SID` will collide on the next 10-minute `RotateCookies` tick.
- **Verify after 15 minutes:** Check `/shared/logs/gemini-web2api.log` (or `gcage geminiweb logs`) after at least one 10-minute rotation cycle to confirm all accounts remain `Ready` without `HTTP 401` rotation errors.

---

## Conclusion

For production coding agents and deterministic benchmark evaluations, **consumer Gemini Web reverse-proxies should not be relied upon for frontier reasoning models like Carbon**. 

**Google AI Studio (`AIStudio2API`)** remains the authoritative, stable, and transparent gateway in this sandbox, as it directly addresses Google's developer infrastructure without deceptive entitlement downgrades.
