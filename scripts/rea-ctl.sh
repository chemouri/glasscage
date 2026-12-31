#!/bin/bash
# Control script for REA (rea-agents - Reverse Engineer Anything MCP/CLI).
#
# Runs INSIDE the devcontainer (writable /workspace bind mount). Called on every
# container start by startup.d/44-rea.sh (when INSTALL_REA=1), by `gcage rea
# <cmd>`, by `gcage upgrade`, and by the Control Panel update job.
#
# Everything here is idempotent and safe to re-run.
#
# Layout (large trees live outside $HOME so uid-remap chown never duplicates them):
#   /opt/npm-global/bin/rea         global npm binary (NPM_CONFIG_PREFIX=/opt/npm-global)
#   /opt/rea-pwntools/              Python 3.13 venv: pwntools 4.15.0, pyelftools 0.33, unicorn 2.1.2
#   /opt/hopper/bin/Hopper          Hopper Disassembler demo (amd64 only, ~70 MB)
#   /opt/kuna/kuna                  Kuna static musl decompiler (amd64 + arm64, Apache-2.0 LICENSE/NOTICE)
#   /opt/ghidra/ + /opt/jdk-25/     optional, provisioned on demand via `provider-install ghidra`
#   /opt/jadx/                      optional, provisioned on demand via `provider-install jadx`
#   ~/.config/rea/                  user config JSON (backed up to secrets/ & scratchpad/rea/backup/)
#   /scratchpad/rea/                working dir, logs/, backup/
#   /shared/logs/rea.log            persistent update/health log
set -uo pipefail

BIN="/opt/npm-global/bin/rea"
PWNTOOLS_VENV="${REA_PWNTOOLS_VENV:-/opt/rea-pwntools}"
HOPPER_BIN="${HOPPER_LAUNCHER_PATH:-/opt/hopper/bin/Hopper}"
KUNA_DIR="${REA_KUNA_DIR:-/opt/kuna}"
GHIDRA_DIR="${GHIDRA_INSTALL_DIR:-/opt/ghidra}"
JDK25_DIR="${REA_JDK25_DIR:-/opt/jdk-25}"
JADX_DIR="${REA_JADX_DIR:-/opt/jadx}"
JADX_VERSION="0.8.0"
JADX_JAR_NAME="jadx-headless-mcp-${JADX_VERSION}-all.jar"
JADX_URL="https://github.com/1013503897/jadx-headless-mcp/releases/download/v${JADX_VERSION}/${JADX_JAR_NAME}"
JADX_SHA256="4b9a01c23845c123c217840182d2b5f2c26a7ca20dec3d08810b310fc80a2372"

CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/rea"
SCRATCH_DIR="${REA_SCRATCH_DIR:-/scratchpad/rea}"
BACKUP_DIR="$SCRATCH_DIR/backup"
LOG_FILE="/shared/logs/rea.log"

info() { echo "[rea] $*"; }
warn() { echo "[rea] WARN: $*" >&2; }
err()  { echo "[rea] ERROR: $*" >&2; }

log_line() {
  mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null || true
  printf '[%s] %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*" >> "$LOG_FILE" 2>/dev/null || true
}

ensure_dirs() {
  mkdir -p "$SCRATCH_DIR" "$SCRATCH_DIR/logs" "$BACKUP_DIR" "$CONFIG_DIR" 2>/dev/null || true
  chmod 700 "$BACKUP_DIR" 2>/dev/null || true
}

rea_cmd() {
  if [ -x "$BIN" ]; then
    echo "$BIN"
  elif command -v rea >/dev/null 2>&1; then
    command -v rea
  else
    return 1
  fi
}

free_gib() {
  df -BG /opt 2>/dev/null | awk 'NR==2 {gsub(/G/,"",$4); print $4}' || echo 0
}

# --- backup / restore -------------------------------------------------------

