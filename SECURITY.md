# Security Policy

## Threat Model & Containment Boundaries

Glasscage is designed to **contain, observe, and audit** AI coding agents running inside a local Docker devcontainer:

### What Glasscage enforces by default
- **Loopback-only service exposure**: All container `appPort` mappings, dynamic `glasscage forward` relays, the local Control Panel (`control-panel/`), and noVNC (`:7900`) bind strictly to `127.0.0.1` — never `0.0.0.0`.
- **Transparent L7 Egress Inspection & Policy Guard**: Outbound TCP traffic from the container is redirected through **Glassgate** (`glassgate`), which enforces declarative per-process domain/URI allowlists and blocklists (`/shared/egress.yaml`), captures pre-drop blocked payloads, and prevents DNS tunneling (`SENTINEL_DNS`).
- **Host firewall isolation**: The container cannot reach host services unless explicitly opened per-port via `glasscage host-port add <port>` (scoped `socat` + `ufw` rule on the Docker bridge).
- **Local Control Panel hardening**: Ephemeral loopback binding, strict `Host` header allowlist (anti-DNS-rebinding), 256-bit capability token -> `HttpOnly; SameSite=Strict` HMAC-SHA3-256 session cookie, per-session 256-bit CSRF + Origin checks, optional Post-Quantum Hybrid TLS 1.3 (`--tls`, `X25519MLKEM768`), 100% offline CSP (`default-src 'none'`), and zero arbitrary shell execution.
- **Secret hygiene**: Credentials live in Docker named volumes and are snapshotted into gitignored `secrets/` (`chmod 600`). `shared/captures/` and `shared/logs/` are gitignored because they contain decrypted TLS traffic and session keys.

### Important non-goals & opt-in risks
- **Container ≠ VM**: Docker shares the host Linux kernel. Do not run untrusted kernel exploits inside a devcontainer; use a VM/microVM if you require kernel-level isolation.
- **`CAP_NET_ADMIN` / `NET_RAW` / `/dev/net/tun`**: Required inside the container for iptables transparent proxying, packet capture, and optional VPN routing. Rootless/non-root agent processes (`vscode`) cannot alter iptables without `sudo`.
- **Opt-in `profile security` (Strix / Decepticon)**: Security-testing agents are **disabled by default** (`INSTALL_STRIX=0`, `INSTALL_DECEPTION=0`). Mounting the host Docker socket (`/var/run/docker.sock`) grants effective host-root privileges — only enable it on disposable machines or dedicated VMs.
- **Decrypted capture files**: `shared/captures/sslkeylog.log`, `.pcap` files, and `scratchpad/cliproxy/logs/` contain plaintext API keys, cookies, and prompts. Treat them as sensitive credentials and never commit or share them.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report privately via **GitHub Security Advisories** on the repository (`Security` -> `Report a vulnerability`), including:
- Affected component and commit/version
- Reproduction steps or proof of concept
- Potential impact and any suggested remediation

We aim to acknowledge reports within 72 hours and publish a fix or mitigation promptly.

## Educational & Authorized Use Disclaimer

Glasscage is provided "AS IS" under the Apache-2.0 License strictly for educational purposes, defensive security engineering, local observability, and authorized testing on systems and networks you own or have explicit written permission to inspect. The author and contributors accept no responsibility or liability for any misuse, unauthorized interception, or damage resulting from the use of this software. See [`NOTICE`](NOTICE).
