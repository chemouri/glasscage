# Glasstap Web UI (`sentinel-ui` compatibility seam)

Glasstap (`v0.6.1` vendored) provides the L7 inspection and policy engine
behind Glasscage's `sentinel` compatibility seam. Existing `gcage sentinel ...`,
`INSTALL_SENTINEL`, `/var/lib/sentinel`, named volumes, and
`/shared/{egress,rewrites}.yaml` remain unchanged. The underlying binary
commands are `glasstap` / `gtap` (with `glassgate` / `ggate` symlinks). Rebuild an older container to install the
bundled maintainer-pinned Glasstap binary.

Refresh release assets with `scripts/update-glasstap-bin.sh --from-release
v0.6.1`. Both architecture archives require release SHA256 checksums. Only the
public host CA certificate is bundled; private keys and UI tokens must never
be vendored.

A self-contained, local SecOps web interface for monitoring AI coding agents inside the sandbox, inspecting decrypted L7 HTTP/HTTPS/WebSocket traffic, dissecting packet captures via Wireshark `sharkd`, and managing `/shared/egress.yaml` egress policies.

---

## 1. Architecture

Glasstap runs as the pure-Rust single binary **`glasstap`** (`/usr/local/bin/glasstap`, vendored at `.devcontainer/sentinel/bin/glasstap-linux-amd64`) launched as `root` with an embedded offline Web UI on the container bridge interface (`:8090`, ingress-guarded and published host-loopback-only at `127.0.0.1:8090:8090`), root-only credentials in `/var/lib/sentinel/creds/` (`0700`/`0600`), and live shared configs/captures/logs under `/shared/` (`egress.yaml`, `rewrites.yaml`, `captures/`, `logs/`).

Core capabilities built into the single binary:

- **Multi-Protocol L7 MITM Proxy**: Explicit HTTP/HTTPS (`:8080`), SOCKS5 (`:1080`), and Transparent (`:8443`) proxy supporting HTTP/1.1, native **HTTP/2 & gRPC** (ALPN `h2` + `h2c` with preserved trailers), **WebSocket (`101 Switching Protocols` WS/WSS)**, zero-lag SSE/gRPC streaming, custom target intercept ports, and Burp-style catch-all transparent protocol sniffing (automatically passing through SSH, databases, cert-pinned TLS, and non-HTTP TCP).
- **Panic-Isolated & Fail-Open Safety**: Every proxy task runs under `catch_unwind` isolation; process exit/signals tear down firewall rules automatically, and `sentinel rollback` clears active `iptables`/`nftables` rules even after a crash or corrupted config.
- **L7 Egress Guard & Match-Replace Engine**: Enforces `/shared/egress.yaml` per-process domain allowlists/blocklists and URI path regex/glob rules, and applies live in-flight Match & Replace rules (`/shared/rewrites.yaml`) across `plain`, `regex`, `hex`, and `base64` patterns (with gzip/brotli/zstd & Connect-RPC re-framing).
- **Embedded Dissectors & Wireshark `sharkd` Bridge**: Built-in `clearcut`, `connect_rpc`, `llm_api`, `google_rpc`, `oauth_jwt`, and `generic` L7 dissectors plus PCAP Session Recording and interactive `sharkd` frame inspection.
- **Control Center Web UI**: Offline `rust-embed` SPA with live flow search/dissection, Policy Workbench, Match & Replace Studio, and Proxy Ports & Transparent Intercept configuration.

---

## 2. Security & Containment Model

Untrusted or prompt-injected AI agents run inside the container as the `vscode` user. To prevent agents from tampering with egress policies or reading admin endpoints:

1. **Persistent root-only bearer token (`/var/lib/sentinel/creds/ui.token`)**:
   - Generated randomly on first run and persisted in `/var/lib/sentinel/creds/ui.token` (parent dir `0700`, file `0600`, `root:root`) so browser sessions (`localStorage`) survive restarts.
   - Rotate manually anytime via `./scripts/gcage sentinel token rotate` (or `sentinel ui token rotate`).
   - Never exported into `vscode` shell environment variables, `/shared/`, `/scratchpad/`, or agent skills (`skills/`).
   - Every `/api/*` and `/api/ws/*` route rejects unauthenticated or invalid requests with `401` / `403`.
   - Host CLI `./scripts/gcage sentinel url` / `token` fetches it via `docker exec -u 0` and prints `http://127.0.0.1:8090/?token=<TOKEN>`.
2. **Offline zero-CDN assets & XSS protection**:
   - All JS/CSS/SVG assets are embedded offline directly inside the `glasstap` binary (`rust-embed`).
   - Strict `Content-Security-Policy` headers (`default-src 'self'`, `script-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`) and safe DOM rendering (`textContent`, never raw `innerHTML` for captured payloads).
3. **`sharkd` & filesystem isolation**:
   - Requests outside `/shared/captures/` (including `..` path traversal) are rejected with `403`.
4. **Secret backup & restore boundary (`/var/lib/sentinel/`)**:
   - `gcage backup-secrets` and `gcage restore-secrets` snapshot and restore `/var/lib/sentinel/` runtime & AI settings (`config.yaml`, `sentinel.env`, custom rules/dissectors/protos/templates, and custom `creds/*.json`) while strictly excluding root-only `creds/ui.token` and `creds/ca/` (`ca.key`) so they never enter host `secrets/`.

---

## 3. CLI Usage (Host)