do_backup() {
  ensure_dirs
  local copied=0 src dst
  while IFS= read -r -d '' src; do
    dst="$BACKUP_DIR/config/${src#"$CONFIG_DIR"/}"
    mkdir -p "$(dirname "$dst")" 2>/dev/null || continue
    cmp -s "$src" "$dst" 2>/dev/null && continue
    cp -p "$src" "$dst" 2>/dev/null || continue
    chmod 600 "$dst" 2>/dev/null || true
    copied=$((copied + 1))
  done < <(find "$CONFIG_DIR" -type f -print0 2>/dev/null)
  echo "$copied"
}

do_restore() {
  local force="${1:-0}" restored=0 src dst
  ensure_dirs
  [ -d "$BACKUP_DIR/config" ] || { echo 0; return; }
  while IFS= read -r -d '' src; do
    dst="$CONFIG_DIR/${src#"$BACKUP_DIR/config/"}"
    if [ -f "$dst" ] && [ "$force" != "1" ]; then continue; fi
    mkdir -p "$(dirname "$dst")" 2>/dev/null || continue
    cp -p "$src" "$dst" 2>/dev/null || continue
    chmod 600 "$dst" 2>/dev/null || true
    restored=$((restored + 1))
  done < <(find "$BACKUP_DIR/config" -type f -print0 2>/dev/null)
  echo "$restored"
}

# --- provider provisioning (on demand) -------------------------------------

persist_rea_setting() {
  local key="$1" val="$2" r
  r="$(rea_cmd)" || { warn "rea binary not installed globally; skipping config --set $key"; return 0; }
  "$r" config --set "${key}=${val}" >/dev/null 2>&1 || warn "could not persist ${key}=${val} via rea config"
}

refresh_mcp_registrations() {
  # Re-run `rea setup --yes --all-detected` so agent MCP configs carry the live
  # global binary path and every currently configured provider env var.
  local r
  r="$(rea_cmd)" || return 0
  if [ -x "$PWNTOOLS_VENV/bin/python" ]; then
    export REA_PWNTOOLS_PYTHON="$PWNTOOLS_VENV/bin/python"
  fi
  "$r" setup --yes --all-detected >>"$LOG_FILE" 2>&1 || warn "rea setup returned non-zero; check $LOG_FILE"
}

mcp_registrations_drifted() {
  # Returns 0 if any supported detected client has a stale or missing REA MCP
  # registration (e.g. pointing at an old _npx cache after a rebuild).
  local r
  r="$(rea_cmd)" || return 1
  "$r" doctor --format json 2>/dev/null | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(1)
regs = (d.get("identity") or {}).get("registrations") or []
bad = [r for r in regs if r.get("state") in ("stale", "missing", "drift")]
sys.exit(0 if bad else 1)
'
}

install_pwntools() {
  info "Provisioning pwntools venv at $PWNTOOLS_VENV (Python 3.13)..."
  command -v uv >/dev/null 2>&1 || { err "uv not found on PATH"; return 1; }
  local pybin=""
  if command -v python3.13 >/dev/null 2>&1; then
    pybin="$(command -v python3.13)"
  else
    uv python install 3.13 || { err "failed to install Python 3.13 via uv"; return 1; }
    pybin="3.13"
  fi
  if [ ! -w "$(dirname "$PWNTOOLS_VENV")" ]; then
    sudo -n mkdir -p "$PWNTOOLS_VENV"
    sudo -n chown -R "$(id -u):$(id -g)" "$PWNTOOLS_VENV"
  fi
  uv venv --clear --python "$pybin" "$PWNTOOLS_VENV" || return 1
  uv pip install --python "$PWNTOOLS_VENV/bin/python" \
    "pwntools==4.15.0" "pyelftools==0.33" "unicorn==2.1.2" || return 1
  "$PWNTOOLS_VENV/bin/python" -c "import pwnlib, elftools, unicorn; print('pwntools venv OK')" || return 1
  # REA_PWNTOOLS_PYTHON is an environment variable, not a persistable `rea config` key;
  # record it for login shells and pass it to `rea setup` so MCP registrations inherit it.
  sudo -n sh -c "printf 'export REA_PWNTOOLS_PYTHON=%s\n' '$PWNTOOLS_VENV/bin/python' > /etc/profile.d/rea-pwntools.sh && chmod 0644 /etc/profile.d/rea-pwntools.sh" 2>/dev/null || true
  refresh_mcp_registrations
  log_line "provider-install pwntools -> $PWNTOOLS_VENV/bin/python"
  info "pwntools ready: REA_PWNTOOLS_PYTHON=$PWNTOOLS_VENV/bin/python"
}

