---
name: sentinel-network-monitor
description: Use the Glassgate network-monitoring tool (`sentinel` wrapper) in this devcontainer to inspect, capture, or debug outbound HTTP/HTTPS traffic (e.g. to see what an AI CLI tool actually calls over the network). Trigger when asked to check network calls, debug connectivity, inspect API traffic, or find what host/URL a tool is talking to.
---

This devcontainer runs **Glassgate** (`sentinel` wrapper -> `/usr/local/bin/glassgate`),
a pure-Rust single-binary L7 egress inspector, global & per-process policy guard,
Match & Replace + Find & Block proxy, and offline Web UI (`:8090`, embedded
`rust-embed` + Wireshark `sharkd`). It transparently redirects outbound TCP `80`/`443`
traffic via an isolated `iptables` chain (`EGRESS_SENTINEL`) with QUIC/HTTP3 (`UDP:443`)
and IPv6 bypass prevention, decrypts TLS using a container-trusted Root CA
(`/usr/local/share/ca-certificates/glassgate-ca.crt`), and stores editable
policies, captures, and logs under `/shared/`.

> For the full upstream Glassgate CLI, Find & Block (`sentinel rewrites`), and
> REST API runbook, see the synced upstream skill at `skills/glassgate/SKILL.md`
> (kept fresh via `./scripts/update-glassgate-bin.sh --sync-skill`).

## Commands

- `sentinel status` — show whether Glassgate is running, active ports, and transparent firewall status.
- `sentinel doctor` (or `sentinel doctor --json`) — run diagnostics on runtime mode, capabilities, CA trust, YAML rules, and ports.
- `sentinel version` — print the installed Glassgate version and target metadata.
- `sentinel start` / `sentinel stop` / `sentinel restart` / `sentinel rollback` — control the transparent proxy + Web UI daemon (HTTP/1.1, HTTP/2 + gRPC, WebSocket WS/WSS, custom/catch-all transparent intercept ports; `rollback` unconditionally clears firewall rules even after a crash).
- `sentinel reconnect` — bounce long-lived clients (e.g. `multica` daemon) so they re-handshake through the proxy. Existing TLS sessions opened before capture started cannot be decrypted.
- `sentinel logs` (or `sentinel logs -n 80`, `sentinel logs --source violations|rewrites`) — view `/shared/logs/daemon.log`, violation logs, or rewrite hits.
- `sentinel ui status` — check whether the host-facing Web UI (`:8090`) is active.
  - **Security boundary**: The Web UI admin bearer token and Root CA private key live in root-only `/var/lib/sentinel/creds/` (`0700`/`0600`) for host operators (`gcage sentinel url` / `gcage sentinel token`) and are intentionally inaccessible to agent processes.

## Notes

- **Egress Policy (`/shared/egress.yaml`)**: Enforces fail-closed global and per-process domain allowlists (`allowed_domains`), `blocked_domains`, and URI/path regex/glob rules (`blocked_paths`). If an outbound connection fails or returns `403` / reset, inspect `/shared/logs/egress-violations.log` or run `gcage egress status` / `gcage egress test <host> <proc>` on the host.
  - Note: `aistudio2api` and `gemini-web2api` restrict `camoufox` / `camoufox-bin` to Google/AI Studio/Gemini domains, whereas interactive desktop browsing via `$BROWSER` / `xdg-open` (`scripts/desktop-browser.sh`) runs under process name `devc-browser` so OAuth sign-ins (`console.mistral.ai`, `trae.ai`, etc.) are not caught by gateway rules.
- **Enabled by default**: `INSTALL_SENTINEL=1` is enabled in `.devcontainer/tools.env` and the `default`, `security`, and `full` `gcage profile` presets (only `lean` disables it).
- **Live Match & Replace + Find & Block (`/shared/rewrites.yaml`)**: Host operators can configure in-flight rewriting (`action: replace`) and canary blocking (`action: block`, selectable across `uri`, `headers`, `body`, or `any` with `gzip`/`brotli`/`zstd`/Connect-RPC decompression) via `sentinel rewrites` or the Web UI **Match & Replace** tab (hits logged to `/shared/logs/rewrite-hits.jsonl`).
- **PCAP Session Recordings & `sharkd`**: Host operators can record Wireshark-compatible PCAP sessions directly from the Web UI **PCAP** tab into `/shared/captures/recordings/` and dissect them via `/usr/bin/sharkd`.
- **Port 22 (SSH) & Local Loopback**: Deliberately excluded from transparent redirection (`iptables` only intercepts TCP `80`/`443` for non-root UIDs and bypasses RFC1918/loopback).
- **TLS Trust**: If a specific client (e.g. Python virtualenv tools like `colab` CLI, `pip`, or `uv`, or Node.js CLIs) fails TLS verification, ensure it honors `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` (`/etc/ssl/certs/ca-certificates.crt`) or `NODE_EXTRA_CA_CERTS` (`/usr/local/share/ca-certificates/glassgate-ca.crt`), or run `sentinel ca install`, or test a single command via `sentinel run -- <cmd>`.
