# Egress Whitelisting Architecture & Exfiltration Mitigation

## 1. Executive Summary

This document specifies the architecture, threat model, audited hostname requirements, and implementation plan for per-application egress whitelisting within the sandbox devcontainer.

The goal is to ensure that sensitive AI gateways and tools (specifically `AIStudio2API` and its embedded `camoufox` browser) can only communicate with authorized upstream endpoints (such as Google AI Studio and authentication servers) while preventing:
- Credential exfiltration (API keys, session cookies, OAuth tokens).
- Proxy escape attacks (domain fronting, DNS tunneling, direct-IP bypass).
- Living-off-the-land exfiltration (e.g., uploading stolen credentials to attacker-controlled Google Drive or Cloud Storage buckets).

All policies are declarative, stored in an auditable location (`/shared/egress.yaml`), and enforced natively without requiring external hardware firewalls.

---

## 2. Process Identification in Linux (PID vs. UID vs. cgroups)

A common intuition is to filter egress traffic "by PID". In modern Linux systems, this has significant flaws:

1. **Why PID-based iptables filtering is obsolete**:
   The `--pid-owner` match was removed from the Linux kernel in version 2.6.14. PIDs are short-lived, reuse happens rapidly (PID recycling attacks), and socket lifecycles are decoupled from process lifecycles (sockets survive parent exit or can be passed across UNIX sockets via `SCM_RIGHTS`).
2. **Process Identification Mechanisms**:
   - **Dedicated Service UID/GID**: Running the service under a dedicated Linux user (e.g. `aistudio`) enables kernel-enforced isolation via `iptables -m owner --uid-owner <id>`.
   - **cgroup v2 Network Slices**: Encapsulating the process tree into a dedicated slice (e.g. `/sys/fs/cgroup/aistudio.slice`) enables filtering via `nftables socket cgroupv2` or eBPF `sock_addr`.
   - **Ephemeral Socket Mapping**: Mapping incoming client ports from intercepted TCP flows back to their owning `/proc/<pid>/` socket inodes and process command lines.

---

## 3. Audited Hostname Allowlist for `AIStudio2API`