install_hopper() {
  local arch
  arch="$(dpkg --print-architecture 2>/dev/null || uname -m)"
  if [ "$arch" != "amd64" ] && [ "$arch" != "x86_64" ]; then
    warn "Hopper Linux .deb is amd64/x86_64-only (detected: $arch). Use Ghidra instead: gcage rea provider-install ghidra"
    return 1
  fi
  local r
  r="$(rea_cmd)" || { err "rea is not installed; run: npm install -g rea-agents"; return 1; }
  info "Installing Hopper Disassembler (demo mode) via rea setup + pkexec shim..."
  if [ -x "$PWNTOOLS_VENV/bin/python" ]; then
    export REA_PWNTOOLS_PYTHON="$PWNTOOLS_VENV/bin/python"
  fi
  "$r" setup --yes --install-hopper --all-detected || return 1
  if [ -x "$HOPPER_BIN" ]; then
    persist_rea_setting "HOPPER_LAUNCHER_PATH" "$HOPPER_BIN"
  fi
  log_line "provider-install hopper -> $HOPPER_BIN"
  info "Hopper ready: $HOPPER_BIN"
}

install_jdk25() {
  if [ -x "$JDK25_DIR/bin/java" ]; then
    info "JDK 25 already present at $JDK25_DIR"
    return 0
  fi
  local arch a_arch tmp api meta url sha
  arch="$(dpkg --print-architecture 2>/dev/null || uname -m)"
  case "$arch" in
    amd64|x86_64) a_arch="x64" ;;
    arm64|aarch64) a_arch="aarch64" ;;
    *) err "unsupported architecture for Adoptium JDK 25: $arch"; return 1 ;;
  esac
  info "Resolving Temurin JDK 25 ($a_arch) release & checksum from Adoptium..."
  api="https://api.adoptium.net/v3/assets/latest/25/hotspot?architecture=${a_arch}&image_type=jdk&os=linux&vendor=eclipse"
  meta="$(curl -fsSL --retry 3 -H 'Accept: application/json' "$api")" || {
    err "failed to query Adoptium JDK 25 API"; return 1
  }
  read -r url sha < <(python3 -c '
import json, sys
d = json.load(sys.stdin)
for item in d if isinstance(d, list) else []:
    pkg = ((item.get("binary") or {}).get("package") or {})
    link = pkg.get("link") or ""
    csum = (pkg.get("checksum") or "").lower()
    if link and len(csum) == 64:
        print(link, csum)
        sys.exit(0)
sys.exit(1)
' <<<"$meta") || { err "Adoptium API response lacked a valid JDK 25 package/sha256"; return 1; }
  if [[ ! "$sha" =~ ^[0-9a-f]{64}$ ]]; then
    err "Adoptium JDK 25 asset lacked a valid sha256 checksum (refusing unverified download)"
    return 1
  fi
  tmp="$(mktemp -d)"
  info "Downloading Temurin JDK 25 ($a_arch)..."
  curl -fsSL --retry 3 --retry-delay 2 -L "$url" -o "$tmp/jdk25.tar.gz" || { rm -rf "$tmp"; err "JDK 25 download failed"; return 1; }
  echo "${sha}  $tmp/jdk25.tar.gz" | sha256sum -c - || { rm -rf "$tmp"; err "JDK 25 SHA-256 verification failed"; return 1; }
  sudo -n rm -rf "$JDK25_DIR"
  sudo -n mkdir -p "$JDK25_DIR"
  sudo -n tar -xzf "$tmp/jdk25.tar.gz" -C "$JDK25_DIR" --strip-components=1 || { rm -rf "$tmp"; err "JDK 25 extract failed"; return 1; }
  rm -rf "$tmp"
  "$JDK25_DIR/bin/java" -version 2>&1 | head -n 1
}

