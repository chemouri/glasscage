<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg" />
    <img src="assets/logo-light.svg" alt="Glasscage" width="72" height="72" />
  </picture>
</p>

<h1 align="center">Glasscage</h1>

<p align="center">
  <strong>A throwaway Linux workstation for coding agents: desktop, browser and per-app firewall inside the box, your credentials outside it.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-0f6b3f.svg" /></a>
  <a href="https://github.com/chemouri/glasscage/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/chemouri/glasscage/actions/workflows/ci.yml/badge.svg" /></a>
  <a href="SECURITY.md"><img alt="Local-First" src="https://img.shields.io/badge/exposure-127.0.0.1%20only-15171c.svg" /></a>
</p>

```bash
curl -fsSL https://raw.githubusercontent.com/chemouri/glasscage/main/install.sh | bash
gcage profile lean && gcage up     # Pull prebuilt image or build & start (omit `profile lean` for all tools)
gcage                              # Open the 100% offline local Web Control Panel
```

<p align="center">
  <img src="docs/demo/overview.gif" alt="Glasscage CLI walkthrough: profiles, container status, per-process egress rules, and secret snapshots" width="860" />
</p>

<p align="center">
  <a href="https://chemouri.github.io/glasscage/player.html"><strong>Watch the demo (1:11)</strong></a> ·
  <a href="docs/references/explainer-video-with-gflow.md">How it was made</a>
</p>