```bash
./scripts/gcage sentinel url          # Print authenticated host URL (http://127.0.0.1:8090/?token=...)
./scripts/gcage inspect --web         # Alias for `gcage sentinel url`
./scripts/gcage sentinel token        # Print raw persistent bearer token
./scripts/gcage sentinel token rotate # Rotate persistent UI token and restart Glasstap
./scripts/gcage sentinel status       # Show capture daemon + Web UI status
./scripts/gcage sentinel ui restart   # Restart the combined proxy + Web UI daemon
./scripts/gcage sentinel logs         # Tail /shared/logs/daemon.log
```

---

## 4. UI Workflows

1. **Tab 1 — Live Traffic & L7 Inspector**: Real-time WebSocket flow table with **sortable columns** (`Time`, `Process`, `Proto`, `Type`, `Method`, `Host / SNI`, `Status`, `Verdict`, `Up`, `Down` with `▲`/`▼` indicators), **full pre- and post-dissection canary/keyword search** (`All: Meta+Raw+Dissected`, `Metadata Only`, `Raw Payload`, `Dissected Output`) showing `RAW`/`DISSECTED` match location pills and XSS-safe DOM `<mark>` keyword highlighting inside the drawer with a `Jump to Match` banner, `Type` dissector badge column (`Clearcut Protobuf`, `Connect-RPC`, `LLM API`, `Google RPC`, `OAuth2 / JWT`), quick-filter chips (`Blocked`, `Rewritten`, `Telemetry`, `LLM APIs`, `Reset`), `Refresh` + `Clear` controls, and pre-drop request payload capture for BLOCKED flows. Opening any flow lands on the dedicated **Dissector** subtab with auto-dissection, on-demand plugin override selector + `Dissect Now`, structured highlights bar, truncation banner (`Load Full` / `Download Plain Text`), authenticated Blob downloads (`Download Req`, `Download Resp`, `Raw .bin`), configurable secret masking (`MASK: OFF` by default via `/api/settings`), one-click `Allow Host`, `Block Host`, `Block Path`, `Copy cURL`, `Rules`, and `PCAP`.
2. **Tab 2 — Packet Explorer (`sharkd`)**: Load/snapshot any capture in `/shared/captures/`, validate Wireshark display filters live, sort packet rows by frame/time/protocol/length, inspect 3-pane packet list + protocol dissection tree + Hex/ASCII bytes (with `Copy Tree` / `Copy Hex`), and `Follow Stream` (`TCP`/`HTTP`/`TLS`).
3. **Tab 3 — Endpoints, DNS & Exfiltration Monitor**: Autocomplete search (`<datalist>` across domains, processes, services, IPs), process & policy-status filters, explicit `WHITELISTED` / `BLOCKED` / `UNLISTED` / `AUDIT` policy badges, sortable columns (Endpoints & DNS tables), inline `Allow`/`Block`/`Copy` actions, and live DNS queries + `SENTINEL_DNS` drop counters.
4. **Tab 4 — Policy & Firewall Workbench**: Domain + URI path rule tester (exact regex/glob parity with the live proxy engine), mitigation status (`block_dns_tunneling`, `block_direct_ip`, `enforce_sni_host_match`), per-service rule cards with allowed/blocked domains and URI/path-level blocking rules (`blocked_paths`), **live YAML syntax-highlighted `/shared/egress.yaml` editor** with schema validation + diff confirmation, and live tail of `/shared/logs/egress-violations.log`.
5. **Tab 5 — Dissector Plugins & Rules Registry**: Displays all registered L7 dissector plugins, their target host/path/content-type matchers, and live `schemas/custom_rules.json` routing rules with one-click `Reload Custom Rules`.
6. **Tab 6 — Match & Replace Studio**: Live proxy match-and-replace rule workbench backed by `/shared/rewrites.yaml` and hot-reloaded in the proxy engine. Ships with 6 disabled placeholder templates covering all scopes (`Request Body`, `Response Body`, `URL / Path`, `Header`, `Any Scope`, and `Binary / Hex Patch`). Supports toggling, creating, editing, deleting, and **Copy & Edit** cloning with a built-in **Live Dry-Run Tester** (`POST /api/rewrites/test`). The right-hand **Matched & Replaced Traffic** table logs live swaps (`/shared/logs/rewrite-hits.jsonl`) and **deep-links directly into Tab 1's Flow Inspector & Dissector** with an emerald `MATCH & REPLACE` banner and highlighted replaced tokens across both dissected and raw payload views. Rewritten flows remain inspectable even after scrolling past the 500-row live window, eviction from the 2,000-flow in-memory ring buffer, or `glasstap` restarts: full flow snapshots & raw bytes are archived to `/shared/logs/rewrite-flows/` (`ARCHIVED SNAPSHOT`), older log-only hits synthesize a `LOG SUMMARY` view, and deep-linked flows are automatically pinned into Tab 1.

---

## 5. Troubleshooting

- **Port `8090` unreachable on an older container created before `appPort` was updated**: Run `./scripts/gcage sentinel url` (it automatically creates a host loopback relay via `scripts/forward-port.sh add 8090`) or rebuild the container.
- **WebSocket stays `DISCONNECTED` or prompts for token**: Re-open using `./scripts/gcage sentinel url` (or paste the token from `./scripts/gcage sentinel token`). The bearer token persists across UI and container restarts in `/var/lib/sentinel/creds/ui.token` unless manually rotated via `./scripts/gcage sentinel token rotate`.
- **Logs**: Check `/shared/logs/daemon.log` (or `./scripts/gcage sentinel logs`).