install_ghidra() {
  local avail
  avail="$(free_gib)"
  if [ "${avail:-0}" -lt 3 ] && [ "${REA_ALLOW_LOW_DISK:-0}" != "1" ]; then
    err "Low disk space (${avail}G free on /opt; Ghidra + JDK 25 need ~3G). Free space or rerun with REA_ALLOW_LOW_DISK=1."
    return 1
  fi
  install_jdk25 || return 1
  info "Resolving latest Ghidra 12.x release from GitHub..."
  local meta url sha tmp zip
  meta="$(curl -fsSL --retry 3 -H 'Accept: application/vnd.github+json' \
    https://api.github.com/repos/NationalSecurityAgency/ghidra/releases/latest)" || {
    err "failed to query Ghidra releases API"; return 1
  }
  read -r url sha < <(python3 -c '
import json, sys
d = json.load(sys.stdin)
for a in d.get("assets", []):
    n = a.get("name", "")
    if n.startswith("ghidra_") and n.endswith(".zip"):
        dig = (a.get("digest") or "").removeprefix("sha256:")
        print(a["browser_download_url"], dig)
        sys.exit(0)
sys.exit(1)
' <<<"$meta") || { err "could not find Ghidra zip asset in latest release"; return 1; }
  tmp="$(mktemp -d)"
  zip="$tmp/ghidra.zip"
  info "Downloading $url ..."
  curl -fsSL --retry 3 --retry-delay 2 -L "$url" -o "$zip" || { rm -rf "$tmp"; err "Ghidra download failed"; return 1; }
  if [[ "$sha" =~ ^[0-9a-f]{64}$ ]]; then
    echo "${sha}  ${zip}" | sha256sum -c - || { rm -rf "$tmp"; err "Ghidra SHA-256 verification failed"; return 1; }
  else
    rm -rf "$tmp"
    err "Ghidra release asset had no valid sha256 digest (refusing unverified download)"
    return 1
  fi
  sudo -n rm -rf "$GHIDRA_DIR" "${GHIDRA_DIR}.tmp"
  sudo -n mkdir -p "${GHIDRA_DIR}.tmp"
  sudo -n unzip -q "$zip" -d "${GHIDRA_DIR}.tmp" || { rm -rf "$tmp"; sudo -n rm -rf "${GHIDRA_DIR}.tmp"; err "unzip failed"; return 1; }
  local inner
  inner="$(find "${GHIDRA_DIR}.tmp" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  [ -n "$inner" ] || { rm -rf "$tmp"; sudo -n rm -rf "${GHIDRA_DIR}.tmp"; err "unexpected Ghidra zip layout"; return 1; }
  sudo -n mv "$inner" "$GHIDRA_DIR"
  sudo -n rm -rf "${GHIDRA_DIR}.tmp"
  rm -rf "$tmp"
  persist_rea_setting "GHIDRA_INSTALL_DIR" "$GHIDRA_DIR"
  persist_rea_setting "JAVA_HOME" "$JDK25_DIR"
  refresh_mcp_registrations
  log_line "provider-install ghidra -> $GHIDRA_DIR (JAVA_HOME=$JDK25_DIR)"
  info "Ghidra ready: $GHIDRA_DIR (JAVA_HOME=$JDK25_DIR)"
}

install_jadx() {
  local avail
  avail="$(free_gib)"
  if [ "${avail:-0}" -lt 2 ] && [ "${REA_ALLOW_LOW_DISK:-0}" != "1" ]; then
    err "Low disk space (${avail}G free on /opt; JADX + JDK need ~2G). Free space or rerun with REA_ALLOW_LOW_DISK=1."
    return 1
  fi
  if ! command -v javac >/dev/null 2>&1 && [ ! -x "$JDK25_DIR/bin/javac" ]; then
    install_jdk25 || return 1
  fi
  local tmp jar
  tmp="$(mktemp -d)"
  jar="$tmp/$JADX_JAR_NAME"
  info "Downloading $JADX_JAR_NAME ..."
  curl -fsSL --retry 3 --retry-delay 2 -L "$JADX_URL" -o "$jar" || { rm -rf "$tmp"; err "JADX JAR download failed"; return 1; }
  echo "${JADX_SHA256}  ${jar}" | sha256sum -c - || { rm -rf "$tmp"; err "JADX JAR SHA-256 verification failed"; return 1; }
  sudo -n mkdir -p "$JADX_DIR"
  sudo -n install -m 0644 "$jar" "$JADX_DIR/$JADX_JAR_NAME"
  rm -rf "$tmp"
  persist_rea_setting "REA_JADX_MCP_JAR" "$JADX_DIR/$JADX_JAR_NAME"
  [ -x "$JDK25_DIR/bin/java" ] && persist_rea_setting "JAVA_HOME" "$JDK25_DIR"
  refresh_mcp_registrations
  log_line "provider-install jadx -> $JADX_DIR/$JADX_JAR_NAME"
  info "JADX ready: $JADX_DIR/$JADX_JAR_NAME"
}

install_kuna() {
  local arch k_arch api_url meta url sha tag tmp src_dir
  arch="$(dpkg --print-architecture 2>/dev/null || uname -m)"
  case "$arch" in
    amd64|x86_64) k_arch="x86_64" ;;
    arm64|aarch64) k_arch="arm64" ;;
    *) err "unsupported architecture for Kuna static musl build: $arch"; return 1 ;;
  esac
  if [ -n "${KUNA_VERSION:-}" ]; then
    api_url="https://api.github.com/repos/Noelo-Lab/kuna/releases/tags/v${KUNA_VERSION#v}"
  else
    api_url="https://api.github.com/repos/Noelo-Lab/kuna/releases/latest"
  fi
  info "Resolving Kuna static musl release (${k_arch}) from Noelo-Lab/kuna..."
  meta="$(curl --proto '=https' --tlsv1.2 -fsSL --retry 3 -H 'Accept: application/vnd.github+json' "$api_url")" || {
    err "failed to query Noelo-Lab/kuna releases API ($api_url)"
    return 1
  }
  read -r tag url sha < <(python3 -c '
import json, sys
k_arch = sys.argv[1]
suffix = f"-linux-{k_arch}-musl.tar.gz"
d = json.load(sys.stdin)
for a in d.get("assets", []):
    n = a.get("name", "")
    if n.endswith(suffix):
        dig = (a.get("digest") or "").removeprefix("sha256:")
        print(d.get("tag_name", ""), a["browser_download_url"], dig)
        sys.exit(0)
sys.exit(1)
' "$k_arch" <<<"$meta") || { err "could not find *linux-${k_arch}-musl.tar.gz asset in Kuna release"; return 1; }
  if [ -z "$sha" ] && [ "${REA_ALLOW_UNVERIFIED_KUNA:-0}" != "1" ]; then
    err "Kuna release ${tag} asset has no sha256 digest (refusing unverified download)"
    return 1
  fi
  tmp="$(mktemp -d)"
  info "Downloading ${url}..."
  curl --proto '=https' --tlsv1.2 -fsSL --retry 3 --retry-delay 2 -L "$url" -o "$tmp/kuna.tar.gz" || {
    rm -rf "$tmp"; err "Kuna download failed"; return 1
  }
  if [ -n "$sha" ]; then
    echo "${sha}  ${tmp}/kuna.tar.gz" | sha256sum -c - || {
      rm -rf "$tmp"; err "Kuna SHA-256 verification failed"; return 1
    }
  fi
  mkdir -p "$tmp/unpack"
  tar -xzf "$tmp/kuna.tar.gz" -C "$tmp/unpack" || { rm -rf "$tmp"; err "Kuna extract failed"; return 1; }
  src_dir="$(dirname "$(find "$tmp/unpack" -maxdepth 2 -type f -name kuna | head -n 1)")"
  [ -n "$src_dir" ] && [ -f "$src_dir/kuna" ] || { rm -rf "$tmp"; err "unexpected Kuna archive layout"; return 1; }
  sudo -n rm -rf "$KUNA_DIR"
  sudo -n mkdir -p "$KUNA_DIR"
  sudo -n install -m 0755 "$src_dir/kuna" "$KUNA_DIR/kuna"
  for doc in LICENSE NOTICE; do
    [ -f "$src_dir/$doc" ] && sudo -n install -m 0644 "$src_dir/$doc" "$KUNA_DIR/$doc"
  done
  sudo -n ln -sfn "$KUNA_DIR/kuna" /usr/local/bin/kuna
  rm -rf "$tmp"
  "$KUNA_DIR/kuna" --version 2>&1 | head -n 1
  persist_rea_setting "REA_KUNA_COMMAND" "$KUNA_DIR/kuna"
  refresh_mcp_registrations
  log_line "provider-install kuna ${tag} -> $KUNA_DIR/kuna (sha256:${sha:-unverified})"
  info "Kuna ${tag} ready: REA_KUNA_COMMAND=$KUNA_DIR/kuna"
}

