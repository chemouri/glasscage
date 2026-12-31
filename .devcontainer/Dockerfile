# Claude Code Devcontainer
# Based on Microsoft devcontainer image for better devcontainer integration
FROM ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 AS uv
FROM mcr.microsoft.com/devcontainers/base:ubuntu26.04@sha256:e15941f70f26542ef9b0ef4bb64f88b8ecdfe8c3372e730ab6e405792805e742

ARG TZ
ENV TZ="$TZ"

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Install additional system packages (base image already includes git, curl, sudo, etc.)
RUN echo "wireshark-common wireshark-common/install-setuid boolean true" | debconf-set-selections && \
  DEBIAN_FRONTEND=noninteractive apt-get update && \
  DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  # Sandboxing support for Claude Code
  bubblewrap \
  socat \
  # Modern CLI tools
  fd-find \
  ripgrep \
  tmux \
  zsh \
  # Build tools
  build-essential \
  # Utilities
  jq \
  nano \
  # SQLite CLI: OmniRoute keeps all its state in a WAL database, and a
  # WAL-consistent hot backup needs `sqlite3 ... ".backup"` - plain cp is unsafe.
  sqlite3 \
  unzip \
  vim \
  libcap2-bin \
  # Network tools (for security testing)
  dnsutils \
  ipset \
  iptables \
  iproute2 \
  # Network monitoring / sentinel (traffic capture + sharkd PCAP inspection)
  tcpdump \
  tshark \
  libnss3-tools \
  python3-yaml \
  python3-psutil \
  && apt-get clean && rm -rf /var/lib/apt/lists/*

# Debian ships fd-find as `fdfind`. The zsh alias only helps interactive
# shells - anything shelling out non-interactively (i.e. an agent) needs a
# real `fd` on PATH.
RUN ln -sf "$(command -v fdfind)" /usr/local/bin/fd

# Grant packet-capture capabilities directly on the binaries (defense in depth;
# sentinel still invokes tcpdump via sudo since that's the proven path, but this
# means capture also works for anything that shells out to tcpdump/dumpcap directly).
RUN groupadd -f wireshark && \
  for bin in "$(command -v dumpcap)" "$(command -v tcpdump)"; do \
    [ -n "$bin" ] && setcap cap_net_raw,cap_net_admin+eip "$bin" || true; \
  done

# Install git-delta
# renovate: datasource=github-releases depName=dandavison/delta
ARG GIT_DELTA_VERSION=0.20.1
RUN ARCH=$(dpkg --print-architecture) && \
  case "${ARCH}" in \
    amd64) DELTA_SHA256="0683067a4cbbcc19b9fd2841253131d1b37ccfa724725098d811d4d0d9fcc25b" ;; \
    arm64) DELTA_SHA256="6e08b734d611037eb9eb5db883cab7ac0a089216a9efdc1d2caac44319029c28" ;; \
    *) echo "Unsupported architecture: ${ARCH}" && exit 1 ;; \
  esac && \
  curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 "https://github.com/dandavison/delta/releases/download/${GIT_DELTA_VERSION}/git-delta_${GIT_DELTA_VERSION}_${ARCH}.deb" -o /tmp/git-delta.deb && \
  echo "${DELTA_SHA256}  /tmp/git-delta.deb" | sha256sum -c - && \
  dpkg -i /tmp/git-delta.deb && \
  rm /tmp/git-delta.deb

# Install uv (Python package manager) via multi-stage copy
COPY --from=uv /uv /usr/local/bin/uv

# Install fzf from GitHub releases (newer than apt, includes built-in shell integration)
# renovate: datasource=github-releases depName=junegunn/fzf
ARG FZF_VERSION=0.74.5
RUN ARCH=$(dpkg --print-architecture) && \
  case "${ARCH}" in \
    amd64) FZF_ARCH="linux_amd64"; FZF_SHA256="d47d7f882972c7d674dbbba998ffa4116e68379616ffac7695d0671e9a722c5f" ;; \
    arm64) FZF_ARCH="linux_arm64"; FZF_SHA256="cf058001da21724a469b714a29cf4aab9cbe860d218a0d6c1b5b661efad7784c" ;; \
    *) echo "Unsupported architecture: ${ARCH}" && exit 1 ;; \
  esac && \
  curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 "https://github.com/junegunn/fzf/releases/download/v${FZF_VERSION}/fzf-${FZF_VERSION}-${FZF_ARCH}.tar.gz" -o /tmp/fzf.tar.gz && \
  echo "${FZF_SHA256}  /tmp/fzf.tar.gz" | sha256sum -c - && \
  tar -xzf /tmp/fzf.tar.gz -C /usr/local/bin && \
  rm /tmp/fzf.tar.gz

# Create directories and set ownership (combined for fewer layers)
# .multica / .gemini / .aistudio2api / .geminiweb are seeded here so first-use of
# their named volumes (see devcontainer.json) inherit vscode ownership instead of
# being created root-owned.
RUN mkdir -p /commandhistory /workspace /home/vscode/.claude /home/vscode/.multica /home/vscode/.gemini /home/vscode/.cli-proxy-api /home/vscode/.omniroute /home/vscode/.aistudio2api /home/vscode/.geminiweb /shared/captures /shared/logs /opt /opt/npm-global && \
  touch /commandhistory/.bash_history && \
  touch /commandhistory/.zsh_history && \
  chown -R vscode:vscode /commandhistory /home/vscode/.claude /home/vscode/.multica /home/vscode/.gemini /home/vscode/.cli-proxy-api /home/vscode/.omniroute /home/vscode/.aistudio2api /home/vscode/.geminiweb /shared /opt /opt/npm-global && \
  git config --system --add url."nopush://".pushInsteadOf "https://" && \
  git config --system --add url."nopush://".pushInsteadOf "http://" && \
  git config --system --add url."nopush://".pushInsteadOf "ssh://" && \
  git config --system --add url."nopush://".pushInsteadOf "git+ssh://" && \
  git config --system --add url."nopush://".pushInsteadOf "git://" && \
  git config --system --add url."nopush://".pushInsteadOf "git@"

# Set environment variables
ENV DEVCONTAINER=true
ENV SHELL=/bin/zsh
ENV EDITOR=nano
ENV VISUAL=nano

WORKDIR /workspace

# Switch to non-root user for remaining setup
USER vscode

# Set PATH early so claude and other user-installed binaries are available.
# fnm's default alias is included so node/npm/npx work in ANY shell: fnm is
# normally wired up by .zshrc, which non-interactive shells never read, so an
# agent running `bash -c` would otherwise have no node at all.
ENV PATH="/home/vscode/.fnm:/home/vscode/.fnm/aliases/default/bin:/home/vscode/.local/bin:$PATH"

# Install Claude Code natively with marketplace plugins.
# CLAUDE_CODE_VERSION optionally pins a specific release (e.g. 2.1.153); empty
# installs latest. install.sh takes the version as its first positional arg and
# also accepts "stable"/"latest". Pinning exists to work around endpoints that
# break on a newer CLI - notably Morph's "invalid message role: 'system'" 400 -
# and is driven by .devcontainer/claude-version via `devc pin-claude`. When a
# version is pinned, post_install.py also sets DISABLE_AUTOUPDATER (in
# settings.json) so the auto-updater can't silently undo the pin.
#
# Every agent CLI / gateway below has an INSTALL_<TOOL> switch (1 = install, 0 =
# skip) fed from .devcontainer/tools.env by `devc` - see that file. Each tool
# stays in its own RUN so a switch only invalidates that tool's layer onward.
COPY --chmod=0755 .devcontainer/bin/verified-install.sh /usr/local/lib/verified-install.sh

ARG INSTALL_CLAUDE=1
ARG CLAUDE_CODE_VERSION=""
ARG CLAUDE_INSTALLER_SHA256="2c5506d110560bf618bbe88f678f2c2a0047c86a9c6585fc84976120b1de0b44"
RUN if [ "${INSTALL_CLAUDE:-1}" = 1 ]; then \
    /usr/local/lib/verified-install.sh https://claude.ai/install.sh "${CLAUDE_INSTALLER_SHA256}" "${CLAUDE_CODE_VERSION}" && \
    claude plugin marketplace add anthropics/skills && \
    claude plugin marketplace add trailofbits/skills && \
    claude plugin marketplace add trailofbits/skills-curated; \
  else echo "INSTALL_CLAUDE=0: skipping Claude Code"; fi

# Install multica CLI natively (client + local daemon only, no self-hosted server:
# omitting --with-server skips the git clone / GHCR image pulls entirely, so this
# tool never depends on multica's docker registry, only on their GitHub release CDN).
ARG INSTALL_MULTICA=1
ARG MULTICA_INSTALLER_SHA256="9567261dd60ef7dbefeb5baf593370a6ca52efe7486b7ff2c5485be88c46a898"
RUN if [ "${INSTALL_MULTICA:-1}" = 1 ]; then \
    /usr/local/lib/verified-install.sh https://raw.githubusercontent.com/multica-ai/multica/main/scripts/install.sh "${MULTICA_INSTALLER_SHA256}"; \
  else echo "INSTALL_MULTICA=0: skipping multica"; fi

# Install the Antigravity CLI (agy) natively
ARG INSTALL_AGY=1
ARG AGY_INSTALLER_SHA256="588bcc376fb7c3ba60f3720bccb3c431644e1e19aebffb32db2be857dcbd15d5"
RUN if [ "${INSTALL_AGY:-1}" = 1 ]; then \
    /usr/local/lib/verified-install.sh https://antigravity.google/cli/install.sh "${AGY_INSTALLER_SHA256}"; \
  else echo "INSTALL_AGY=0: skipping Antigravity (agy)"; fi

# Install Devin CLI natively (cli.devin.ai/install.sh). DEVIN_CLI_VERSION
# optionally pins a specific release; empty installs latest. Bypasses the
# interactive setup wizard during build so it never fails on unattended login.
ARG INSTALL_DEVIN=1
ARG DEVIN_CLI_VERSION=""
ARG DEVIN_INSTALLER_SHA256="a872477de0c731ff5da42193c65852de84ac48f81f19c42f6c312993600c3f0d"
RUN if [ "${INSTALL_DEVIN:-1}" = 1 ]; then \
    set -euo pipefail; \
    /usr/local/lib/verified-install.sh \
      --sed 's/"\$VERSION_DIR\/bin\/\$COMPILED_BIN_NAME" setup/true/' \
      --sed "s/PINNED_VERSION=\"\"/PINNED_VERSION=\"${DEVIN_CLI_VERSION}\"/" \
      https://cli.devin.ai/install.sh "${DEVIN_INSTALLER_SHA256}"; \
    /home/vscode/.local/bin/devin --version; \
  else echo "INSTALL_DEVIN=0: skipping Devin CLI"; fi

# Install CLIProxyAPI (the "AI Gateway" - also serves its Management Center WebUI
# at :8317/management.html). This project ships near-daily releases, so an empty
# CLI_PROXY_API_VERSION installs the latest at build time (resolved via the
# GitHub API, like multica/agy track latest); set it to pin (e.g. 7.2.133).
# `devc upgrade` / `devc cliproxy update` refresh it live between rebuilds.
ARG INSTALL_CLIPROXY=1
ARG CLI_PROXY_API_VERSION=""
RUN if [ "${INSTALL_CLIPROXY:-1}" = 1 ]; then \
    set -euo pipefail; \
    case "$(dpkg --print-architecture)" in \
      amd64) CP_ARCH="linux_amd64" ;; \
      arm64) CP_ARCH="linux_aarch64" ;; \
      *) echo "Unsupported architecture for CLIProxyAPI" && exit 1 ;; \
    esac; \
    ver="${CLI_PROXY_API_VERSION}"; \
    api="https://api.github.com/repos/router-for-me/CLIProxyAPI/releases/latest"; \
    if [ -n "$ver" ]; then ver="v${ver#v}"; api="https://api.github.com/repos/router-for-me/CLIProxyAPI/releases/tags/${ver}"; fi; \
    meta="$(curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 -H 'Accept: application/vnd.github+json' "$api")"; \
    ver="$(printf '%s' "$meta" | jq -r '.tag_name')"; ver="${ver#v}"; \
    asset_name="CLIProxyAPI_${ver}_${CP_ARCH}.tar.gz"; \
    url="$(printf '%s' "$meta" | jq -r --arg n "$asset_name" '.assets[] | select(.name == $n) | .browser_download_url')"; \
    sha="$(printf '%s' "$meta" | jq -r --arg n "$asset_name" '.assets[] | select(.name == $n) | (.digest // "")' | sed 's/^sha256://')"; \
    [[ -n "$url" && "$url" != "null" && "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "ERROR: CLIProxyAPI release $ver missing asset or sha256 digest" >&2; exit 1; }; \
    tmp="$(mktemp -d)"; \
    curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 "$url" -o "$tmp/release.tar.gz"; \
    echo "${sha}  $tmp/release.tar.gz" | sha256sum -c -; \
    tar -xzf "$tmp/release.tar.gz" -C "$tmp"; \
    bin="$(find "$tmp" -maxdepth 2 -type f \( -name CLIProxyAPI -o -name cli-proxy-api \) | head -1)"; \
    install -D -m 0755 "$bin" /home/vscode/.local/bin/cli-proxy-api; \
    rm -rf "$tmp"; \
  else echo "INSTALL_CLIPROXY=0: skipping CLIProxyAPI"; fi

# Install AIStudio2API (Google AI Studio to OpenAI/Anthropic/Gemini compatible API
# gateway + WebUI on :2048).
# An empty AISTUDIO2API_VERSION installs the latest at build time from GitHub releases;
# set it to pin (e.g. 0.3.11 or v0.3.11). `devc upgrade` / `devc aistudio2api update`
# refresh it live between rebuilds.
ARG INSTALL_AISTUDIO2API=1
ARG AISTUDIO2API_VERSION=""
RUN if [ "${INSTALL_AISTUDIO2API:-1}" = 1 ]; then \
    set -euo pipefail; \
    case "$(dpkg --print-architecture)" in \
      amd64) AS_ARCH="linux-amd64" ;; \
      arm64) AS_ARCH="linux-arm64" ;; \
      *) echo "Unsupported architecture for AIStudio2API" && exit 1 ;; \
    esac; \
    ver="${AISTUDIO2API_VERSION}"; \
    api="https://api.github.com/repos/Mag1cFall/AIStudio2API/releases/latest"; \
    if [ -n "$ver" ]; then [[ "$ver" == v* ]] || ver="v$ver"; api="https://api.github.com/repos/Mag1cFall/AIStudio2API/releases/tags/${ver}"; fi; \
    meta="$(curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 -H 'Accept: application/vnd.github+json' "$api")"; \
    ver="$(printf '%s' "$meta" | jq -r '.tag_name')"; [[ "$ver" == v* ]] || ver="v$ver"; \
    asset_name="aistudio2api-${ver}-${AS_ARCH}.tar.gz"; \
    url="$(printf '%s' "$meta" | jq -r --arg n "$asset_name" '.assets[] | select(.name == $n) | .browser_download_url')"; \
    sha="$(printf '%s' "$meta" | jq -r --arg n "$asset_name" '.assets[] | select(.name == $n) | (.digest // "")' | sed 's/^sha256://')"; \
    [[ -n "$url" && "$url" != "null" && "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "ERROR: AIStudio2API release $ver missing asset or sha256 digest" >&2; exit 1; }; \
    tmp="$(mktemp -d)"; \
    curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 "$url" -o "$tmp/release.tar.gz"; \
    echo "${sha}  $tmp/release.tar.gz" | sha256sum -c -; \
    tar -xzf "$tmp/release.tar.gz" -C "$tmp"; \
    bin="$(find "$tmp" -maxdepth 2 -type f -name aistudio2api | head -1)"; \
    install -D -m 0755 "$bin" /home/vscode/.local/bin/aistudio2api; \
    rm -rf "$tmp"; \
  else echo "INSTALL_AISTUDIO2API=0: skipping AIStudio2API"; fi

# Install Gemini-Web2API (Consumer Gemini Web to OpenAI/Claude/Gemini compatible API
# gateway + WebUI on :8007).
ARG INSTALL_GEMINIWEB=1
ARG GEMINIWEB_VERSION=""
RUN if [ "${INSTALL_GEMINIWEB:-1}" = 1 ]; then \
    set -euo pipefail; \
    case "$(dpkg --print-architecture)" in \
      amd64) GW_ARCH="linux-amd64" ;; \
      arm64) GW_ARCH="linux-arm64" ;; \
      *) echo "Unsupported architecture for Gemini-Web2API" && exit 1 ;; \
    esac; \
    ver="${GEMINIWEB_VERSION}"; \
    api="https://api.github.com/repos/Mag1cFall/Gemini-Web2API/releases/latest"; \
    if [ -n "$ver" ]; then [[ "$ver" == v* ]] || ver="v$ver"; api="https://api.github.com/repos/Mag1cFall/Gemini-Web2API/releases/tags/${ver}"; fi; \
    meta="$(curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 -H 'Accept: application/vnd.github+json' "$api")"; \
    ver="$(printf '%s' "$meta" | jq -r '.tag_name')"; [[ "$ver" == v* ]] || ver="v$ver"; \
    asset_name="gemini-web2api-${ver}-${GW_ARCH}.tar.gz"; \
    url="$(printf '%s' "$meta" | jq -r --arg n "$asset_name" '.assets[] | select(.name == $n) | .browser_download_url')"; \
    sha="$(printf '%s' "$meta" | jq -r --arg n "$asset_name" '.assets[] | select(.name == $n) | (.digest // "")' | sed 's/^sha256://')"; \
    [[ -n "$url" && "$url" != "null" && "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "ERROR: Gemini-Web2API release $ver missing asset or sha256 digest" >&2; exit 1; }; \
    tmp="$(mktemp -d)"; \
    curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 "$url" -o "$tmp/release.tar.gz"; \
    echo "${sha}  $tmp/release.tar.gz" | sha256sum -c -; \
    tar -xzf "$tmp/release.tar.gz" -C "$tmp"; \
    bin="$(find "$tmp" -maxdepth 2 -type f -name gemini-web2api | head -1)"; \
    install -D -m 0755 "$bin" /home/vscode/.local/bin/gemini-web2api; \
    rm -rf "$tmp"; \
  else echo "INSTALL_GEMINIWEB=0: skipping Gemini-Web2API"; fi

# Install Python 3.13 via uv (fast binary download, not source compilation)
RUN uv python install 3.13 --default

# Install ast-grep (AST-based code search)
RUN uv tool install --no-cache ast-grep-cli

# Install fnm (Fast Node Manager) and Node 22
ARG NODE_VERSION=22
ARG FNM_INSTALLER_SHA256="8431644b1c205ad25d4b09cfe10e0688944d1d2cd542f38d7b3b10e954db8ad9"
ENV FNM_DIR="/home/vscode/.fnm"
RUN /usr/local/lib/verified-install.sh https://fnm.vercel.app/install "${FNM_INSTALLER_SHA256}" --install-dir "$FNM_DIR" --skip-shell && \
  export PATH="$FNM_DIR:$PATH" && \
  eval "$(fnm env)" && \
  fnm install ${NODE_VERSION} && \
  fnm default ${NODE_VERSION}

# Globally-installed npm packages go to /opt/npm-global, NOT under /home/vscode.
#
# This is a disk-size fix, and a big one. When the host uid:gid does not match
# the image's vscode (here 1000:1003 vs 1000:1000), the devcontainer CLI adds a
# derived "-uid" image whose single layer is `chown -R $HOME`. A chown rewrites
# metadata on every file it touches, so that layer DUPLICATES all of them. With
# OmniRoute's 3.3 GB npm tree inside the home directory, that layer measured
# 4.11 GB - the whole install stored a second time, rebuilt on every rebuild.
# Moving the prefix out of $HOME keeps it out of the chown entirely.
#
# Declared here rather than next to the first PATH line on purpose: an ENV
# invalidates every layer below it, and up here that would mean rebuilding
# Claude Code, multica, agy and CLIProxyAPI on every touch of this block.
#
# Also survives a node version bump (fnm's per-version dir no longer holds the
# packages); the trade-off is that natively-compiled deps like better-sqlite3
# are built against one node major, so a major bump wants `devc omniroute update`.
ENV NPM_CONFIG_PREFIX="/opt/npm-global"
ENV PATH="/opt/npm-global/bin:$PATH"

# Install OmniRoute (the second "AI Gateway" - OpenAI + Anthropic + Gemini
# compatible APIs and a dashboard, all on :20128, published host-only
# 127.0.0.1:20128). Node package, so this has to come after the fnm layer.
# Empty OMNIROUTE_VERSION installs the latest at build time, like the other
# tools; set it to pin (e.g. 3.8.49). `devc upgrade` / `devc omniroute update`
# refresh it live between rebuilds.
#
# This is a big install: ~3.0 GB, of which ~620 MB is the ML runtime
# (@tensorflow/tfjs, @huggingface/transformers, @atjsh/llmlingua-2 and the
# onnxruntime-* they pull in). That stack powers exactly ONE thing - the
# LLMLingua-2 semantic-pruning compression engine - and it is installed by
# default so compression works in full out of the box.
#
# Set OMNIROUTE_PRUNE_ML=1 to strip it: LLMLingua-2 then fail-opens (selecting
# it returns the text unchanged, no error) and every other compression engine -
# RTK, Caveman, CCR, session-dedup, headroom, omniglyph, ultra - is pure JS and
# entirely unaffected. `devc omniroute ml-pack install|remove` flips it live.
#
# Note npm's own --omit=optional does NOT skip that stack here: these are
# reached as regular dependencies of the shipped bundle, so removing the
# directories is the only thing that actually works (measured, not assumed).
ARG INSTALL_OMNIROUTE=1
ARG OMNIROUTE_VERSION=""
ARG OMNIROUTE_PRUNE_ML=""
RUN if [ "${INSTALL_OMNIROUTE:-1}" = 1 ]; then \
    set -uo pipefail; \
    eval "$(fnm env)"; \
    echo "Installing OmniRoute on Node $(node --version)"; \
    node -e 'const [a,b,c]=process.versions.node.split(".").map(Number); if(!((a===22&&(b>22||(b===22&&c>=2)))||(a>=24&&a<27))) { console.error("OmniRoute needs Node >=22.22.2 <23 || >=24 <27, got "+process.versions.node); process.exit(1); }' || exit 1; \
    set -e; \
    npm install -g --no-audit --no-fund "omniroute@${OMNIROUTE_VERSION:-latest}"; \
    if [ "${OMNIROUTE_PRUNE_ML}" = "1" ]; then \
      R="$(npm root -g)/omniroute"; \
      before="$(du -sm "$R" | cut -f1)"; \
      for d in @tensorflow @huggingface @atjsh onnxruntime-node onnxruntime-web; do \
        rm -rf "$R/node_modules/$d" "$R/dist/node_modules/$d"; \
      done; \
      echo "OMNIROUTE_PRUNE_ML=1: stripped the ML stack, ${before}M -> $(du -sm "$R" | cut -f1)M"; \
    fi; \
    npm cache clean --force; \
    omniroute --version; \
  else echo "INSTALL_OMNIROUTE=0: skipping OmniRoute"; fi

# Kimi Code and the Grok CLI: two more coding-agent CLIs alongside Claude Code,
# multica and agy. Both are big single-file binaries that self-update, and both
# split cleanly into "binary" and "data", so both are installed the same way:
#
#   binary -> /opt/<tool>       reinstalled by every rebuild, and crucially NOT
#                               under /home/vscode - the devcontainer uid-remap
#                               chown layer duplicates everything in $HOME, and
#                               these two are 174 MB and 160 MB. Same reasoning
#                               as NPM_CONFIG_PREFIX above, measured the same way.
#   data   -> ~/.kimi-code, ~/.grok
#                               named volumes (see devcontainer.json), holding
#                               credentials, sessions and settings, so a rebuild
#                               keeps you logged in. Also backed up to
#                               scratchpad/<tool>/backup/ and secrets/<tool>/.
#
# Declared after the heavy layers on purpose: the PATH ENV below invalidates
# everything under it, and up top that would mean rebuilding Claude Code,
# multica, agy, CLIProxyAPI and OmniRoute every time these two move. The four
# directories are created here too, for the same reason - adding them to the
# shared mkdir/chown layer near the top would invalidate that whole stack
# (OmniRoute alone is a 3.3 GB npm install) on a change that costs nothing here.
# We are already USER vscode at this point and both /opt and /home/vscode are
# vscode-owned by that layer, so plain mkdir is enough; post_install.py's
# fix_directory_ownership covers the volumes at runtime.
ENV PATH="/opt/kimi-code/bin:/opt/grok/bin:$PATH"

# Kimi Code (Moonshot AI). Installed from the international (.ai) mirror, which
# also stamps region=global into the data dir - code.kimi.com is the
# China-mainland channel and would stamp mainland-cn. Consistent with the rest
# of this sandbox's Kimi wiring (see `devc omniroute kimi-host`).
#
# KIMI_INSTALL_DIR moves the binary; KIMI_CODE_HOME (left at its ~/.kimi-code
# default) governs the data - they are independent, which is what makes the
# split above possible. KIMI_NO_MODIFY_PATH stops the installer appending to
# ~/.zshrc; the ENV above is better, since non-interactive shells never read a
# shell rc and an agent shelling out would otherwise not find `kimi`.
#
# Empty KIMI_CODE_VERSION installs the latest at build time, like the other
# tools; set it to pin (e.g. 0.38.0). `devc upgrade` / `devc kimi update`
# refresh it live between rebuilds.
ARG INSTALL_KIMI=1
ARG KIMI_CODE_VERSION=""
ARG KIMI_INSTALLER_SHA256="cb166061b79c0aebff70732ddc781a0beeed080c4a49cd542fee315b4a83ae2a"
RUN if [ "${INSTALL_KIMI:-1}" = 1 ]; then \
    set -euo pipefail; \
    mkdir -p /opt/kimi-code /home/vscode/.kimi-code; \
    KIMI_INSTALL_DIR=/opt/kimi-code \
    KIMI_NO_MODIFY_PATH=1 \
    KIMI_VERSION="${KIMI_CODE_VERSION}" \
    /usr/local/lib/verified-install.sh https://code.kimi.ai/kimi-code/install.sh "${KIMI_INSTALLER_SHA256}"; \
    /opt/kimi-code/bin/kimi --version; \
  else echo "INSTALL_KIMI=0: skipping Kimi Code"; fi

# Grok CLI (xAI). Ships `grok` and `agent`.
#
# The installer honours GROK_BIN_DIR for the entry points but hardcodes
# $HOME/.grok/downloads for the ~160 MB payload, then symlinks the former at the
# latter. Pre-creating that leaf as a symlink into /opt is what keeps the payload
# out of $HOME while every path the tool computes still resolves. The symlink
# lives in ~/.grok, so it seeds the named volume on first use and
# scripts/grok-ctl.sh re-asserts it on every container start.
#
# The installer has no equivalent of KIMI_NO_MODIFY_PATH, but it picks the shell
# rc to edit from $SHELL and skips the whole step when that is empty - and the
# block it would write hardcodes ~/.grok/bin regardless of GROK_BIN_DIR, so it
# would put a directory that does not exist on PATH. Blank $SHELL for this one
# RUN; the ENV above is what actually makes `grok` resolvable, in every shell.
#
# Empty GROK_CLI_VERSION installs the latest stable; set it to pin (e.g. 1.0.5).
ARG INSTALL_GROK=1
ARG GROK_CLI_VERSION=""
ARG GROK_INSTALLER_SHA256="ccec6470ae378051141a8f4860b1a9d59c5b2d97950e94307bee1ab6759cd304"
RUN if [ "${INSTALL_GROK:-1}" = 1 ]; then \
    set -euo pipefail; \
    mkdir -p /opt/grok/bin /opt/grok/downloads /home/vscode/.grok; \
    ln -sfn /opt/grok/downloads /home/vscode/.grok/downloads; \
    SHELL= GROK_BIN_DIR=/opt/grok/bin \
    /usr/local/lib/verified-install.sh https://x.ai/cli/install.sh "${GROK_INSTALLER_SHA256}" ${GROK_CLI_VERSION:+"$GROK_CLI_VERSION"}; \
    /opt/grok/bin/grok --version; \
  else echo "INSTALL_GROK=0: skipping Grok CLI"; fi

# Install the Kiro CLI (AWS's Kiro coding agent, `kiro-cli` / `kiro-cli-chat`).
# The installer hardcodes its two destinations - ~/.local/bin or
# /usr/local/bin (Q_INSTALL_GLOBAL) - with no KIRO_INSTALL_DIR equivalent,
# so the 273 MB binary goes to /usr/local/bin: already on PATH for every
# shell (no ENV change, which would invalidate the layers above), and
# crucially NOT under /home/vscode, where the uid-remap chown layer would
# duplicate it - same reasoning as kimi/grok's /opt split.
#
# Data lives in TWO places, both pre-created here so their named volumes
# (see devcontainer.json) inherit vscode ownership on first use, and both
# named volumes so a rebuild keeps you logged in:
#   ~/.kiro                    settings, device registration
#   ~/.local/share/kiro-cli     XDG data: data.sqlite3, the secret-store DB
#                              that carries the Builder ID / device-flow and
#                              API-key tokens (also backed up to
#                              scratchpad/kiro/backup/ and secrets/kiro/)
#
# Q_INSTALL_GLOBAL needs root for /usr/local/bin - same USER root pattern as
# the OpenVPN layer below. KIRO_CLI_SKIP_SETUP is passed through to the
# archive's own install.sh, which would otherwise run first-run setup.
#
# Empty KIRO_CLI_VERSION installs the latest stable; set it to pin (e.g.
# 3.8.2). `devc upgrade` / `devc kiro update` refresh it live between rebuilds.
ARG INSTALL_KIRO=1
ARG KIRO_CLI_VERSION=""
ARG KIRO_INSTALLER_SHA256="a8bce4c6b740deb61009e3ad10995ec3027a51e6345025f1a2e5048ffdbf4b84"
USER root
RUN if [ "${INSTALL_KIRO:-1}" = 1 ]; then \
    set -euo pipefail; \
    mkdir -p /home/vscode/.kiro /home/vscode/.local/share/kiro-cli; \
    chown vscode:vscode /home/vscode/.kiro /home/vscode/.local/share/kiro-cli; \
    Q_INSTALL_GLOBAL=1 \
    /usr/local/lib/verified-install.sh https://cli.kiro.dev/install "${KIRO_INSTALLER_SHA256}" --no-modify-path --force ${KIRO_CLI_VERSION:+--version "$KIRO_CLI_VERSION"}; \
    kiro-cli --version; \
  else echo "INSTALL_KIRO=0: skipping Kiro CLI"; fi
USER vscode

# Mistral Vibe CLI (`vibe` + `vibe-acp`): Mistral's agent CLI for the Devstral
# model family. It is a uv-managed Python tool, so everything uv owns is
# redirected into /opt/vibe (UV_TOOL_DIR / UV_PYTHON_INSTALL_DIR) with only the
# entry-point shims in /usr/local/bin - outside $HOME, where the uid-remap
# chown layer would duplicate the tool + its downloaded CPython, and already
# on PATH with no ENV change.
#
# Auth is an API key: pasted into the setup wizard or taken from
# MISTRAL_API_KEY, stored in ~/.vibe/.env when no OS keyring exists. The
# container has no keyring, so that file IS the login - named volume plus
# scratchpad/secrets backup, same as every other agent CLI here.
#
# Empty VIBE_VERSION installs the latest; set it to pin (e.g. 1.0.0).
# Runs as root: the shims land in /usr/local/bin and /opt/vibe is chowned
# back to vscode afterwards (same USER-root pattern as the Kiro block).
ARG INSTALL_VIBE=1
ARG VIBE_VERSION=""
USER root
RUN if [ "${INSTALL_VIBE:-1}" = 1 ]; then \
    set -euo pipefail; \
    spec="mistral-vibe"; \
    [ -n "${VIBE_VERSION}" ] && spec="mistral-vibe==${VIBE_VERSION}"; \
    mkdir -p /opt/vibe /home/vscode/.vibe; \
    UV_TOOL_DIR=/opt/vibe/tools \
    UV_PYTHON_INSTALL_DIR=/opt/vibe/python \
    UV_TOOL_BIN_DIR=/usr/local/bin \
    uv tool install --no-cache --python 3.14 "$spec"; \
    chown -R vscode:vscode /opt/vibe /home/vscode/.vibe; \
    vibe --version; \
  else echo "INSTALL_VIBE=0: skipping Mistral Vibe CLI"; fi

# Cursor CLI (`agent`, legacy name `cursor-agent`). Cursor's installer
# hardcodes $HOME/.local/share/cursor-agent/versions for its ~1.6 GB payload
# and ~/.local/bin for the entry points, so it runs with HOME=/opt/cursor at
# build time: the payload stays out of the chowned $HOME (which would
# duplicate it on every rebuild), and the entry points are re-linked into
# /usr/local/bin - already on PATH, no ENV change. At runtime the binary
# self-updates into the real $HOME and keeps auth in ~/.cursor (named volume
# + backup seams, like every other agent CLI).
#
# The installer only ever ships the latest dated lab build - there is no
# version pin - so INSTALL_CURSOR is the only switch.
ARG INSTALL_CURSOR=1
ARG CURSOR_INSTALLER_SHA256="f7e14ef42a9979a2b78dcbcc851b3687590fb098f2f47db353587bc2ea5eaf47"
USER root
RUN if [ "${INSTALL_CURSOR:-1}" = 1 ]; then \
    set -euo pipefail; \
    mkdir -p /opt/cursor; \
    HOME=/opt/cursor /usr/local/lib/verified-install.sh https://cursor.com/install "${CURSOR_INSTALLER_SHA256}" >/dev/null; \
    ver_dir="$(echo /opt/cursor/.local/share/cursor-agent/versions/*)"; \
    ln -sfn "$ver_dir/cursor-agent" /usr/local/bin/agent; \
    ln -sfn "$ver_dir/cursor-agent" /usr/local/bin/cursor-agent; \
    agent --version; \
  else echo "INSTALL_CURSOR=0: skipping Cursor CLI"; fi
USER vscode

# Qoder CLI and IDE are independent opt-ins (tools.env defaults to 0).
# Official packages verified by the shared installer; never launch GUI in build.
ARG INSTALL_QODER_CLI=1
ARG QODER_CLI_VERSION="1.1.111"
ARG INSTALL_QODER_IDE=1
ARG QODER_IDE_VERSION="1.44.1"
COPY scripts/install-qoder.sh /usr/local/lib/install-qoder.sh
USER root
RUN if [ "${INSTALL_QODER_CLI:-1}" = 1 ]; then \
    apt-get update && apt-get install -y --no-install-recommends file binutils jq && \
    bash /usr/local/lib/install-qoder.sh cli && \
    mkdir -p /home/vscode/.config/qoder-cli && \
    chown vscode:vscode /home/vscode/.config/qoder-cli && \
    apt-get clean && rm -rf /var/lib/apt/lists/*; \
  else echo "INSTALL_QODER_CLI=0: skipping Qoder CLI"; fi
RUN if [ "${INSTALL_QODER_IDE:-1}" = 1 ]; then \
    apt-get update && apt-get install -y --no-install-recommends \
      file binutils jq libgtk-3-0t64 libnss3 libasound2t64 libgbm1 libxss1 libnotify4 \
      libxrandr2 libatk1.0-0t64 libatk-bridge2.0-0t64 libcups2t64 libdrm2 libxkbcommon0 && \
    bash /usr/local/lib/install-qoder.sh ide && \
    mkdir -p /home/vscode/.config/Qoder /home/vscode/.qoder && \
    chown vscode:vscode /home/vscode/.config/Qoder /home/vscode/.qoder && \
    apt-get clean && rm -rf /var/lib/apt/lists/*; \
  else echo "INSTALL_QODER_IDE=0: skipping Qoder IDE"; fi
USER vscode

# T3 Code (pingdotgg/t3code) - the open-source control plane for coding
# agents (Electron desktop app + bundled server on 127.0.0.1:3773). The
# official .deb from GitHub releases is unpacked to /opt/t3-code (the .deb
# installs to "T3 Code (Beta)"; the hicolor icon is copied next to the
# binary for the tint2/Openbox dock). Never launched during build (ELF
# header check only). T3_CODE_VERSION pins the release; `devc t3-code
# update` re-runs this exact flow live. INSTALL_T3_CODE is the only switch
# (profile: coder). State: ~/.config/t3code-v2 (Electron profile, observed)
# and ~/.t3 (bundled server userdata + per-thread worktrees).
ARG INSTALL_T3_CODE=1
ARG T3_CODE_VERSION="0.1.16"
USER root
RUN if [ "${INSTALL_T3_CODE:-1}" = 1 ]; then \
    set -euo pipefail; \
    case "$(uname -m)" in \
      x86_64)  artifact="T3-Code-${T3_CODE_VERSION}-amd64.deb"; sha256="fc49ad36be5d7d101bf8ef78ef0bb34ac64593d3222f21379a828e0f43a278ba" ;; \
      aarch64) artifact="T3-Code-${T3_CODE_VERSION}-arm64.deb"; sha256="8d07e211d4c777689455994c23e0ec146b27d56ab443ed2c314d9d7436922492" ;; \
      *) echo "T3 Code: unsupported arch $(uname -m)" >&2; exit 1 ;; \
    esac; \
    DEBIAN_FRONTEND=noninteractive apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      file binutils libgtk-3-0t64 libnss3 libasound2t64 libgbm1 libxss1 libnotify4 \
      libxrandr2 libatk1.0-0t64 libatk-bridge2.0-0t64 libcups2t64 libdrm2 libxkbcommon0 \
      && apt-get clean && rm -rf /var/lib/apt/lists/*; \
    tmp="$(mktemp -d)"; \
    curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 \
      "https://github.com/pingdotgg/t3code/releases/download/v${T3_CODE_VERSION}/${artifact}" -o "$tmp/t3.deb"; \
    printf '%s  %s\n' "$sha256" "$tmp/t3.deb" | sha256sum -c -; \
    dpkg-deb -x "$tmp/t3.deb" "$tmp/deb"; \
    rm -rf /opt/t3-code && mv "$tmp/deb/opt/T3 Code (Beta)" /opt/t3-code; \
    cp "$tmp/deb/usr/share/icons/hicolor/256x256/apps/t3code.png" /opt/t3-code/t3code.png; \
    printf '{"version":"%s"}\n' "$T3_CODE_VERSION" > /opt/t3-code/version.json; \
    rm -rf "$tmp"; \
    chmod 0755 /opt/t3-code/t3code; \
    ln -sfn /opt/t3-code/t3code /usr/local/bin/t3-code; \
    mkdir -p /home/vscode/.config/t3code-v2 /home/vscode/.t3 && \
    chown vscode:vscode /home/vscode/.config/t3code-v2 /home/vscode/.t3; \
    file /opt/t3-code/t3code | grep -q 'ELF 64-bit'; \
    readelf -h /opt/t3-code/t3code >/dev/null; \
  else echo "INSTALL_T3_CODE=0: skipping T3 Code"; fi
USER vscode

# Trae IDE (TraeCode, ByteDance's VS Code fork) - the INTERNATIONAL desktop
# build from trae.ai. There is no international CLI: the `traecli` binary the
# public CDN serves is the mainland (trae.cn) one, whose login is
# enterprise-only (console.enterprise.trae.cn), so for a personal trae.ai
# account the desktop app is the only supported client. It runs inside the
# container on the virtual display (Xvfb :99, scripts/display-ctl.sh): a
# human drives it through noVNC via `gcage display url` and signs
# in with the personal trae.ai account there; automation talks to its
# Chromium DevTools Protocol on 127.0.0.1:9335 (--remote-debugging-port,
# loopback only).
#
# The ~557 MB tarball is fetched from Trae's release CDN (the trae-ai-sg
# bucket = Singapore realm = international), sha256-verified per arch, and
# unpacked to /opt/trae-ide - outside $HOME, where the uid-remap chown layer
# would duplicate it - with only a symlink in /usr/local/bin (already on
# PATH, no ENV change). State/auth live in ~/.config/Trae (XDG config, the
# Electron profile with the login) and ~/.trae (rules/MCP/skills), both named
# volumes with the usual backup seams.
#
# TRAE_IDE_VERSION pins the build (AUR trae-sg tracks this bucket);
# TRAE_IDE_CDN overrides the release root. `devc trae-ide update` re-runs
# this exact flow live. INSTALL_TRAE_IDE is the only switch.
ARG INSTALL_TRAE_IDE=1
ARG TRAE_IDE_VERSION="2.3.106769"
ARG TRAE_IDE_CDN="https://lf-cdn.trae.ai/obj/trae-ai-sg/pkg/app/releases/stable"
USER root
RUN if [ "${INSTALL_TRAE_IDE:-1}" = 1 ]; then \
    set -euo pipefail; \
    case "$(uname -m)" in \
      x86_64)  artifact="TRAE-linux-x64.tar.gz";   sha256="cf4564fb57b9dfe7c660e4d8bfc0c2a50aaa0f1b6fef4c7a383efbe43001b5e1" ;; \
      aarch64) artifact="TRAE-linux-arm64.tar.gz"; sha256="8e41067aff5808aaab6a3d236bf9af3deafdf13ef5939640e267e03402c0c1eb" ;; \
      *) echo "Trae IDE: unsupported arch $(uname -m)" >&2; exit 1 ;; \
    esac; \
    DEBIAN_FRONTEND=noninteractive apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      libgtk-3-0t64 libnss3 libasound2t64 libgbm1 libxss1 libnotify4 \
      libxrandr2 libatk1.0-0t64 libatk-bridge2.0-0t64 libcups2t64 libdrm2 libxkbcommon0 \
      && apt-get clean && rm -rf /var/lib/apt/lists/*; \
    tmp="$(mktemp -d)"; \
    curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 "${TRAE_IDE_CDN}/${TRAE_IDE_VERSION}/linux/${artifact}" -o "$tmp/trae.tar.gz"; \
    printf '%s  %s\n' "$sha256" "$tmp/trae.tar.gz" | sha256sum -c -; \
    mkdir -p /opt/trae-ide; \
    tar -xzf "$tmp/trae.tar.gz" -C /opt/trae-ide; \
    rm -rf "$tmp"; \
    chmod 0755 /opt/trae-ide/trae; \
    ln -sfn /opt/trae-ide/trae /usr/local/bin/trae-ide; \
    mkdir -p /home/vscode/.config/Trae /home/vscode/.trae; \
    chown -R vscode:vscode /home/vscode/.config/Trae /home/vscode/.trae; \
    test -x /opt/trae-ide/trae && \
    [ "$(head -c 4 /opt/trae-ide/trae | od -An -tx1 | tr -d ' \n')" = "7f454c46" ] \
      || { echo "Trae IDE: /opt/trae-ide/trae is not an executable ELF" >&2; exit 1; }; \
  else echo "INSTALL_TRAE_IDE=0: skipping Trae IDE"; fi
USER vscode

# OpenWork (different-ai/openwork, https://openworklabs.com) - open-source
# Claude Cowork alternative powered by OpenCode (Electron desktop app +
# embedded in-process openwork-server + bundled opencode/opencode2 sidecars).
# Runs inside the container on the virtual display (Xvfb :99,
# scripts/display-ctl.sh): a human drives it through noVNC at
# tokenized link from `gcage display url`; automation talks
# to its Chromium DevTools Protocol on 127.0.0.1:9336 (loopback only).
#
# The ~404 MB tarball is fetched from different-ai/openwork's GitHub releases,
# sha256-verified per arch, and unpacked to /opt/openwork - outside $HOME,
# where the uid-remap chown layer would duplicate it - with symlinks in
# /usr/local/bin/openwork and /usr/local/bin/opencode. /etc/openwork/policies.json
# sets OpenWorkUpdateMode=managed so the built-in updater defers to
# `devc openwork update`, and resources/openwork-sentry.json is zeroed out.
#
# State/auth live in ~/.config/com.differentai.openwork (Electron userData),
# ~/.config/openwork (server.json, runtime.sqlite, env.json, bootstrap),
# ~/.openwork, ~/.config/opencode and ~/.local/share/opencode, all named
# volumes with the usual backup seams.
ARG INSTALL_OPENWORK=1
ARG OPENWORK_VERSION="0.18.76"
ARG OPENWORK_RELEASE_BASE="https://github.com/different-ai/openwork/releases/download"
USER root
RUN if [ "${INSTALL_OPENWORK:-1}" = 1 ]; then \
    set -euo pipefail; \
    case "$(uname -m)" in \
      x86_64)  artifact="openwork-linux-x64-${OPENWORK_VERSION}.tar.gz";   sha256="7a564513d89fe92f83a57d8ae7da9b8028aaf0cbf950e22d54a0a3a294fae281" ;; \
      aarch64) artifact="openwork-linux-arm64-${OPENWORK_VERSION}.tar.gz"; sha256="7895c51c31fcc9146b3bd9b511f1a4daec4c3cb344aa1f2223a08dfb2894a100" ;; \
      *) echo "OpenWork: unsupported arch $(uname -m)" >&2; exit 1 ;; \
    esac; \
    DEBIAN_FRONTEND=noninteractive apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      libgtk-3-0t64 libnss3 libasound2t64 libgbm1 libxss1 libnotify4 \
      libxrandr2 libatk1.0-0t64 libatk-bridge2.0-0t64 libcups2t64 libdrm2 libxkbcommon0 \
      && apt-get clean && rm -rf /var/lib/apt/lists/*; \
    tmp="$(mktemp -d)"; \
    curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 "${OPENWORK_RELEASE_BASE}/v${OPENWORK_VERSION}/${artifact}" -o "$tmp/openwork.tar.gz"; \
    printf '%s  %s\n' "$sha256" "$tmp/openwork.tar.gz" | sha256sum -c -; \
    mkdir -p /opt/openwork; \
    tar -xzf "$tmp/openwork.tar.gz" -C /opt/openwork --strip-components=1; \
    rm -rf "$tmp"; \
    chmod 0755 /opt/openwork/openwork /opt/openwork/resources/sidecars/opencode /opt/openwork/resources/sidecars/opencode2; \
    printf '{\n  "dsn": null,\n  "tracesSampleRate": 0\n}\n' > /opt/openwork/resources/openwork-sentry.json; \
    mkdir -p /etc/openwork && chmod 0755 /etc/openwork; \
    printf '{\n  "OpenWorkUpdateMode": "managed"\n}\n' > /etc/openwork/policies.json; \
    chmod 0644 /etc/openwork/policies.json; \
    ln -sfn /opt/openwork/openwork /usr/local/bin/openwork; \
    ln -sfn /opt/openwork/resources/sidecars/opencode /usr/local/bin/opencode; \
    mkdir -p /home/vscode/.config/com.differentai.openwork /home/vscode/.config/openwork /home/vscode/.openwork /home/vscode/.config/opencode /home/vscode/.local/share/opencode; \
    chown -R vscode:vscode /home/vscode/.config/com.differentai.openwork /home/vscode/.config/openwork /home/vscode/.openwork /home/vscode/.config/opencode /home/vscode/.local/share/opencode; \
    test -x /opt/openwork/openwork && \
    [ "$(head -c 4 /opt/openwork/openwork | od -An -tx1 | tr -d ' \n')" = "7f454c46" ] && \
    test -x /opt/openwork/resources/sidecars/opencode && \
    [ "$(head -c 4 /opt/openwork/resources/sidecars/opencode | od -An -tx1 | tr -d ' \n')" = "7f454c46" ] \
      || { echo "OpenWork: /opt/openwork/openwork or bundled opencode is not an executable ELF" >&2; exit 1; }; \
  else echo "INSTALL_OPENWORK=0: skipping OpenWork"; fi
USER vscode

# Strix (usestrix/strix, `pip install strix-agent` / `uv tool install
# strix-agent`): open-source AI pentesting agent. A uv-managed Python tool,
# so everything uv owns is redirected into /opt/strix with only the entry
# point in /usr/local/bin - outside $HOME, where the uid-remap chown layer
# would duplicate the ~360 MB tool. Config/auth live in ~/.strix
# (cli-config.json + ChatGPT OAuth), a named volume with the usual backup
# seams. Auth is either LLM_API_KEY + STRIX_LLM (any litellm provider) or
# `strix auth login chatgpt` (subscription OAuth). Scans run in a Docker
# sandbox (ghcr.io/usestrix/sandbox); the container has a Docker socket.
# Empty STRIX_VERSION installs the latest; set it to pin (e.g. 1.8.0).
ARG INSTALL_STRIX=1
ARG STRIX_VERSION=""
USER root
RUN if [ "${INSTALL_STRIX:-1}" = 1 ]; then \
    set -euo pipefail; \
    spec="strix-agent"; \
    [ -n "${STRIX_VERSION}" ] && spec="strix-agent==${STRIX_VERSION}"; \
    mkdir -p /opt/strix /home/vscode/.strix; \
    UV_TOOL_DIR=/opt/strix/tools \
    UV_PYTHON_INSTALL_DIR=/opt/strix/python \
    UV_TOOL_BIN_DIR=/usr/local/bin \
    uv tool install --no-cache --python 3.14 "$spec"; \
    chown -R vscode:vscode /opt/strix /home/vscode/.strix; \
    strix --version; \
  else echo "INSTALL_STRIX=0: skipping Strix"; fi

# Decepticon (BitterSecurity/Decepticon, https://decepticon.red): autonomous
# red-team agent. The official one-line installer downloads a checksum-verified
# Go binary (linux amd64/arm64) plus the docker-compose stack into
# DECEPTICON_HOME and links the launcher into $HOME/.local/bin. At image build
# there is no Docker, so SKIP_PULL=true skips the image pull and HOME is
# redirected to /opt/decepticon - the binary, compose files and configs stay
# out of the chowned $HOME, and the launcher is re-linked into /usr/local/bin
# (already on PATH). Runtime config/auth is ~/.decepticon/.env (written by
# `decepticon onboard`), a named volume with the usual backup seams; sandbox
# images are pulled on first use at runtime. DECEPTICON_VERSION pins the
# release (empty = latest channel); CHANNEL=stable also works.
#
# The installer's preflight refuses to run without a working container
# runtime ("Error: no container runtime found") - SKIP_PULL only covers the
# image pull, not that check. A `docker build` sandbox has no daemon, so a
# stub `docker` on PATH answers the preflight calls (`docker info`,
# `docker compose version`); it is deleted right after the install so the
# real docker CLI (mounted at runtime via the host socket) is never shadowed.
ARG INSTALL_DECEPTION=1
ARG DECEPTICON_VERSION=""
ARG DECEPTICON_INSTALLER_SHA256="3c504628abe544fa4cb7ad16b20dda9511cd7d70637fe1ad28cbbbe4c87908f1"
USER root
RUN if [ "${INSTALL_DECEPTION:-1}" = 1 ]; then \
    set -euo pipefail; \
    mkdir -p /opt/decepticon /home/vscode/.decepticon; \
    printf '#!/bin/sh\n# Build-time stub: satisfies the Decepticon installer preflight\n# (docker info / docker compose version). Removed after install.\nexit 0\n' > /usr/local/bin/docker; \
    chmod +x /usr/local/bin/docker; \
    ver_env=""; [ -n "$DECEPTICON_VERSION" ] && ver_env="VERSION=$DECEPTICON_VERSION"; \
    env HOME=/opt/decepticon DECEPTICON_HOME=/opt/decepticon/.decepticon SKIP_PULL=true \
      $ver_env \
      /usr/local/lib/verified-install.sh https://decepticon.red/install "${DECEPTICON_INSTALLER_SHA256}" >/dev/null; \
    rm -f /usr/local/bin/docker; \
    ln -sfn /opt/decepticon/.local/bin/decepticon /usr/local/bin/decepticon; \
    chown -R vscode:vscode /opt/decepticon /home/vscode/.decepticon; \
    decepticon --version; \
  else echo "INSTALL_DECEPTION=0: skipping Decepticon"; fi
USER vscode

# OpenHack (openhackai/OpenHack, AGPL-3.0): AI source scanner + pentest harness
# with a web dashboard. Like Strix and Decepticon the real binary does NOT live
# in this image: it is a checksum-pinned release (scripts/security-tools/
# openhack.json) run in the operator container gcage-sec-openhack, because its
# pentests need a Docker daemon this container deliberately does not have. This
# layer only ships a stub on PATH that points at `gcage openhack`.
ARG INSTALL_OPENHACK=1
USER root
RUN if [ "${INSTALL_OPENHACK:-1}" = 1 ]; then \
    set -euo pipefail; \
    printf '%s\n' '#!/bin/sh' \
      'echo "[gcage] OpenHack runs in an operator container on the host (Docker is not mounted here)."' \
      'echo "        From your HOST terminal: gcage openhack provision --confirm   (first time)"' \
      'echo "                                 gcage openhack url                   (dashboard)"' \
      'echo "        Status from in here:     /workspace/scripts/openhack-ctl.sh status"' \
      'exit 1' > /usr/local/bin/openhack; \
    chmod 0755 /usr/local/bin/openhack; \
  else echo "INSTALL_OPENHACK=0: skipping OpenHack"; fi
USER vscode

# OpenVPN, for the RiseupVPN egress tunnel (scripts/vpn-ctl.sh).
#
# Deliberately NOT added to the big apt-get layer at the top of this file.
# That layer sits above Claude Code, multica, agy, CLIProxyAPI and OmniRoute,
# so appending one package to it would invalidate all of them - including
# OmniRoute's 3.3 GB npm install - and rebuild the whole image for the sake of
# a ~2 MB package. Same reasoning as NPM_CONFIG_PREFIX and the kimi/grok PATH
# ENV above: cheap things go at the bottom, where the cache survives.
#
# The temporary USER root is what lets apt run here; every layer after this is
# back to vscode. The client itself needs no setuid help - vscode has
# passwordless sudo, and vpn-ctl.sh runs openvpn through it so the tunnel is
# owned by uid 0 (which is also what keeps it out of sentinel's redirect).
#
# No tun device is created here - that is a runtime device mapping, see
# "--device=/dev/net/tun" in devcontainer.json.
USER root
RUN DEBIAN_FRONTEND=noninteractive apt-get update && \
  DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  openvpn \
  tigervnc-standalone-server \
  tigervnc-tools \
  xvfb \
  openbox \
  x11vnc \
  novnc \
  websockify \
  xdotool \
  wmctrl \
  feh \
  pcmanfm \
  xfce4-terminal \
  adwaita-icon-theme \
  hicolor-icon-theme \
  x11-xserver-utils \
  x11-utils \
  xauth \
  xdg-utils \
  desktop-file-utils \
  tint2 \
  autocutsel \
  xclip \
  xterm \
  dbus-x11 \
  at-spi2-core \
  gir1.2-atspi-2.0 \
  python3-gi \
  libsecret-1-0 \
  gnome-keyring \
  fonts-dejavu-core \
  fontconfig \
  libgtk-3-0t64 \
  libasound2t64 \
  libx11-xcb1 \
  libxcomposite1 \
  libxdamage1 \
  libxfixes3 \
  libxrandr2 \
  libxtst6 \
  ffmpeg \
  && ln -sfn /usr/share/novnc/vnc.html /usr/share/novnc/index.html \
  && apt-get clean && rm -rf /var/lib/apt/lists/*
USER vscode

# Install Glasstap (pure-Rust single-binary L7 inspector, policy guard,
# Match & Replace proxy, sharkd PCAP explorer, /mcp server, and offline Web UI on :8090).
# Vendored under .devcontainer/sentinel/bin/ so devcontainer builds stay fully
# self-contained and require no Rust toolchain on developer machines.
ARG INSTALL_SENTINEL=1
USER root
COPY .devcontainer/sentinel/bin/ /tmp/glasstap-bin/
RUN if [ "${INSTALL_SENTINEL:-1}" = 1 ]; then \
    set -euo pipefail; \
    ARCH="$(dpkg --print-architecture)"; \
    BIN="/tmp/glasstap-bin/glasstap-linux-${ARCH}"; \
    if [ -f "$BIN" ]; then \
      [ -f "${BIN}.sha256" ] || { echo "ERROR: missing ${BIN}.sha256" >&2; exit 1; }; \
      (cd /tmp/glasstap-bin && sha256sum -c "$(basename "${BIN}.sha256")"); \
      install -D -m 0755 "$BIN" /usr/local/bin/glasstap; \
      ln -sfn /usr/local/bin/glasstap /usr/local/bin/gtap; \
      ln -sfn /usr/local/bin/glasstap /usr/local/bin/glassgate; \
      ln -sfn /usr/local/bin/glasstap /usr/local/bin/ggate; \
      /usr/local/bin/glasstap --no-banner version; \
    else \
      echo "WARN: no vendored glasstap binary for arch ${ARCH} at ${BIN}"; \
    fi; \
  else echo "INSTALL_SENTINEL=0: skipping Glasstap"; fi && \
  rm -rf /tmp/glasstap-bin
USER vscode

# Install Oh My Zsh
# renovate: datasource=github-releases depName=deluan/zsh-in-docker
ARG ZSH_IN_DOCKER_VERSION=1.2.1
ARG ZSH_IN_DOCKER_INSTALLER_SHA256="0cf15b6f9c63a8103eb33bad87dc4b43fed0e0ad5884dff90f943ee1e868796e"
RUN /usr/local/lib/verified-install.sh --shell sh \
  "https://github.com/deluan/zsh-in-docker/releases/download/v${ZSH_IN_DOCKER_VERSION}/zsh-in-docker.sh" \
  "${ZSH_IN_DOCKER_INSTALLER_SHA256}" \
  -p git \
  -x

# Copy zsh configuration
COPY --chown=vscode:vscode .devcontainer/.zshrc /home/vscode/.zshrc.custom

# Append custom zshrc to the main one
RUN echo 'source ~/.zshrc.custom' >> /home/vscode/.zshrc

# Non-SUID pkexec(1) compatibility shim for headless containers without systemd/polkitd.
# Bridges tools that hardcode `pkexec` (e.g. REA/Hopper, GUI installers) to passwordless
# sudo and runs `apt-get update` first when APT lists are empty. Using dpkg-divert keeps
# /usr/bin/pkexec pointing at the shim even if a package later installs real polkit pkexec.
USER root
COPY .devcontainer/bin/pkexec-shim.sh /usr/local/bin/pkexec
RUN chmod 0755 /usr/local/bin/pkexec && \
  if [ ! -L /usr/bin/pkexec ] || [ "$(readlink /usr/bin/pkexec)" != "/usr/local/bin/pkexec" ]; then \
    dpkg-divert --local --rename --add /usr/bin/pkexec; \
    ln -sfn /usr/local/bin/pkexec /usr/bin/pkexec; \
  fi
USER vscode

# REA (rea-agents): opt-in reverse-engineering MCP/CLI (profile: security).
# Installs globally into /opt/npm-global (outside $HOME so uid-remap chown never
# duplicates it), adds the pinned pwntools venv at /opt/rea-pwntools, installs
# Kuna static musl (dual-arch amd64/arm64, SHA-256 verified, Apache-2.0 LICENSE
# and NOTICE preserved under /opt/kuna/), and on amd64 installs Hopper demo
# (~70 MB) via the pkexec shim above. Ghidra+JDK 25 and JADX stay on-demand
# (`gcage rea provider-install ghidra|jadx`).
# Note: REA_PWNTOOLS_PYTHON is an env var (not a persistable `rea config` key);
# exporting it here lets shells and `rea setup` propagate it into MCP server envs.
ARG INSTALL_REA=0
ARG REA_VERSION=""
ARG KUNA_VERSION=""
ENV REA_PWNTOOLS_PYTHON="/opt/rea-pwntools/bin/python"
RUN if [ "${INSTALL_REA:-0}" = 1 ]; then \
    set -euo pipefail; \
    eval "$(fnm env)"; \
    npm install -g --no-audit --no-fund "rea-agents@${REA_VERSION:-latest}"; \
    npm cache clean --force; \
    sudo -n mkdir -p /opt/rea-pwntools && sudo -n chown -R vscode:vscode /opt/rea-pwntools; \
    uv venv --python 3.13 /opt/rea-pwntools; \
    uv pip install --no-cache --python /opt/rea-pwntools/bin/python \
      "pwntools==4.15.0" "pyelftools==0.33" "unicorn==2.1.2"; \
    /opt/rea-pwntools/bin/python -c "import pwnlib, elftools, unicorn"; \
    sudo -n sh -c 'printf "export REA_PWNTOOLS_PYTHON=/opt/rea-pwntools/bin/python\n" > /etc/profile.d/rea-pwntools.sh && chmod 0644 /etc/profile.d/rea-pwntools.sh'; \
    ARCH="$(dpkg --print-architecture)"; \
    case "$ARCH" in \
      amd64) K_ARCH="x86_64" ;; \
      arm64) K_ARCH="arm64" ;; \
      *) K_ARCH="" ;; \
    esac; \
    if [ -n "$K_ARCH" ]; then \
      K_API="https://api.github.com/repos/Noelo-Lab/kuna/releases/latest"; \
      if [ -n "$KUNA_VERSION" ]; then K_API="https://api.github.com/repos/Noelo-Lab/kuna/releases/tags/v${KUNA_VERSION#v}"; fi; \
      K_META="$(curl --proto '=https' --tlsv1.2 -fsSL --retry 3 -H 'Accept: application/vnd.github+json' "$K_API")"; \
      K_LINE="$(python3 -c 'import json,sys; s=f"-linux-{sys.argv[1]}-musl.tar.gz"; d=json.load(sys.stdin); print(*next((a["browser_download_url"], (a.get("digest") or "").removeprefix("sha256:")) for a in d.get("assets",[]) if a.get("name","").endswith(s)))' "$K_ARCH" <<<"$K_META")"; \
      read -r K_URL K_SHA <<<"$K_LINE"; \
      if [ -n "$K_SHA" ]; then \
        mkdir -p /tmp/kuna-unpack && \
        curl --proto '=https' --tlsv1.2 -fsSL --retry 3 -L "$K_URL" -o /tmp/kuna.tar.gz && \
        echo "${K_SHA}  /tmp/kuna.tar.gz" | sha256sum -c - && \
        tar -xzf /tmp/kuna.tar.gz -C /tmp/kuna-unpack && \
        K_SRC="$(dirname "$(find /tmp/kuna-unpack -maxdepth 2 -type f -name kuna | head -n 1)")" && \
        sudo -n mkdir -p /opt/kuna && \
        sudo -n install -m 0755 "$K_SRC/kuna" /opt/kuna/kuna && \
        ([ ! -f "$K_SRC/LICENSE" ] || sudo -n install -m 0644 "$K_SRC/LICENSE" /opt/kuna/LICENSE) && \
        ([ ! -f "$K_SRC/NOTICE" ] || sudo -n install -m 0644 "$K_SRC/NOTICE" /opt/kuna/NOTICE) && \
        sudo -n ln -sfn /opt/kuna/kuna /usr/local/bin/kuna && \
        rm -rf /tmp/kuna.tar.gz /tmp/kuna-unpack && \
        rea config --set "REA_KUNA_COMMAND=/opt/kuna/kuna" && \
        /opt/kuna/kuna --version | head -n 1; \
      else echo "WARN: Kuna release missing sha256 digest; skipping"; fi; \
    fi; \
    if [ "$ARCH" = "amd64" ]; then \
      REA_PWNTOOLS_PYTHON=/opt/rea-pwntools/bin/python rea setup --yes --install-hopper --all-detected || echo "WARN: Hopper setup skipped/failed"; \
    else \
      echo "INFO: Hopper .deb is amd64-only (arch=${ARCH}); use 'gcage rea provider-install ghidra' or Kuna"; \
    fi; \
    rea --version; \
  else echo "INSTALL_REA=0: skipping REA"; fi

# Install gflow-cli (Google Flow MCP & OpenAI-compatible image gateway on :8008+).
# Camoufox in the container is Firefox/Gecko (Marionette) and cannot be used by
# gflow-cli, which requires Chromium. On amd64 we install real google-chrome-stable
# at /opt/google/chrome/chrome (unpinned, matching upstream docker/Dockerfile);
# on arm64 we fall back to Playwright's bundled Chromium. ARG GFLOW_VERSION sits
# AFTER the Chrome apt layer so gflow-cli version bumps keep Chrome cached.
ARG INSTALL_GFLOW=1
RUN if [ "${INSTALL_GFLOW:-1}" = 1 ]; then \
    set -euo pipefail; \
    ARCH="$(dpkg --print-architecture)"; \
    if [ "$ARCH" = "amd64" ]; then \
      curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-all-errors --retry-delay 2 https://dl.google.com/linux/linux_signing_key.pub \
        | sudo -n gpg --dearmor --yes -o /usr/share/keyrings/google-chrome.gpg && \
      echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google-chrome.gpg] https://dl.google.com/linux/chrome/deb/ stable main" \
        | sudo -n tee /etc/apt/sources.list.d/google-chrome.list >/dev/null && \
      sudo -n apt-get update && \
      sudo -n DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends google-chrome-stable && \
      sudo -n apt-get clean && \
      sudo -n rm -rf /var/lib/apt/lists/*; \
    else \
      echo "INFO: google-chrome-stable is amd64-only (arch=${ARCH}); will install Playwright Chromium fallback"; \
    fi; \
  else echo "INSTALL_GFLOW=0: skipping gflow Chrome layer"; fi

ARG GFLOW_VERSION="0.124.0"
RUN if [ "${INSTALL_GFLOW:-1}" = 1 ]; then \
    set -euo pipefail; \
    ARCH="$(dpkg --print-architecture)"; \
    sudo -n mkdir -p /opt/gflow && sudo -n chown vscode:vscode /opt/gflow; \
    uv venv --python 3.13 /opt/gflow; \
    uv pip install --no-cache --python /opt/gflow/bin/python "gflow-cli[chain,tts]==${GFLOW_VERSION}"; \
    if [ "$ARCH" != "amd64" ]; then \
      /opt/gflow/bin/playwright install chromium && \
      (sudo -n /opt/gflow/bin/playwright install-deps chromium || true); \
    fi; \
    sudo -n ln -sfn /opt/gflow/bin/gflow /usr/local/bin/gflow; \
    mkdir -p /home/vscode/.gflow && chmod 700 /home/vscode/.gflow; \
    gflow --version; \
  else echo "INSTALL_GFLOW=0: skipping gflow-cli"; fi

# Trim transient package-manager caches while keeping Playwright browser payloads intact.
RUN sudo -n rm -rf /home/vscode/.cache/uv /home/vscode/.cache/pip /home/vscode/.npm/_cacache /root/.cache /tmp/* 2>/dev/null || true

# Copy post_install script
COPY --chown=vscode:vscode .devcontainer/post_install.py /opt/post_install.py
