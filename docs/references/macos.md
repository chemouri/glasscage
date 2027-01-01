# macOS (Docker Desktop & OrbStack) Setup and Troubleshooting

Glasscage runs a Linux devcontainer on top of Docker. On macOS (Apple Silicon
`arm64` and Intel `x86_64`), you can run Glasscage with either **OrbStack** or
**Docker Desktop**, and pull the prebuilt multi-arch image (`linux/arm64` and
`linux/amd64`) directly from GHCR.

## Choosing OrbStack vs Docker Desktop

| Runtime | Recommended | Strengths | Notes |
| --- | --- | --- | --- |
| **OrbStack** | Yes | Fast startup, low idle RAM/CPU, fast VirtioFS bind mounts, native `arm64` Linux VM | Free for personal/non-commercial use; check licensing for commercial teams |
| **Docker Desktop** | Yes | Standard Docker UI, built-in VirtioFS + Rosetta option, wide enterprise support | Set file sharing implementation to **VirtioFS** in *Settings -> General* |

## Prerequisites

Install the host CLI dependencies (Homebrew example):

```bash
brew install git node python
npm install -g @devcontainers/cli
```

Confirm your Docker daemon is reachable and check which architecture it reports:

```bash
docker info --format '{{.Architecture}} (server {{.ServerVersion}})'
```

## Installing & Starting with the Prebuilt Multi-Arch Image

```bash
curl -fsSL https://raw.githubusercontent.com/chemouri/glasscage/main/install.sh | bash
gcage doctor
gcage up --prebuilt
gcage
```

- On Apple Silicon (`arm64`), `gcage up --prebuilt` pulls the native
  `linux/arm64` manifest of `ghcr.io/chemouri/glasscage` without Rosetta
  emulation overhead.
- If you customize `.devcontainer/tools.env` or select a preset (`gcage profile
  lean`), run `gcage up --build` (or plain `gcage up`, which falls back to a
  local build whenever local config differs from the prebuilt image).

## Reaching Host Web Apps (`host.docker.internal`)

Inside the Glasscage container, `localhost` is the container itself. To reach a
dev server running on macOS (for example `http://localhost:3000` on your Mac),
use:

```text
http://host.docker.internal:3000
```

Both Docker Desktop and OrbStack resolve `host.docker.internal` to the macOS
host automatically. Ensure your macOS dev server binds to `0.0.0.0` (or the
loopback bridge accepted by your Docker runtime) and allow the port if the macOS
Application Firewall prompts.

## Recommended Docker Resource Settings

- **Memory:** at least **6–8 GB** (12 GB+ if running heavy desktop IDEs or
  browser automation inside the virtual desktop `:7900`).
- **CPU:** **4+ cores** for responsive builds and multi-agent sessions.
- **File sharing (Docker Desktop):** enable **VirtioFS** (*Settings -> General
  -> Choose file sharing implementation -> VirtioFS*) for fast bind-mounted
  `/links/<repo>` performance. Avoid legacy `gRPC FUSE` or `osxfs`.

## Common Pitfalls

### Cloud macOS VMs without nested virtualization (`kern.hv_support: 0`)

Ephemeral cloud macOS VMs often do not expose Apple's Hypervisor framework to
guests, which prevents Docker Desktop and OrbStack from starting a local Linux
VM. Check from Terminal:

```bash
sysctl -n kern.hv_support
```

If this prints `0`, run Glasscage on a local Mac or Linux host, or point your
local `gcage` CLI at a remote Linux Docker host over SSH:

```bash
export DOCKER_HOST=ssh://user@remote-docker-host
docker info
```

Or configure a persistent Docker context:

```bash
docker context create remote --docker "host=ssh://user@remote-docker-host"
docker context use remote
```

### `gcage` not found on `PATH` (zsh default shell)

macOS uses `zsh` by default. `gcage self-install` links `gcage`, `glasscage`,
and `devc` into `~/.local/bin` and wires zsh completions into
`~/.local/share/zsh/site-functions/_gcage`. If `~/.local/bin` is not on your
`PATH`, add to `~/.zshrc`:

```zsh
export PATH="$HOME/.local/bin:$PATH"
```

Then restart your shell (`exec $SHELL`) and run `gcage doctor` to confirm CLI
links and zsh completion checks are `[OK]`.

### Slow bind mounts or large `node_modules` inside `/links`

Keep scratch repositories and agent working trees inside the container's
`/scratchpad/<tool>` (or named volumes) when possible, and link only the host
repositories you actively need via `gcage link add <path>` (read-only by
default).

### Troubleshooting Checklist

```bash
gcage doctor                    # Verify Docker, Node, Python, CLI links, completions & Glasstap checksums
gcage status --json             # Check container state cleanly
gcage desktop status            # Check TigerVNC + noVNC virtual desktop (:7900)
gcage sentinel status           # Check Glasstap L7 proxy & egress rules (:8090)
```