cmd_provider_install() {
  local target="${1:-}"
  case "$target" in
    pwntools) install_pwntools ;;
    hopper)   install_hopper ;;
    kuna)     install_kuna ;;
    ghidra)   install_ghidra ;;
    jadx)     install_jadx ;;
    ida)
      info "IDA Pro is commercial and user-supplied."
      info "Mount/copy your IDA + MCP server config, then run:"
      info "  gcage exec rea config --set REA_IDA_MCP_CONFIG=/path/to/ida-mcp.json"
      return 0
      ;;
    *)
      err "usage: rea-ctl.sh provider-install <pwntools|hopper|kuna|ghidra|jadx|ida>"
      return 1
      ;;
  esac
}

cmd_providers() {
  printf '%-10s %-10s %s\n' "PROVIDER" "STATUS" "DETAIL"
  if [ -x "$HOPPER_BIN" ]; then
    printf '%-10s %-10s %s\n' "hopper" "installed" "$HOPPER_BIN"
  else
    printf '%-10s %-10s %s\n' "hopper" "missing" "provision: gcage rea provider-install hopper"
  fi
  if [ -x "$PWNTOOLS_VENV/bin/python" ] && "$PWNTOOLS_VENV/bin/python" -c "import pwnlib, elftools, unicorn" >/dev/null 2>&1; then
    printf '%-10s %-10s %s\n' "pwntools" "installed" "$PWNTOOLS_VENV/bin/python"
  else
    printf '%-10s %-10s %s\n' "pwntools" "missing" "provision: gcage rea provider-install pwntools"
  fi
  if [ -d "$GHIDRA_DIR" ] && [ -x "$JDK25_DIR/bin/java" ]; then
    printf '%-10s %-10s %s\n' "ghidra" "installed" "$GHIDRA_DIR (JDK: $JDK25_DIR)"
  else
    printf '%-10s %-10s %s\n' "ghidra" "opt-in" "provision: gcage rea provider-install ghidra (~3G free)"
  fi
  if [ -f "$JADX_DIR/$JADX_JAR_NAME" ]; then
    printf '%-10s %-10s %s\n' "jadx" "installed" "$JADX_DIR/$JADX_JAR_NAME"
  else
    printf '%-10s %-10s %s\n' "jadx" "opt-in" "provision: gcage rea provider-install jadx"
  fi
  local ida_val="" kuna_val="" r
  if r="$(rea_cmd)"; then
    ida_val="$("$r" config --get REA_IDA_MCP_CONFIG --format json 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("value") or "")' 2>/dev/null || true)"
    kuna_val="$("$r" config --get REA_KUNA_COMMAND --format json 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("value") or "")' 2>/dev/null || true)"
  fi
  local ida_status="opt-in"
  [ -n "$ida_val" ] && ida_status="configured"
  printf '%-10s %-10s %s\n' "ida" "$ida_status" "${ida_val:-user-supplied (REA_IDA_MCP_CONFIG)}"
  if [ -x "$KUNA_DIR/kuna" ]; then
    printf '%-10s %-10s %s\n' "kuna" "installed" "$KUNA_DIR/kuna"
  elif [ -n "$kuna_val" ]; then
    printf '%-10s %-10s %s\n' "kuna" "configured" "$kuna_val"
  else
    printf '%-10s %-10s %s\n' "kuna" "missing" "provision: gcage rea provider-install kuna"
  fi
}