Based on source code analysis of [Mag1cFall/AIStudio2API](https://github.com/Mag1cFall/AIStudio2API) and its compiled binary, the minimal set of required external domains is:

### A. Google Account Authentication (Camoufox Sign-in & Token Refresh)
- `accounts.google.com` — Google login, authentication, and cookie management.
- `accounts.youtube.com` — Google single sign-on synchronization.
- `myaccount.google.com` — Account verification and security prompt handling.
- `apis.google.com` — OAuth credential flow & authorization endpoints.
- `play.google.com` — Session validity checks.

### B. Google AI Studio & MakerSuite Backend RPCs
- `aistudio.google.com` — AI Studio Web application interface.
- `alkalimakersuite-pa.clients6.google.com` — MakerSuite primary API (`MakerSuiteService`).
- `alkalimakersuiteapplets.pa.clients6.google.com` — Build applets & artifact service (`AppletAuthService`).
- `webchannel-alkalimakersuite-pa.clients6.google.com` — Streaming bidirectional WebChannel transport.
- `waa-pa.clients6.google.com` — Google Web Account Authentication challenge endpoints.
- `generativelanguage.googleapis.com` — Gemini API gateway.
- `clients6.google.com` — Google Cloud PA client transport.
- `content.googleapis.com` — Content delivery.
- `people-pa.clients6.google.com` — Profile & account metadata display.
- `feedback-pa.clients6.google.com` — In-app reporting.

### C. Static Assets & Fonts (Required to Render Google Login & Studio)
- `*.gstatic.com` (`www.gstatic.com`, `fonts.gstatic.com`, `ssl.gstatic.com`)
- `fonts.googleapis.com`
- `www.google.com`

### D. Egress Location Check (Optional)
- `ifconfig.co`, `ipecho.net`, `ipinfo.io`, `api.ipify.org` (used solely to match timezone/locale to exit IP). Can be blocked if timezone/locale are pinned explicitly in `.env`.

---

## 4. Threat Model: Proxy Escapes, Obfuscation & Mitigations

| Threat / Attack Vector | Attack Mechanism | Mitigation in Glassgate |
| :--- | :--- | :--- |
| **1. Domain Fronting / Host Mismatch (Squid escape)** | Attacker sends allowed SNI (`aistudio.google.com`) in TLS ClientHello, but puts `Host: evil.com` inside the encrypted HTTP payload. | **Double-Check Enforcement**: Glassgate terminates TLS. The engine verifies that `SNI == Host Header == Whitelist Pattern`. If there is any discrepancy, the connection is immediately terminated. |
| **2. DNS Tunneling Exfiltration** | Attacker encodes stolen credentials in DNS queries (`<token>.attacker.com`) over UDP:53, bypassing HTTP proxies. | **Kernel-Level DNS Lockdown**: Block outbound UDP:53 to non-whitelisted resolvers. Force all DNS through local container resolvers. |
| **3. Direct IP Access (No SNI)** | Attacker opens raw TCP socket directly to `198.51.100.1:443` without sending an SNI. | **Enforce SNI Requirement**: The proxy drops any connection lacking a valid whitelisted SNI. |
| **4. Living-off-the-Land (Cloud Storage Exfiltration)** | Attacker uploads tokens to their own Google Drive or GCS bucket (`POST https://www.googleapis.com/upload/drive/v3/files`), exploiting broad `*.google.com` rules. | **Strict Subdomain Scoping**: Explicitly deny `drive.google.com`, `storage.googleapis.com`, and `docs.google.com` in the policy. |
| **5. Secret Token Exfiltration (DLP Guard)** | Stolen tokens are disguised in payload bodies. | **Outbound DLP Pattern Guard**: Scan request headers/bodies for known sensitive keys (`PROXY_API_KEY`, `.management-key`). |

---

## 5. Declarative Policy Specification (`/shared/egress.yaml`)

The policy is declarative, stored at `/shared/egress.yaml` (bind-mounted to the host repository's `shared/` directory), and reloaded live without restarting the container:

```yaml
version: "1.0"
enabled: true
mode: "enforce"   # "enforce" (block violations) or "audit" (log only)
default_action: "allow" # default for unlisted processes

log_file: "/shared/logs/egress-violations.log"

mitigations:
  block_dns_tunneling: true    # Restrict outbound UDP:53
  block_direct_ip: true        # Block connections without SNI
  enforce_sni_host_match: true # Prevent domain fronting

services:
  - name: "aistudio2api"
    enabled: true
    match:
      processes: ["aistudio2api", "camoufox", "camoufox-bin"]
      source_ports: [2048, 2050]
    allowed_domains:
      # Google Auth & Console
      - "accounts.google.com"
      - "accounts.youtube.com"
      - "myaccount.google.com"
      - "apis.google.com"
      - "play.google.com"
      # AI Studio / MakerSuite RPCs
      - "aistudio.google.com"
      - "alkalimakersuite-pa.clients6.google.com"
      - "alkalimakersuiteapplets.pa.clients6.google.com"
      - "webchannel-alkalimakersuite-pa.clients6.google.com"
      - "clients6.google.com"
      - "waa-pa.clients6.google.com"
      - "generativelanguage.googleapis.com"
      - "content.googleapis.com"
      - "people-pa.clients6.google.com"
      - "feedback-pa.clients6.google.com"
      # Static Assets
      - "*.gstatic.com"
      - "fonts.googleapis.com"
      - "www.google.com"
      # IP / Locale Lookups
      - "ifconfig.co"
      - "ipecho.net"
      - "ipinfo.io"
      - "api.ipify.org"
    blocked_domains:
      - "drive.google.com"
      - "storage.googleapis.com"
      - "docs.google.com"
      - "sheets.google.com"
```

---

## 6. Implementation Architecture

1. **Policy File (`/shared/egress.yaml`)**:
   Editable from host or container; changes reload dynamically.
2. **Native Policy Engine (`glassgate`)**:
   Built directly into the pure-Rust `glassgate` daemon (`INSTALL_SENTINEL=1` by default). Evaluates every connection against active policies, logs violations to `/shared/logs/egress-violations.log`, and enforces fail-closed blocking on violations.
3. **CLI Commands (`gcage egress`)**:
   - `gcage egress status`: Shows current policy mode, active rules, and violation counts.
   - `gcage egress log`: Follows or dumps the violation log.
   - `gcage egress audit`: Toggles policy into audit-only mode.
   - `gcage egress enforce`: Toggles policy into blocking mode.
