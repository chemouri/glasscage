# Security Policy

## Threat Model & Containment Boundaries

Glasscage is designed to **contain, observe, and audit** AI coding agents running inside a local Docker devcontainer:

### What Glasscage enforces by default
- **Loopback-only service exposure**: All container `appPort` mappings, dynamic `glasscage forward` relays, and the local Control Panel (`control-panel/`) bind strictly to `127.0.0.1` — never `0.0.0.0`.
- **Authenticated virtual desktop**: noVNC (`:7900`) is served by `virtual-desktop/bin/novnc-gate.py`, not by a bare `websockify` static server. Nothing — not even a static asset — is returned without a capability token exchanged for an `HttpOnly; SameSite=Strict` HMAC session cookie; the WebSocket additionally requires a same-origin `Origin` and a signed per-tab client id. The RFB server itself listens on a `0600` Unix socket (no TCP listener) when TigerVNC supports it. See [Virtual desktop access control](#virtual-desktop-access-control).
- **Transparent L7 Egress Inspection & Policy Guard**: Outbound TCP traffic from the container (`--all-ports` by default) is redirected through **Glassgate** (`glassgate`), which enforces declarative per-process domain/URI allowlists and blocklists (`/shared/egress.yaml`), captures pre-drop blocked payloads, restricts DNS (`block_dns_tunneling: true`), and blocks uninspected IPv6/QUIC egress (`GLASSGATE_V6`, `GLASSGATE_QUIC`).
- **Read-only host-executed tree & `.git/`**: Inside the container, `.devcontainer/`, `.git/`, `scripts/`, `control-panel/`, `startup.d/`, `virtual-desktop/`, `install.sh`, and `install.ps1` are overlaid as read-only bind mounts so in-container processes cannot rewrite host-executed CLI code or repository objects/refs.
- **Default git push block & read-only linked repos**: System git config inside the image rewrites push URLs to `nopush://` (blocking `git push` even with `--no-verify` unless intentionally overridden), and `gcage link add` mounts shared folders read-only by default (opt into read-write with `--rw`).
- **Host firewall isolation**: The container cannot reach host services unless explicitly opened per-port via `glasscage host-port add <port>` (scoped `socat` + `ufw` rule on the Docker bridge).
- **Local Control Panel hardening**: Ephemeral loopback binding, strict `Host` header allowlist (anti-DNS-rebinding), 256-bit capability token -> `HttpOnly; SameSite=Strict` HMAC-SHA3-256 session cookie, per-session 256-bit CSRF + Origin checks, optional Post-Quantum Hybrid TLS 1.3 (`--tls`, `X25519MLKEM768`), 100% offline CSP (`default-src 'none'`), and zero arbitrary shell execution.
- **Secret hygiene**: Credentials live in Docker named volumes and are snapshotted into gitignored `secrets/` (`chmod 600`). `shared/captures/` and `shared/logs/` are gitignored because they contain decrypted TLS traffic and session keys.

### Important non-goals & opt-in risks
- **Container ≠ VM**: Docker shares the host Linux kernel. Do not run untrusted kernel exploits inside a devcontainer; use a VM/microVM if you require kernel-level isolation.
- **`CAP_NET_ADMIN` / `NET_RAW` / `/dev/net/tun` & container `sudo`**: Required inside the container for iptables transparent proxying, packet capture, and optional VPN routing. Because the devcontainer user (`vscode`) has passwordless `sudo` for interactive package management (and `.devcontainer/.zshrc` provides the opt-in `claude-yolo` alias), **the container as a whole is the outer containment boundary** — in-container egress enforcement protects against misbehaving vendor binaries, SDKs, and non-root telemetry, whereas an unbypassable firewall against a root-capable agent requires host-side Glassgate or an external router (`gcage-sec-router`).
- **Loopback AI gateways (`:8317`, `:20128`, `:2048`, `:8007`)**: Published strictly on `127.0.0.1` with generated bearer keys/passwords. Never disable authentication in a gateway's Web UI, as some upstream gateway builds send permissive CORS headers (`Access-Control-Allow-Origin: *`).
- **Opt-in `profile security` (Strix / Decepticon / OpenHack)**: Security-testing agents are **disabled by default** (`INSTALL_STRIX=0`, `INSTALL_DECEPTION=0`). Mounting the host Docker socket (`/var/run/docker.sock`) grants effective host-root privileges — only enable it on disposable machines or dedicated VMs.
- **Decrypted capture files**: `shared/captures/sslkeylog.log`, `.pcap` files, and `scratchpad/cliproxy/logs/` contain plaintext API keys, cookies, and prompts. Treat them as sensitive credentials and never commit or share them.

### Virtual desktop access control

The desktop is a full input channel into the container, so it is treated as a
privileged surface rather than a static file share:

- **Token -> session**: `gcage display url` prints `http://127.0.0.1:7900/open?token=...`.
  The token (32 hex chars, `0600`, rotatable with `gcage display token --rotate` and
  full cookie/tab revocation via `gcage display token --rotate --revoke-sessions`)
  is exchanged once for a role-bound session cookie (`c` for controller-capable,
  `v` for strictly view-only `--view-only` links) and immediately disappears from
  the URL. Bare `vnc.html` bookmarks, bare `/` and bare `/websockify` upgrades
  are refused.
- **Transport**: TigerVNC listens on `display-vnc.sock` with mode `0600`. There is
  no VNC TCP port to find, scan, or reach from a browser extension.
- **Same-origin only**: strict `Host` allowlist (anti DNS-rebinding via
  `VD_GATE_ALLOWED_HOSTS`) and an `Origin` check on the WebSocket upgrade and on
  `/control`, plus a per-client CSRF token.
- **Guessing is useless**: constant-time comparison plus a per-peer failure budget
  with lockout (`429`) on `/open`.
- **One resize owner**: exactly one connection owns input and remote resize.
  Viewers have `KeyEvent`, `PointerEvent`, `ClientCutText`, `SetDesktopSize` and
  QEMU key events dropped *in the gateway*, so a patched client cannot bypass it.
  Controllers get their resize requests coalesced (350 ms). This is what stopped
  extra browser windows from resizing the XRandR desktop — and the apps on it —
  back and forth indefinitely.
- **Residual scope**: any process already able to use `DISPLAY=:99` inside the
  container (`gcage display click`, `xdotool`) can drive the desktop by design.
  The gateway protects the *remote* path (browser, host, other containers), not
  the container's own process isolation, which is the devcontainer's trust border.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report privately via **GitHub Security Advisories** on the repository (`Security` -> `Report a vulnerability`), including:
- Affected component and commit/version
- Reproduction steps or proof of concept
- Potential impact and any suggested remediation

We aim to acknowledge reports within 72 hours and publish a fix or mitigation promptly.

## Educational & Authorized Use Disclaimer

Glasscage is provided "AS IS" under the Apache-2.0 License strictly for educational purposes, defensive security engineering, local observability, and authorized testing on systems and networks you own or have explicit written permission to inspect. The author and contributors accept no responsibility or liability for any misuse, unauthorized interception, or damage resulting from the use of this software. See [`NOTICE`](NOTICE).