# --- standard lifecycle commands --------------------------------------------

cmd_ensure() {
  ensure_dirs
  do_restore 0 >/dev/null || true
  local r
  if ! r="$(rea_cmd)"; then
    warn "rea is not installed globally at $BIN (rebuild with INSTALL_REA=1, or run: npm install -g rea-agents)"
    return 0
  fi
  if [ -x "$PWNTOOLS_VENV/bin/python" ]; then
    export REA_PWNTOOLS_PYTHON="$PWNTOOLS_VENV/bin/python"
  fi
  if [ -x "$HOPPER_BIN" ]; then
    local hcur
    hcur="$("$r" config --get HOPPER_LAUNCHER_PATH --format json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("value") or "")' 2>/dev/null || true)"
    [ "$hcur" = "$HOPPER_BIN" ] || persist_rea_setting "HOPPER_LAUNCHER_PATH" "$HOPPER_BIN"
  fi
  if [ -x "$KUNA_DIR/kuna" ]; then
    local kcur
    kcur="$("$r" config --get REA_KUNA_COMMAND --format json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("value") or "")' 2>/dev/null || true)"
    [ "$kcur" = "$KUNA_DIR/kuna" ] || persist_rea_setting "REA_KUNA_COMMAND" "$KUNA_DIR/kuna"
  fi
  if mcp_registrations_drifted; then
    info "Detected stale or missing MCP registrations; refreshing via rea setup..."
    log_line "ensure: detected stale/missing MCP registrations; running rea setup --yes --all-detected"
    refresh_mcp_registrations
  fi
  info "ready: $("$r" --version 2>/dev/null | head -n 1 || echo unknown)"
  return 0
}