Break the container, delete it, and rebuild in minutes without logging back into eight tools (`gcage backup-secrets`). *Glasscage is the cage; [Glasstap](https://github.com/Correlens/glasstap) is the glass. Use either alone, or both.*

- **What you get:** Disposable Ubuntu 26.04 devcontainer with a TigerVNC/noVNC browser desktop (`:7900`), pre-wired CLI agents and desktop IDEs (Claude Code, Cursor CLI, Kimi Code, Grok CLI, Kiro, Mistral Vibe, Antigravity, Trae IDE, OpenWork, T3 Code, Qoder), read-only host repo/CLI mounts + blocked `git push` by default, and transparent per-process L7 inspection + Find & Block rules (`:8090`).
- **What it is not:** **Not a VM** — Docker shares the host kernel and the container has `NET_ADMIN`/`NET_RAW` + `sudo` (use a VM for hostile kernel exploits). Normal-mode egress ships `default_action: allow` for unlisted processes unless you set `default_action: "block"` in `/shared/egress.yaml` (the dedicated security router fails closed). Linux first; [macOS](docs/references/macos.md) via Docker Desktop or OrbStack; Windows via [WSL2](docs/references/windows-wsl2.md).

- **Inventory & Versions**: [`metadata.json`](metadata.json) · **LLM/Agent Index**: [`llms.txt`](llms.txt) · **Changelog**: [`CHANGELOG.md`](CHANGELOG.md) · **Agent Conventions**: [`AGENTS.md`](AGENTS.md) · **Security & Threat Model**: [`SECURITY.md`](SECURITY.md) · **Contributing**: [`CONTRIBUTING.md`](CONTRIBUTING.md) · **License**: [`LICENSE`](LICENSE) / [`NOTICE`](NOTICE)

> **Educational & Authorized Use Disclaimer**: Glasscage is provided strictly for educational purposes, defensive engineering, local observability, and authorized testing on systems and networks you own or have explicit written permission to inspect. Provided "AS IS" under Apache-2.0; **the author and contributors accept no responsibility or liability for misuse, unauthorized traffic interception, policy violations, or damage caused by this software.**

---

## Prerequisites

Install these on your host machine before building the container:

- **Docker**: Docker Engine, Docker Desktop, or OrbStack (running daemon). On cloud VMs without nested virtualization (`kern.hv_support: 0` on macOS, `VirtualizationFirmwareEnabled: False` on Windows), run Glasscage on a native Docker Linux host or point Docker at a remote daemon via `DOCKER_HOST=ssh://user@host` / `docker context`.
- **Node.js 20+ & DevContainer CLI**: `npm install -g @devcontainers/cli` (the one-line installers install this automatically when `npm` is available)
- **Python 3.9+**: runs the local Web Control Panel and container setup scripts
- **Git**: clones the repository and handles updates
- **macOS users**: Docker Desktop (VirtioFS) or OrbStack — see the [macOS setup & troubleshooting guide](docs/references/macos.md)
- **Windows users**: WSL2 (recommended) or Git Bash so the launcher scripts can run — see the [Windows & WSL2 guide](docs/references/windows-wsl2.md)
- **Linux rootless Docker / Podman users**: Rootful Docker Engine is recommended; if using rootless Docker or Podman, see the [Linux rootless Docker & Podman notes](docs/references/linux-rootless.md)
- **Optional**: Wireshark GUI on Linux (`sudo usermod -aG wireshark $USER`) only if you want live GUI packet streams — `gcage inspect --stats`, `--stdout`, `--record [secs]`, `--file`, and `gcage sentinel stream` work without `wireshark` or `dumpcap` privileges (and `gcage inspect` falls back to live terminal streaming if Wireshark GUI isn't installed)

---

## Install

### Option 1: Hand it to your coding agent

Paste this prompt into Claude Code, Codex, Cursor, or a similar agent. It reads the installer before running it, builds the container, and checks that everything came up, without printing any secrets:

```text
Install Glasscage from https://github.com/chemouri/glasscage on this machine:
1. Read README.md and install.sh first and tell me what they will do before running anything.
2. Check the prerequisites: a running Docker daemon, Node.js 20+, Python 3.9+, and Git.
3. Run install.sh (add --no-deps if I already have @devcontainers/cli) and make sure `gcage` is on my PATH.
4. Optionally run `gcage profile lean` for a smaller first build, then `gcage up`.
5. Verify with `gcage status` and `gcage egress status`, and confirm the ports bind to 127.0.0.1 only.
6. Never print, log, or paste tokens, API keys, cookies, or files under secrets/.
```

### Option 2: macOS & Linux

```bash
curl -fsSL https://raw.githubusercontent.com/chemouri/glasscage/main/install.sh | bash
```

Installs the latest stable release tag (`vX.Y.Z`) by default. Pass `--ref main` (or `GLASSCAGE_REF=main`) for unreleased `main`.

### Option 3: Windows (PowerShell)

```powershell
irm https://raw.githubusercontent.com/chemouri/glasscage/main/install.ps1 | iex
```

Installs the latest stable release tag (`vX.Y.Z`) by default. Pass `-Ref main` (or `$env:GLASSCAGE_REF = "main"`) for unreleased `main`.

For Docker Desktop WSL2 integration, remote daemons, line endings, and path performance, see [`docs/references/windows-wsl2.md`](docs/references/windows-wsl2.md).

### Option 4: From source

```bash
git clone https://github.com/chemouri/glasscage.git
cd glasscage
./scripts/gcage self-install         # Links `gcage`, `glasscage`, and `devc` + completions
gcage up                             # Pulls signed GHCR multi-arch image when available, else builds locally
gcage                                # Open the offline local Web Control Panel
```

**Prebuilt GHCR images vs. local build:**
- `gcage up` automatically uses the multi-arch `ghcr.io/chemouri/glasscage` image (`linux/amd64` + `linux/arm64`) when your workspace matches the default tool switches and the tag is published — verifying its keyless Sigstore `cosign` signature when `cosign` is installed. Pass `--prebuilt` to require the prebuilt image, or `--build` (or customize `.devcontainer/tools.local.env` / `gcage profile lean`) to build locally from `.devcontainer/Dockerfile`.
- Verify a published image manually:

```bash
cosign verify ghcr.io/chemouri/glasscage:latest \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github\.com/chemouri/glasscage/\.github/workflows/image\.yml@'

gh attestation verify oci://ghcr.io/chemouri/glasscage:latest --owner chemouri
```

- **Dev Container Template & Glasstap Feature:** Standalone definitions live in [`src/glasscage/`](src/glasscage/README.md) (`ghcr.io/chemouri/glasscage/templates/glasscage`) and [`features/src/glasstap/`](features/src/glasstap/README.md) (`ghcr.io/chemouri/glasscage/features/glasstap`).

After your first `gcage up`, log in to the tools you plan to use inside the container (`gcage shell`, or via the virtual desktop for GUI apps), then snapshot your credentials to the host:

```bash
gcage backup-secrets                 # Saves logins + Glasstap /var/lib/sentinel config/AI env into host secrets/ (chmod 600)
```

`gcage backup-secrets` and `gcage restore-secrets` also back up and restore Glasstap's `/var/lib/sentinel/` runtime/AI configuration (`config.yaml`, `sentinel.env`, rules, dissectors, protos, templates, and custom `creds/*.json`) and merge custom AI environment variables while strictly excluding root-only `ui.token` and `ca/` (`ca.key`). Future rebuilds restore those credentials automatically.

Optional host helpers:

```bash
gcage host-port defaults             # Expose common local dev ports to the container
sudo usermod -aG wireshark $USER     # Optional: live Wireshark GUI streaming on Linux (CLI inspect/record need no group)
```

---

## Everyday Workflow

`gcage` is the primary command. `glasscage` and `devc` remain compatibility aliases.
The implementation and completions live in `scripts/gcage` and `scripts/gcage-completion.*`;
`devc` is only a compatibility symlink.

Rebuilds now build and preflight while your services keep running, then perform
an interruption-bounded cutover with readiness checks and named-volume rollback.
See [safe rebuild and recovery](docs/references/rebuild.md) for guarantees and limits.

```bash
# Lifecycle & Local Web Control Panel
gcage                                # Open the offline Web Control Panel
gcage panel --tls                    # Start Control Panel with PQ Hybrid TLS 1.3
gcage up | down | status | rebuild
gcage shell                          # Interactive shell inside the container
gcage exec <cmd>                     # Run a single command inside the container

# Virtual Desktop & Desktop Apps
gcage display url                    # Tokenized noVNC desktop link (:7900, auth)
gcage display token [--rotate]       # Capability token for agents/automation
gcage display status                 # TigerVNC + noVNC gateway health
gcage display list | clean-orphans   # Inspect displays and reap idle orphan Xvfb servers
gcage display screenshot             # Capture a PNG of the virtual desktop
gcage desktop list                   # List registered desktop GUI apps
gcage desktop <app> start | status   # Control a GUI app on display :99

# Profiles
gcage profile lean | default | full | coder | security  # Switch active toolset preset in tools.env

# Security Profile: REA (opt-in)
gcage rea status | providers         # Check REA + Hopper/pwntools/Ghidra/JADX health
gcage rea update                     # Upgrade rea-agents globally and refresh MCP configs
gcage rea provider-install <name>    # Provision pwntools|hopper|ghidra|jadx on demand

# Network Transparency & Egress Guard
gcage sentinel url                   # Open the Glasstap Web Inspector (:8090)
gcage egress status | enforce | audit
gcage egress test <host> [process]   # Check whether a process can reach a host
gcage inspect --stdout               # Stream live decrypted L7 traffic in terminal
gcage inspect --stats                # Show upload/download totals by endpoint
gcage inspect --record [secs]        # Record decrypted L7 PCAP via Glasstap
gcage inspect                        # Open live Wireshark GUI (falls back to terminal stream)

# AI & MCP Gateways (127.0.0.1 only)
gcage cliproxy status | url | key     # CLIProxyAPI gateway (:8317+, auto-probed)
gcage omniroute status | url | apikey # OmniRoute multi-protocol gateway (:20128)
gcage gflow status | url | key | mcp  # gflow-cli Google Flow MCP & OpenAI image API (:8008+, auto-probed)
gcage gflow login | doctor | update   # Sign in via noVNC (:7900), diagnose, or upgrade
gcage display mcp                     # Print Virtual Desktop Streamable HTTP MCP config (:7900/mcp)

# Port Bridges, Repos & Skills
gcage host-port add <port>           # Expose a host port to the container
gcage forward add <port>             # Expose a container port to 127.0.0.1
gcage link add <path>                # Mount a host repository at /links/<name>
gcage sync-skills                    # Push skills/ updates into the running container
```

---

## Screenshots

| Virtual Desktop with CDP Automation (`:99` + noVNC) |
| :---: |
| <img src="docs/assets/screenshots/virtual-desktop.png" alt="Built-in Virtual Desktop with CDP automation (TigerVNC + noVNC + Openbox)" width="820" /> |

| Control Panel — Tools & Profiles | Control Panel — Vitals & Processes |
| --- | --- |
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/site/assets/screenshots/control-panel-tools.png" /><img src="docs/assets/screenshots/control-panel-tools.png" alt="Offline Web Control Panel — Tools and Profiles" width="400" /></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/site/assets/screenshots/control-panel-vitals.png" /><img src="docs/assets/screenshots/control-panel-vitals.png" alt="Offline Web Control Panel — Vitals and Processes" width="400" /></picture> |

---

## Architecture & Layout

```
.devcontainer/
  devcontainer.json       Container definition: ports, mounts, volumes, lifecycle hooks
  Dockerfile              Self-built image (Ubuntu 26.04 LTS), zero third-party devcontainer base
  post_install.py         postCreateCommand: credentials, CA trust, skills sync
  startup.sh              postStartCommand: starts sentinel, desktop, background sync
  sentinel/               Transparent L7 proxy, egress guard, DNS lockdown
  tools.env               Feature toggles for optional tools (override in tools.local.env)
AGENTS.md                 Conventions and boundaries read by tools inside the sandbox
skills/                   Reusable tool and workflow skills synced via `gcage sync-skills`
scripts/                  Lifecycle, desktop app, backup, and forwarding scripts
control-panel/            Offline local Web Control Panel SPA (`gcage panel`)
virtual-desktop/          Portable TigerVNC + noVNC + Openbox desktop layer
secrets/                  Backed-up credentials (git-ignored, chmod 600)
shared/                   Bind-mounted at /shared (captures, logs, egress.yaml)
scratchpad/               Bind-mounted at /scratchpad (per-tool working directories)
links/                    Bookkeeping and mounts for explicitly linked host repos
docs/                     Architecture guides, deep references, and project site
```

---

## Virtual Desktop

**Virtual Desktop & noVNC (`:7900`, `virtual-desktop/`)**: Runs `Xtigervnc` with dynamic browser window resizing and clipboard sync (plus `Xvfb` fallback), Openbox, `tint2` app dock, terminal, file manager, Firefox/Chrome, and a CLI for screenshots, video recording, window focus, and input automation (`gcage display ...`). Also available as a standalone Docker Compose layer in [`virtual-desktop/`](virtual-desktop/README.md).

---

## Network Transparency & Egress Guard

Glasstap (`INSTALL_SENTINEL=1` by default) sits transparently in front of outbound traffic from the container:

- **TLS decryption**: Outbound TCP passes through the Rust `glasstap` proxy using a local container-trusted root CA (`/usr/local/share/ca-certificates/glasstap-ca.crt`). Traffic is decrypted in-process and inspected via Glasstap's authenticated REST/WebSocket API and built-in decrypted L7 PCAP Session Recorder (no `sslkeylog.log` required).
- **Per-process allowlist**: Rules live in `/shared/egress.yaml`. Switch between `audit` (log everything) and `enforce` (block unlisted hosts per listed process) at any time. Note: `default_action` ships as `allow` for unlisted processes; set `default_action: "block"` in `/shared/egress.yaml` if you want unlisted binaries blocked too.
- **DNS lockdown**: Firewall rules prevent direct UDP port 53 tunneling around the proxy.
- **Inspection views**: Open the browser UI (`gcage sentinel url`), stream live requests in the terminal (`gcage inspect --stdout`), inspect per-endpoint byte totals (`gcage inspect --stats`), or open Wireshark (`gcage inspect`).

See [`docs/egress-whitelist-architecture.md`](docs/egress-whitelist-architecture.md) and [`docs/references/sentinel-ui.md`](docs/references/sentinel-ui.md) for the full threat model and UI guide.

---

## Extending Glasscage

Glasscage separates core container isolation from individual tools so you can add almost any CLI/TUI tool or desktop/IDE app without rewriting the sandbox:

- **CLI / TUI tools**: Add a toggle in `.devcontainer/tools.env`, install the binary in `.devcontainer/Dockerfile`, and add a lightweight helper script in `scripts/`. See [`CONTRIBUTING.md`](CONTRIBUTING.md).
- **Desktop / IDE apps**: Drop a single config file in `scripts/desktop-apps/<app>.conf` to get launch, stop, status, logs, backup/restore, noVNC access, and an isolated Chrome DevTools port automatically via `gcage desktop <app> ...`. See [`docs/references/desktop-apps.md`](docs/references/desktop-apps.md). The desktop's token-auth entry point (`gcage display url`), resize ownership and agent automation are documented in [`docs/references/virtual-desktop.md`](docs/references/virtual-desktop.md).
- **Skills**: Place reusable agent/tool instructions under `skills/` and push them live without rebuilding via `gcage sync-skills`. The upstream Glasstap runbook is vendored at `skills/glasstap/SKILL.md` and can be refreshed anytime via `./scripts/update-glasstap-bin.sh --sync-skill`.

---

## Scratchpads & Linked Repositories

- **Scratchpads**: Tools run in separate folders under `/scratchpad/<tool>` (bind-mounted from host `scratchpad/`), so files survive container restarts and rebuilds.
- **Linked repositories**: Share a host repository into `/links/<name>` with `gcage link add /path/to/repo` (read-only by default; pass `--rw` for write access). Your host `~/.gitconfig` is mounted read-only for commit attribution, and pushing from inside the container is blocked by default via system git `pushInsteadOf "nopush://"` rules.

---

## Documentation & References

- **AI & MCP Gateways (CLIProxyAPI, OmniRoute, gflow-cli)**: [`docs/references/cliproxy.md`](docs/references/cliproxy.md), [`docs/references/omniroute.md`](docs/references/omniroute.md), [`docs/references/gflow.md`](docs/references/gflow.md)
- **VPN Egress Routing**: [`docs/references/vpn.md`](docs/references/vpn.md)
- **Linux Rootless Docker & Podman Compatibility Notes**: [`docs/references/linux-rootless.md`](docs/references/linux-rootless.md)
- **macOS Setup and Troubleshooting**: [`docs/references/macos.md`](docs/references/macos.md)
- **Windows & WSL2 Setup and Troubleshooting**: [`docs/references/windows-wsl2.md`](docs/references/windows-wsl2.md)
- **Port Forwarding (Host <-> Container)**: [`docs/references/port-forwarding.md`](docs/references/port-forwarding.md)
- **Kimi Code & Grok CLI Integration**: [`docs/references/kimi-and-grok.md`](docs/references/kimi-and-grok.md)
- **Kiro CLI**: [`docs/references/kiro.md`](docs/references/kiro.md)
- **Mistral Vibe CLI & Cursor CLI**: [`docs/references/vibe-and-cursor.md`](docs/references/vibe-and-cursor.md)
- **Virtual Desktop Access & Automation (token, resize owner, Playwright/CDP)**: [`docs/references/virtual-desktop.md`](docs/references/virtual-desktop.md)
- **Desktop Apps on the Virtual Display (`gcage desktop`, Trae IDE, OpenWork, T3 Code)**: [`docs/references/desktop-apps.md`](docs/references/desktop-apps.md), [`docs/references/trae-ide.md`](docs/references/trae-ide.md), [`docs/references/openwork.md`](docs/references/openwork.md), [`docs/references/t3-code.md`](docs/references/t3-code.md)
- **Coding Agents (opt-in via `gcage profile coder`: Qoder CLI/IDE, T3 Code)**: [`docs/references/qoder.md`](docs/references/qoder.md)
- **Security-Testing Agents (opt-in via `gcage profile security`)**: [`docs/references/security-agents.md`](docs/references/security-agents.md), [`docs/references/rea.md`](docs/references/rea.md)
- **Multica Runtime Management**: [`docs/references/multica.md`](docs/references/multica.md)
- **Glasstap Web UI & Packet Explorer**: [`docs/references/sentinel-ui.md`](docs/references/sentinel-ui.md)
- **Egress Whitelisting & Threat Model**: [`docs/egress-whitelist-architecture.md`](docs/egress-whitelist-architecture.md)
- **Egress & Telemetry Audit Example**: [`docs/agy-egress-telemetry-analysis.md`](docs/agy-egress-telemetry-analysis.md)