cmd_version() {
  local r
  if r="$(rea_cmd)"; then
    "$r" --version 2>/dev/null | head -n 1
  else
    echo "not installed"
    return 1
  fi
}

cmd_status() {
  ensure_dirs
  local r
  if r="$(rea_cmd)"; then
    info "binary         : $r"
    info "version        : $("$r" --version 2>/dev/null | head -n 1 || echo unknown)"
  else
    warn "binary         : not installed globally (expected $BIN)"
  fi
  info "config dir     : $CONFIG_DIR"
  info "working dir    : $SCRATCH_DIR"
  info "log file       : $LOG_FILE"
  echo "---"
  cmd_providers
  echo "---"
  local orphans
  orphans="$(ps -eo pid=,ppid=,args= | awk '$2==1 && $3=="Xvfb" && $4!=":99" {c++} END {print c+0}')"
  info "orphan Xvfb    : $orphans (inspect: gcage display list | clean: gcage display clean-orphans)"
}

cmd_update() {
  ensure_dirs
  info "Updating rea-agents globally in /opt/npm-global..."
  log_line "update start"
  npm install -g --no-audit --no-fund rea-agents@latest 2>&1 | tee -a "$LOG_FILE" || {
    err "npm install -g rea-agents@latest failed"
    log_line "update FAILED (npm)"
    return 1
  }
  local r
  r="$(rea_cmd)" || { err "rea binary missing after npm install"; return 1; }
  info "Refreshing MCP registrations across detected agents..."
  if [ -x "$PWNTOOLS_VENV/bin/python" ]; then
    export REA_PWNTOOLS_PYTHON="$PWNTOOLS_VENV/bin/python"
  fi
  "$r" setup --yes --all-detected 2>&1 | tee -a "$LOG_FILE" || warn "rea setup returned non-zero; check $LOG_FILE"
  cmd_ensure >/dev/null || true
  info "Verifying with rea doctor..."
  "$r" doctor 2>&1 | head -n 40 | tee -a "$LOG_FILE" || true
  log_line "update complete: $("$r" --version 2>/dev/null | head -n 1 || echo unknown)"
  info "Updated to $("$r" --version 2>/dev/null | head -n 1 || echo unknown)"
}

cmd_doctor() {
  local r
  r="$(rea_cmd)" || { err "rea is not installed globally; run: gcage rea update"; return 1; }
  exec "$r" doctor "$@"
}

cmd_setup() {
  local r
  r="$(rea_cmd)" || { err "rea is not installed globally; run: gcage rea update"; return 1; }
  if [ -x "$PWNTOOLS_VENV/bin/python" ]; then
    export REA_PWNTOOLS_PYTHON="$PWNTOOLS_VENV/bin/python"
  fi
  exec "$r" setup "$@"
}

cmd_logs() {
  ensure_dirs
  case "${1:-tail}" in
    tail) [ -f "$LOG_FILE" ] && tail -n 50 -f "$LOG_FILE" || info "no log yet: $LOG_FILE" ;;
    cat|show) [ -f "$LOG_FILE" ] && cat "$LOG_FILE" || info "no log yet: $LOG_FILE" ;;
    *) echo "$LOG_FILE" ;;
  esac
}

cmd_stop() {
  # REA is an on-demand MCP/CLI tool, not a daemon. Clean orphaned private Xvfb displays if any.
  if [ -x /workspace/scripts/display-ctl.sh ]; then
    /workspace/scripts/display-ctl.sh clean-orphans >/dev/null 2>&1 || true
  fi
  info "stopped (on-demand tool; orphan Xvfb cleanup attempted)"
}

case "${1:-status}" in
  ensure)           cmd_ensure ;;
  start)            cmd_ensure && cmd_status ;;
  stop)             cmd_stop ;;
  restart)          cmd_stop; cmd_ensure && cmd_status ;;
  status)           cmd_status ;;
  version)          cmd_version ;;
  update)           cmd_update ;;
  doctor)           shift; cmd_doctor "$@" ;;
  setup)            shift; cmd_setup "$@" ;;
  providers)        cmd_providers ;;
  provider-install) shift; cmd_provider_install "$@" ;;
  provider-status)  cmd_providers ;;
  backup)           n="$(do_backup)"; info "backed up $n file(s) -> $BACKUP_DIR/config" ;;
  restore)          shift; n="$(do_restore "${1:-0}")"; info "restored $n file(s) -> $CONFIG_DIR" ;;
  logs)             shift; cmd_logs "$@" ;;
  home)             echo "$SCRATCH_DIR" ;;
  -h|--help|help)
    cat <<'EOF'
Usage: rea-ctl.sh <command> [args...]

Lifecycle:
  ensure | start | stop | restart | status | version | update | logs [tail|cat] | home
  backup | restore [1]
  doctor [args...] | setup [args...]

On-demand providers:
  providers | provider-status
  provider-install <pwntools|hopper|ghidra|jadx|ida|kuna>
EOF
    ;;
  *)
    err "unknown command: $1 (try: help)"
    exit 1
    ;;
esac
