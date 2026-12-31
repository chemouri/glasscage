#!/bin/bash
# Control script for the CLIProxyAPI "AI Gateway" + its Management Center WebUI,
# which the gateway serves itself at :8317/management.html.
#
# Runs INSIDE the devcontainer (it's on the writable /workspace bind mount).
# Called on every container start by startup.d/20-cliproxy.sh, and by hand via
# `devc cliproxy <cmd>`. Everything here is idempotent - safe to re-run.
#
# The management key is generated once and kept in plaintext in $KEY_FILE next
# to the config (the config only keeps the bcrypt hash the gateway writes on
# start). That whole state dir is a named volume AND is backed up to
# secrets/cliproxy/, so the key + provider logins survive up/rebuild/destroy.
set -uo pipefail

STATE_DIR="${CLIPROXY_STATE_DIR:-$HOME/.cli-proxy-api}"
CONFIG="$STATE_DIR/config.yaml"
KEY_FILE="$STATE_DIR/.management-key"   # management key (WebUI / admin API)
API_KEY_FILE="$STATE_DIR/.api-key"      # client key for the provider-compatible LLM API
LOG_DIR="${CLIPROXY_LOG_DIR:-/shared/logs}"
PID_FILE="$LOG_DIR/cliproxy.pid"
LOG_FILE="$LOG_DIR/cliproxy.log"

# Everything the gateway itself writes that we want to (a) see from the host and
# (b) keep across a rebuild lives under one dedicated scratchpad folder -
# /scratchpad is a bind mount of the repo's scratchpad/, not a volume:
#
#   $SCRATCH_DIR/logs/    request + app logs written by the gateway
#   $SCRATCH_DIR/backup/  config.yaml + the two key files (see do_backup)
#
# WRITABLE_PATH is the gateway's own "where may I write" knob: when set, its log
# directory becomes $WRITABLE_PATH/logs instead of <auth-dir>/logs, which is
# inside the named volume and invisible from the host. It also moves the WebUI
# asset, so MANAGEMENT_STATIC_PATH pins that back to the state dir where the
# secrets/ backup already expects it.
SCRATCH_DIR="${CLIPROXY_SCRATCH_DIR:-/scratchpad/cliproxy}"
BACKUP_DIR="$SCRATCH_DIR/backup"
GW_LOG_DIR="$SCRATCH_DIR/logs"
export WRITABLE_PATH="$SCRATCH_DIR"
export MANAGEMENT_STATIC_PATH="$STATE_DIR/static"

case "$(dpkg --print-architecture 2>/dev/null || uname -m)" in
  arm64|aarch64) PLUGIN_ARCH="arm64" ;;
  *) PLUGIN_ARCH="amd64" ;;
esac
PLUGINS_DIR="${CLIPROXY_PLUGINS_DIR:-$STATE_DIR/plugins}"
PLUGIN_ARCH_DIR="$PLUGINS_DIR/linux/$PLUGIN_ARCH"
VENDORED_PLUGINS_DIR="${CLIPROXY_VENDORED_PLUGINS_DIR:-/workspace/.devcontainer/cliproxy/plugins}"
# Personal / out-of-tree plugins: drop <id>/{VERSION,bin/*.so(+.sha256),factory/}
# into the gitignored plugins.local/ (or list more dirs, colon-separated, in
# CLIPROXY_EXTRA_PLUGINS_DIRS). Same SHA-256 rule as the tracked dir.
LOCAL_PLUGINS_DIR="${CLIPROXY_LOCAL_PLUGINS_DIR:-/workspace/.devcontainer/cliproxy/plugins.local}"
plugin_source_dirs() {
  local d
  { printf '%s\n' "$VENDORED_PLUGINS_DIR" "$LOCAL_PLUGINS_DIR"
    printf '%s\n' "${CLIPROXY_EXTRA_PLUGINS_DIRS:-}" | tr ':' '\n'; } |
  while IFS= read -r d; do [ -n "$d" ] && [ -d "$d" ] && printf '%s\n' "$d"; done
}

# What it takes to rebuild the gateway's identity: the config (which stores the
# management key only as a bcrypt hash) plus the two plaintext key files.
# Provider OAuth tokens are deliberately not here - they go to secrets/cliproxy/
# via `devc backup-secrets`.
BACKUP_FILES=("config.yaml" ".management-key" ".api-key")

# The WebUI writes config.yaml behind our back (adding providers, toggling
# logging), so the backup is refreshed by a small loop as well as on every
# start/stop. 0 disables the loop.
SYNC_PID_FILE="$LOG_DIR/cliproxy-sync.pid"
SYNC_INTERVAL="${CLIPROXY_SYNC_INTERVAL:-60}"

# The same loop supervises the gateway: nothing else does, so a crash used to
# mean it stayed down until the next container start. HEAL_MAX caps restarts so
# a genuinely broken binary doesn't get relaunched every minute forever; the
# budget refills after HEAL_STABLE consecutive healthy ticks.
HEAL="${CLIPROXY_HEAL:-1}"
HEAL_MAX="${CLIPROXY_HEAL_MAX:-5}"
HEAL_STABLE=10
HEAL_LOG="$LOG_DIR/cliproxy-heal.log"

# Cap on the total size of the gateway's logs directory. Request logs contain
# whole prompts and completions, so uncapped (the gateway's own default) fills
# the host disk quietly.
LOGS_MAX_MB="${CLIPROXY_LOGS_MAX_MB:-512}"

# One port serves everything: the provider-compatible LLM API (/v1/...), the
# management API (/v0/management/...) and the WebUI (/management.html). PORT is
# the in-container listen port; HOST_PORT is where it's published on the host
# (see appPort in devcontainer.json - differs here because the host already uses
# 8317). HOST_PORT only affects the URLs we print.
PORT="${CLIPROXY_PORT:-8317}"
HOST_PORT="${CLIPROXY_HOST_PORT:-$PORT}"

# Host-only publish (127.0.0.1 on the host -> container). The gateway must bind
# all interfaces inside the container for the published port to reach it, and
# management requests then arrive from the docker gateway (non-loopback), so
# remote management must be allowed. The key is always required regardless.
BIND_HOST="${CLIPROXY_BIND_HOST:-0.0.0.0}"
ALLOW_REMOTE="${CLIPROXY_ALLOW_REMOTE:-true}"

MGMT_URL_HOST="http://127.0.0.1:${HOST_PORT}/management.html"   # open from host browser
API_BASE_HOST="http://127.0.0.1:${HOST_PORT}"                   # host clients / UI API address
API_BASE_LOCAL="http://127.0.0.1:${PORT}"                       # in-container clients (agents)

BIN_INSTALL="$HOME/.local/bin/cli-proxy-api"
BIN="$(command -v cli-proxy-api 2>/dev/null || true)"
[ -n "$BIN" ] || BIN="$BIN_INSTALL"

REPO="router-for-me/CLIProxyAPI"

NEW_KEY=0   # set to 1 by ensure_config when it generates a fresh key this run

info()  { echo "[cliproxy] $*"; }
warn()  { echo "[cliproxy] WARN: $*" >&2; }
err()   { echo "[cliproxy] ERROR: $*" >&2; }

gen_key() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32
  else
    python3 -c 'import secrets; print(secrets.token_hex(32))'
  fi
}

# Client API key for the provider-compatible endpoints (what an OpenAI/Anthropic/
# Gemini client sends as its bearer token) - distinct from the management key.
gen_api_key() {
  if command -v openssl >/dev/null 2>&1; then
    echo "sk-$(openssl rand -hex 24)"
  else
    echo "sk-$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
  fi
}

ensure_dirs() {
  mkdir -p "$STATE_DIR" "$LOG_DIR" "$GW_LOG_DIR" "$BACKUP_DIR" 2>/dev/null || true
  # The backup holds the client API key in plaintext and whatever provider keys
  # the WebUI has written into config.yaml, so keep the directory to ourselves.
  chmod 700 "$BACKUP_DIR" 2>/dev/null || true
}

# Copy config.yaml + the key files out to the scratchpad backup, skipping files
# that already match. Quiet by design: this runs on every start and on a timer.
do_backup() {
  ensure_dirs
  local f src dst copied=0
  for f in "${BACKUP_FILES[@]}"; do
    src="$STATE_DIR/$f"
    dst="$BACKUP_DIR/$f"
    [ -f "$src" ] || continue
    cmp -s "$src" "$dst" 2>/dev/null && continue
    cp -p "$src" "$dst" 2>/dev/null || continue
    if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
    copied=$((copied + 1))
  done

  # Provider OAuth tokens. Dynamically named (claude-<email>.json, xai-….json),
  # and the gateway rewrites them as it auto-refreshes, so glob instead of
  # listing - a snapshot taken days ago can hold rotated-out refresh tokens.
  local live=0
  for src in "$STATE_DIR"/*.json; do
    [ -f "$src" ] || continue
    live=$((live + 1))
    dst="$BACKUP_DIR/$(basename "$src")"
    cmp -s "$src" "$dst" 2>/dev/null && continue
    cp -p "$src" "$dst" 2>/dev/null || continue
    if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
    copied=$((copied + 1))
  done

  # Mirror logouts, so a provider you removed doesn't come back on the next
  # fresh container - guarded on either live tokens OR an initialized config.yaml
  # so deleting the very last token still mirrors, while one tick against an
  # empty/unmounted state dir never wipes the backup when it's the only copy.
  if [ "$live" -gt 0 ] || [ -f "$CONFIG" ]; then
    for dst in "$BACKUP_DIR"/*.json; do
      [ -f "$dst" ] || continue
      [ -f "$STATE_DIR/$(basename "$dst")" ] && continue
      rm -f "$dst" && copied=$((copied + 1))
    done
  fi
  echo "$copied"
}

# Pull the backup back into the state dir. force=1 overwrites what's live (and
# prunes live *.json tokens absent from a populated backup); otherwise only
# files that are missing are filled in, which is what a fresh container needs.
do_restore() {
  local force="${1:-0}" f src dst restored=0
  mkdir -p "$STATE_DIR" 2>/dev/null || true
  for f in "${BACKUP_FILES[@]}"; do
    src="$BACKUP_DIR/$f"
    dst="$STATE_DIR/$f"
    [ -f "$src" ] || continue
    if [ -f "$dst" ] && [ "$force" != "1" ]; then continue; fi
    cp -p "$src" "$dst" 2>/dev/null || continue
    if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
    restored=$((restored + 1))
  done
  for src in "$BACKUP_DIR"/*.json; do
    [ -f "$src" ] || continue
    dst="$STATE_DIR/$(basename "$src")"
    if [ -f "$dst" ] && [ "$force" != "1" ]; then continue; fi
    cp -p "$src" "$dst" 2>/dev/null || continue
    if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
    restored=$((restored + 1))
  done
  if [ "$force" = "1" ] && { [ -f "$BACKUP_DIR/config.yaml" ] || compgen -G "$BACKUP_DIR/*.json" >/dev/null 2>&1; }; then
    for dst in "$STATE_DIR"/*.json; do
      [ -f "$dst" ] || continue
      [ -f "$BACKUP_DIR/$(basename "$dst")" ] && continue
      rm -f "$dst"
    done
  fi
  echo "$restored"
}

# Set a top-level scalar key in config.yaml, appending it if it isn't there.
# Anchored at column 0 on purpose - the same names appear indented inside the
# per-provider lists and must not be touched.
yaml_set() {
  local key="$1" val="$2"
  [ -f "$CONFIG" ] || { err "no config at $CONFIG"; return 1; }
  if grep -qE "^${key}:" "$CONFIG"; then
    sed -i -E "s|^${key}:.*|${key}: ${val}|" "$CONFIG"
  else
    printf '%s: %s\n' "$key" "$val" >> "$CONFIG"
  fi
}

yaml_get() {
  local key="$1"
  [ -f "$CONFIG" ] || return 1
  sed -n -E "s|^${key}:[[:space:]]*(.*)$|\1|p" "$CONFIG" | head -1
}

# Generate the management key (once) and seed a minimal config (once). Never
# rewrites an existing config - the gateway hashes the key in place and the user
# may add provider/api keys through the UI that we must not clobber.
ensure_config() {
  ensure_dirs
  # Fresh container / wiped volume: fill in whatever the scratchpad backup has
  # before we generate anything, so the keys and provider setup stay the same
  # across a rebuild (and a `devc destroy`, which does drop the volume).
  local restored
  restored="$(do_restore 0)"
  [ "${restored:-0}" -gt 0 ] && info "restored $restored file(s) from $BACKUP_DIR"

  local key
  if [ -f "$KEY_FILE" ]; then
    key="$(cat "$KEY_FILE")"
  else
    key="$(gen_key)"
    if [ -z "$key" ]; then
      err "could not generate a management key (need openssl or python3)"
      return 1
    fi
    printf '%s\n' "$key" > "$KEY_FILE"
    chmod 600 "$KEY_FILE"
    NEW_KEY=1
    info "generated a new management key"
  fi

  local api_key
  if [ -f "$API_KEY_FILE" ]; then
    api_key="$(cat "$API_KEY_FILE")"
  else
    api_key="$(gen_api_key)"
    printf '%s\n' "$api_key" > "$API_KEY_FILE"
    chmod 600 "$API_KEY_FILE"
    info "generated a new client API key"
  fi

  if [ ! -f "$CONFIG" ]; then
    cat > "$CONFIG" <<EOF
# Managed by the devcontainer sandbox (scripts/cliproxy-ctl.sh). The plaintext
# management key lives in .management-key next to this file (the gateway
# bcrypt-hashes the value below on first start); the client API key is in
# .api-key. One port serves the provider-compatible LLM API, the management API
# and the WebUI. Add providers / more keys through the WebUI - this file is not
# rewritten once it exists.
host: "$BIND_HOST"
port: $PORT
auth-dir: "$STATE_DIR"
remote-management:
  allow-remote: $ALLOW_REMOTE
  secret-key: "$key"
api-keys:
  - "$api_key"
debug: false
# Log every LLM call - prompt, translated upstream payload, response, token
# usage - as one file per request under $GW_LOG_DIR (see 'cliproxy logs').
request-log: true
# Application log stays on stdout so it keeps landing in $LOG_FILE.
logging-to-file: false
logs-max-total-size-mb: $LOGS_MAX_MB
# Make provider prefixes strict: a credential with "prefix: fun" is then
# reachable only as fun/<model>, never as the bare <model>. No effect until you
# set a prefix somewhere - it just means that once you do, the namespace
# actually separates providers instead of only adding an alternative name.
force-model-prefix: true
EOF
    chmod 600 "$CONFIG"
    info "seeded $CONFIG"
  fi

  # Auto-sync any vendored/local plugins from git checkout into state volume
  ensure_vendored_plugins

  # Snapshot whatever we now have (seeded or restored) right away.
  do_backup >/dev/null
}

# Background snapshotter. The gateway rewrites config.yaml itself whenever you
# change something in the WebUI or through the management API, and there is no
# hook to hang off, so poll. Re-execs this script so the loop survives the
# `devcontainer exec` session that started it.
# Identify the loop by pid file + a /proc cross-check, never by pgrep -f: that
# pattern also matches any unrelated shell whose command line happens to
# mention __sync-loop (including a human debugging this script), which made
# sync_running report a phantom loop and pkill kill innocent processes.
sync_running() {
  local pid
  [ -f "$SYNC_PID_FILE" ] || return 1
  pid="$(cat "$SYNC_PID_FILE" 2>/dev/null)"
  [ -n "$pid" ] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  grep -qa -- "__sync-loop" "/proc/$pid/cmdline" 2>/dev/null
}

start_sync() {
  case "$SYNC_INTERVAL" in ''|*[!0-9]*) return 0 ;; esac
  [ "$SYNC_INTERVAL" -gt 0 ] || return 0
  sync_running && return 0
  ensure_dirs
  # The loop records its own pid (see cmd_sync_loop) - setsid is free to fork,
  # so $! here isn't necessarily it.
  if command -v setsid >/dev/null 2>&1; then
    setsid "$0" __sync-loop >/dev/null 2>&1 &
  else
    nohup "$0" __sync-loop >/dev/null 2>&1 &
  fi
}

stop_sync() {
  if sync_running; then
    kill "$(cat "$SYNC_PID_FILE" 2>/dev/null)" 2>/dev/null || true
  fi
  rm -f "$SYNC_PID_FILE"
}

heal_log() {
  printf '[%s] %s\n' "$(date -Is 2>/dev/null || date)" "$*" >> "$HEAL_LOG" 2>/dev/null || true
}

cmd_sync_loop() {
  local restarts=0 stable=0
  ensure_dirs
  echo $$ > "$SYNC_PID_FILE"
  trap 'rm -f "$SYNC_PID_FILE"' EXIT
  while sleep "$SYNC_INTERVAL"; do
    do_backup >/dev/null 2>&1 || true
    [ "$HEAL" = "1" ] || continue
    if is_running; then
      stable=$((stable + 1))
      if [ "$stable" -ge "$HEAL_STABLE" ] && [ "$restarts" -gt 0 ]; then
        heal_log "stable for $stable checks - restart budget reset"
        restarts=0
      fi
      continue
    fi
    stable=0
    if [ "$restarts" -ge "$HEAL_MAX" ]; then
      continue   # already gave up; said so once below
    fi
    restarts=$((restarts + 1))
    heal_log "gateway is down - restarting (attempt $restarts/$HEAL_MAX)"
    if do_launch >>"$HEAL_LOG" 2>&1; then
      heal_log "restarted, pid $(cat "$PID_FILE" 2>/dev/null)"
    elif [ "$restarts" -ge "$HEAL_MAX" ]; then
      heal_log "gave up after $HEAL_MAX attempts - see $LOG_FILE, then run 'cliproxy start'"
    fi
  done
}

is_running() {
  if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  # Fallback: a gateway we didn't record a pid for (e.g. started by hand).
  # Scoped to our own -config so a second instance elsewhere (the host runs one
  # too) can't make us report "running" - the watchdog acts on this answer.
  pgrep -f "cli-proxy-api -config $CONFIG" >/dev/null 2>&1
}

do_launch() {
  if [ ! -x "$BIN" ]; then
    err "gateway binary not found at $BIN (expected the image to install it)"
    return 1
  fi
  ensure_dirs
  # Append, don't truncate: the watchdog restarts through here and the previous
  # run's last words are the only clue to why it died.
  #
  # `( ... ) &` + exec so $! is the gateway itself. Backgrounding the AND-list
  # instead recorded the wrapper subshell's pid, which made the pid file point
  # at a process that wasn't the gateway - stop killed the wrong pid (the
  # pkill fallback covered it) and the watchdog would have misread liveness.
  ( cd "$STATE_DIR" && exec nohup "$BIN" -config "$CONFIG" >>"$LOG_FILE" 2>&1 ) &
  echo $! > "$PID_FILE"
  sleep 1
  if is_running; then
    info "started (pid $(cat "$PID_FILE" 2>/dev/null)) on :$PORT"
    start_sync
    return 0
  fi
  # Safe mode: a plugin can stop the gateway from starting at all, and that
  # would take the LLM API for every agent down with it. If this start had
  # plugins enabled, retry exactly once with the master switch off - the
  # gateway always comes back, and the culprit is one 'plugin disable' away.
  if plugins_enabled; then
    warn "gateway exited immediately with plugins enabled - retrying WITHOUT plugins (safe mode)"
    plugins_disable_all
    heal_log "boot failure with plugins enabled - master switch off, retrying (safe mode)"
    ( cd "$STATE_DIR" && exec nohup "$BIN" -config "$CONFIG" >>"$LOG_FILE" 2>&1 ) &
    echo $! > "$PID_FILE"
    sleep 1
    if is_running; then
      warn "gateway is up in SAFE MODE (plugins disabled). See $LOG_FILE for the failure,"
      warn "then either 'gcage cliproxy plugin disable <id>' the culprit and 'plugin on',"
      warn "or 'gcage cliproxy plugin remove <id>'. Currently installed:"
      cmd_plugin list || true
      start_sync
      return 0
    fi
  fi
  warn "gateway exited immediately - see $LOG_FILE"
  return 1
}

# skip_backup=1 for `restore`, which stops the gateway before replacing the
# live state so stopping doesn't overwrite the backup we are about to restore.
do_stop() {
  local skip_backup="${1:-0}"
  [ "$skip_backup" = "1" ] || do_backup >/dev/null 2>&1 || true
  stop_sync
  local pid=""
  [ -f "$PID_FILE" ] && pid="$(cat "$PID_FILE" 2>/dev/null)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
  fi
  # Best-effort cleanup of any stragglers, scoped to our exact binary.
  pkill -f "cli-proxy-api -config $CONFIG" 2>/dev/null || true
  rm -f "$PID_FILE"
}

print_banner() {
  local mkey="?" akey="?"
  [ -f "$KEY_FILE" ] && mkey="$(cat "$KEY_FILE")"
  [ -f "$API_KEY_FILE" ] && akey="$(cat "$API_KEY_FILE")"
  info "AI Gateway on :$PORT (host :$HOST_PORT) - one port serves the LLM API, admin API and WebUI."
  info "Management UI (host browser): $MGMT_URL_HOST"
  info "API base - from host        : $API_BASE_HOST"
  info "API base - in the container : $API_BASE_LOCAL   (from host: $API_BASE_HOST, point agents here)"
  info "Management key (WebUI/admin) : $mkey"
  info "Client API key (LLM calls)  : $akey"
  info "Request logs                : $GW_LOG_DIR   ('cliproxy logs')"
  info "Config backup               : $BACKUP_DIR   (survives rebuild)"
  info "  In the WebUI paste the management key. LLM clients send the client API"
  info "  key as their bearer token (e.g. OpenAI base_url=$API_BASE_HOST/v1)."
}

# Best-effort version string from the binary; falls back to "unknown".
bin_version() {
  local v=""
  v="$("$BIN" --version 2>/dev/null | head -1)" || true
  [ -n "$v" ] || v="$("$BIN" -version 2>/dev/null | head -1)" || true
  [ -n "$v" ] || v="$("$BIN" version 2>/dev/null | head -1)" || true
  [ -n "$v" ] || v="unknown"
  echo "$v"
}

latest_tag() {
  curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null \
    | jq -r '.tag_name' 2>/dev/null
}

# Download + install the latest release binary over $BIN_INSTALL. Echoes the
# installed version on success. Mirrors the Dockerfile install step (the control
# script isn't present in the image at build time, so the logic is duplicated).
install_latest() {
  local arch tag ver tmp found url meta sha
  case "$(dpkg --print-architecture)" in
    amd64) arch="linux_amd64" ;;
    arm64) arch="linux_aarch64" ;;
    *) err "unsupported architecture: $(dpkg --print-architecture)"; return 1 ;;
  esac
  meta="$(curl -fsSL -H 'Accept: application/vnd.github+json' "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null)" || {
    err "could not fetch the latest release metadata from GitHub"
    return 1
  }
  read -r tag url sha < <(python3 -c '
import json, sys
d = json.load(sys.stdin)
arch = sys.argv[1]
tag = (d.get("tag_name") or "").lstrip("v")
name = f"CLIProxyAPI_{tag}_{arch}.tar.gz"
for a in d.get("assets", []):
    if a.get("name") == name:
        dig = (a.get("digest") or "").removeprefix("sha256:")
        print(tag, a.get("browser_download_url") or "", dig)
        sys.exit(0)
sys.exit(1)
' "$arch" <<<"$meta") || {
    err "could not locate CLIProxyAPI release asset for $arch"
    return 1
  }
  if [[ -z "$url" || ! "$sha" =~ ^[0-9a-f]{64}$ ]]; then
    err "CLIProxyAPI release v$tag asset lacks a valid sha256 digest (refusing unverified download)"
    return 1
  fi
  ver="${tag#v}"
  tmp="$(mktemp -d)"
  if ! curl -fsSL "$url" -o "$tmp/release.tar.gz"; then
    err "download failed: $url"
    rm -rf "$tmp"
    return 1
  fi
  if ! echo "${sha}  $tmp/release.tar.gz" | sha256sum -c -; then
    err "SHA-256 verification failed for $url"
    rm -rf "$tmp"
    return 1
  fi
  if ! tar -xzf "$tmp/release.tar.gz" -C "$tmp"; then
    err "extract failed: $url"
    rm -rf "$tmp"
    return 1
  fi
  found="$(find "$tmp" -maxdepth 2 -type f \( -name CLIProxyAPI -o -name cli-proxy-api \) | head -1)"
  if [ -z "$found" ]; then
    err "no gateway binary found inside the release tarball"
    rm -rf "$tmp"
    return 1
  fi
  mkdir -p "$(dirname "$BIN_INSTALL")"
  install -m 0755 "$found" "$BIN_INSTALL"
  rm -rf "$tmp"
  echo "$ver"
}

cmd_start() {
  ensure_config || return 1
  if is_running; then
    if [ "$NEW_KEY" = "1" ]; then
      info "new management key - restarting so the gateway adopts it"
      do_stop
      do_launch || return 1
    else
      info "already running (pid $(cat "$PID_FILE" 2>/dev/null))"
      start_sync
    fi
  else
    do_launch || return 1
  fi
  print_banner
}

cmd_stop() {
  do_stop
  info "stopped"
}

cmd_restart() {
  do_stop
  ensure_config || return 1
  do_launch || return 1
  print_banner
}

cmd_status() {
  if is_running; then
    info "running (pid $(cat "$PID_FILE" 2>/dev/null)) on :$PORT"
  else
    info "not running"
  fi
  info "config   : $CONFIG"
  info "log      : $LOG_FILE (gateway stdout)"
  info "req logs : $GW_LOG_DIR ($(ls -1 "$GW_LOG_DIR"/*.log 2>/dev/null | wc -l) file(s), request-log: $(yaml_get 'request-log' || echo '?'))"
  info "backup   : $BACKUP_DIR ($(ls -1 "$BACKUP_DIR"/*.json 2>/dev/null | wc -l) token(s))$(sync_running && echo ' [auto-sync + watchdog running]')"
  [ -s "$HEAL_LOG" ] && info "last heal: $(tail -1 "$HEAL_LOG")"
  if [ -f "$CONFIG" ] && plugin_config get >/dev/null 2>&1; then
    local pen pinst
    pen="$(plugin_config get-enabled 2>/dev/null)"
    pinst="$(ls -1 "$PLUGIN_ARCH_DIR"/*.so "$PLUGINS_DIR"/*.so 2>/dev/null | wc -l)"
    info "plugins : $pinst installed, master switch $([ "$pen" = "1" ] && echo ON || echo OFF)   ('gcage cliproxy plugin list')"
  fi
  info "UI (host): $MGMT_URL_HOST"
  info "API base : $API_BASE_HOST (host) / $API_BASE_LOCAL (in-container)"
  [ -f "$KEY_FILE" ]     && info "mgmt key : $(cat "$KEY_FILE")"
  [ -f "$API_KEY_FILE" ] && info "api key  : $(cat "$API_KEY_FILE")"
}

cmd_rotate() {
  local key
  key="$(gen_key)"
  if [ -z "$key" ]; then
    err "could not generate a management key"
    return 1
  fi
  ensure_dirs
  printf '%s\n' "$key" > "$KEY_FILE"
  chmod 600 "$KEY_FILE"
  if [ -f "$CONFIG" ]; then
    # Replace the secret-key line (hash or plaintext) with the new plaintext;
    # the gateway re-hashes it on restart.
    sed -i -E "s|^([[:space:]]*secret-key:[[:space:]]*).*|\\1\"$key\"|" "$CONFIG"
  fi
  info "rotated the management key"
  cmd_restart
}

cmd_update() {
  local old new
  old="$(bin_version)"
  info "updating gateway binary (current: $old)..."
  new="$(install_latest)" || { err "update failed"; return 1; }
  info "installed CLIProxyAPI v$new (was: $old)"
  # Restart so the new binary runs and the auto-updating WebUI panel is
  # re-fetched from GitHub.
  cmd_restart
}

# One file per request under $GW_LOG_DIR, named
# <endpoint>-<YYYY-MM-DDTHHMMSS>-<request-id>.log, e.g.
# v1-chat-completions-2026-08-18T142233-a1b2c3d4.log. Each holds the inbound
# request (headers + full messages), the payload actually sent upstream, the
# response (streaming chunks included), usage and any upstream error.
have_logs() {
  compgen -G "$GW_LOG_DIR/$1" >/dev/null 2>&1
}

cmd_logs() {
  local sub="${1:-list}"; shift 2>/dev/null || true
  case "$sub" in
    dir|path) echo "$GW_LOG_DIR" ;;
    last)
      local f
      f="$(ls -1t "$GW_LOG_DIR"/*.log 2>/dev/null | head -1)"
      [ -n "$f" ] || { err "no request logs yet in $GW_LOG_DIR"; return 1; }
      info "$f"; cat "$f" ;;
    tail)
      have_logs "*.log" || { err "no request logs yet in $GW_LOG_DIR"; return 1; }
      tail -n 50 -F "$GW_LOG_DIR"/*.log ;;
    errors)
      if have_logs "error-*.log"; then
        ls -1t "$GW_LOG_DIR"/error-*.log 2>/dev/null | head -"${1:-20}"
      else
        info "no error logs in $GW_LOG_DIR"
      fi ;;
    clean)
      rm -f "$GW_LOG_DIR"/*.log "$GW_LOG_DIR"/*.tmp 2>/dev/null
      info "cleared $GW_LOG_DIR" ;;
    list|"")
      info "log dir  : $GW_LOG_DIR"
      info "request-log: $(yaml_get 'request-log' || echo '?')   (toggle with 'logging on|off')"
      if have_logs "*.log"; then
        ls -1t "$GW_LOG_DIR"/*.log 2>/dev/null | head -"${1:-20}"
      else
        info "no request logs yet - make a call through :$PORT first"
      fi ;;
    *) err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

# request-log is a top-level config key; the WebUI writes the same one. Editing
# it here and restarting keeps both paths equivalent.
cmd_logging() {
  case "${1:-status}" in
    on)
      ensure_config || return 1
      yaml_set "request-log" "true" || return 1
      yaml_set "logs-max-total-size-mb" "$LOGS_MAX_MB" || return 1
      do_backup >/dev/null
      info "request logging enabled -> $GW_LOG_DIR"
      cmd_restart ;;
    off)
      ensure_config || return 1
      yaml_set "request-log" "false" || return 1
      do_backup >/dev/null
      info "request logging disabled"
      cmd_restart ;;
    status|"")
      info "request-log            : $(yaml_get 'request-log' || echo 'unset (off)')"
      info "logging-to-file        : $(yaml_get 'logging-to-file' || echo 'unset (off)')"
      info "logs-max-total-size-mb : $(yaml_get 'logs-max-total-size-mb' || echo 'unset (unlimited)')"
      info "log dir                : $GW_LOG_DIR ($(ls -1 "$GW_LOG_DIR"/*.log 2>/dev/null | wc -l) file(s))" ;;
    *) err "usage: logging [on|off|status]"; return 1 ;;
  esac
}

cmd_backup() {
  local n
  n="$(do_backup)"
  info "backed up ${n:-0} changed file(s) to $BACKUP_DIR"
  ls -1 "$BACKUP_DIR" 2>/dev/null | sed 's/^/[cliproxy]   /'
}

# --- plugins -----------------------------------------------------------------
#
# CLIProxyAPI v8 loads native c-shared plugins (.so) from the directory named
# by config.yaml's top-level `plugins:` block - it looks in <dir>/<os>/<arch>
# first, then <dir> itself, and takes each plugin's ID from the file name.
# Third-party provider plugins (e.g. kiro-ha, which bridges Kiro accounts into
# the gateway) are installed and toggled from here:
#
#   devc cliproxy plugin list                # what's installed, what's on
#   devc cliproxy plugin add nguyenha935/kiro-cpa-plugin   # from GitHub releases
#   devc cliproxy plugin vendor-update [id]   # from vendored/plugins.local dirs (offline, sha256-checked)
#   devc cliproxy plugin enable|disable kiro-ha
#   devc cliproxy plugin on|off              # the global master switch
#   devc cliproxy plugin remove kiro-ha
#
# A broken plugin can stop the gateway from starting at all - which would take
# the LLM API for every agent down with it. do_launch therefore retries once
# with plugins globally disabled ("safe mode") whenever a start with plugins
# enabled dies immediately: the gateway always comes back, and the culprit is
# then a `devc cliproxy plugin disable <id>` away. The plugin .so files live in
# the state volume and ride the existing secrets/cliproxy/ whole-dir backup.

# Surgical editor for the top-level `plugins:` block of config.yaml. The
# gateway rewrites the whole file whenever the WebUI changes something (a yaml
# round-trip: comments dropped, keys reshuffled), so this scans line-wise with
# flexible indentation and only ever touches the plugins block - everything
# else stays byte-for-byte. Emits plain scalars; jq not required.
plugin_config() {
  CONFIG="$CONFIG" python3 - "$(pwd)" "$@" <<'PYEOF'
import os, re, sys

cfg = os.environ["CONFIG"]
args = sys.argv[2:]
op = args[0] if args else "get"

TRUE = ("true", "yes", "1")

def load():
    if not os.path.exists(cfg):
        return []
    with open(cfg) as f:
        return f.read().splitlines()

def save(lines):
    with open(cfg, "w") as f:
        f.write("\n".join(lines) + "\n")

def block_bounds(lines):
    """(start, end) of the top-level plugins: block, or (None, None)."""
    start = None
    for i, ln in enumerate(lines):
        if re.match(r"^plugins:\s*(#.*)?$", ln):
            start = i
            break
    if start is None:
        return None, None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j] and not lines[j][0].isspace():
            end = j
            break
    return start, end

def val(rest):
    rest = rest.split("#", 1)[0].strip().strip("\"'")
    return rest

def scan(seg):
    """Walk the block's key lines with a (indent, key) stack."""
    out = {"enabled": None, "dir": None, "configs": {}}
    stack = []
    for idx, ln in enumerate(seg):
        m = re.match(r"^(\s*)([A-Za-z0-9_.-]+):(.*)$", ln)
        if not m:
            continue
        indent, key, rest = len(m.group(1)), m.group(2), m.group(3)
        while stack and stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1] if stack else None
        stack.append((indent, key, idx))
        path = tuple(k for _, k, _ in stack)
        if len(stack) == 1 and key == "enabled":
            out["enabled"] = val(rest).lower() in TRUE
        elif len(stack) == 1 and key == "dir":
            out["dir"] = val(rest)
        elif parent == "configs" and len(stack) == 2:
            out["configs"].setdefault(key, {"enabled": None, "line": idx})
        elif parent in out["configs"] and key == "enabled":
            out["configs"][parent]["enabled"] = val(rest).lower() in TRUE
    return out

def ensure_block(lines):
    """Return (start, end) of the plugins block, creating it if missing."""
    s, e = block_bounds(lines)
    if s is not None:
        return s, e, lines
    template = ['plugins:', '  enabled: false', '  dir: "plugins"', '  configs:']
    lines = lines + [""] + template if lines else template
    # trailing blank line keeps the block separable from whatever follows
    s, e = block_bounds(lines)
    return s, e, lines

def set_global(lines, want):
    s, e, lines = ensure_block(lines)
    # rewrite the depth-1 enabled line, or insert one right after 'plugins:'
    for j in range(s + 1, e):
        m = re.match(r"^(\s*)enabled:\s*(.*)$", lines[j])
        if m and len(m.group(1)) <= 4:
            lines[j] = re.sub(r"enabled:\s*.*$", "enabled: " + want, lines[j])
            return lines
    lines.insert(s + 1, "  enabled: " + want)
    return lines

def set_plugin(lines, pid, want):
    # enabling a plugin implies the master switch too - a config with
    # plugins.enabled: false ignores every per-plugin flag.
    lines = set_global(lines, "true") if want == "true" else lines
    s, e, lines = ensure_block(lines)
    st = scan(lines[s + 1:e])
    # find (or add) the configs: line
    conf_idx = None
    for j in range(s + 1, e):
        if re.match(r"^\s*configs:\s*(#.*)?$", lines[j]):
            conf_idx = j
            break
    if conf_idx is None:
        conf_idx = s + 1
        for j in range(s + 1, e):
            if re.match(r"^\s+(enabled|dir):", lines[j]):
                conf_idx = j
        lines.insert(conf_idx + 1, "  configs:")
        e += 1
    # find the plugin's stanza
    st = scan(lines[s + 1:e])
    if pid in st["configs"]:
        stanza_line = s + 1 + st["configs"][pid]["line"]
        indent = re.match(r"^(\s*)", lines[stanza_line]).group(1)
        key_indent = indent + "  "
        # replace its enabled key, else insert one as the first key
        for j in range(stanza_line + 1, e):
            if re.match(r"^\s*enabled:\s*", lines[j]):
                lines[j] = re.sub(r"enabled:\s*.*$", "enabled: " + want, lines[j])
                return lines
            if lines[j].strip() and not lines[j].startswith(key_indent):
                break
        lines.insert(stanza_line + 1, key_indent + "enabled: " + want)
        return lines
    # append a new stanza at the end of the configs: section - NOT at the
    # block end: the gateway rewrites the block with the global 'enabled:'
    # line after the configs map, and a stanza landing there is not just
    # unreadable by this scanner, it is invalid YAML (mapping key under a
    # scalar) that stops the gateway from starting at all.
    insert_at = e
    for j in range(conf_idx + 1, e):
        if not lines[j].strip():
            continue
        if len(lines[j]) - len(lines[j].lstrip()) <= 2:
            insert_at = j   # configs: section ends here (e.g. global enabled:)
            break
    lines.insert(insert_at, "    %s:\n      enabled: %s" % (pid, want))
    return lines

def remove_plugin(lines, pid):
    s, e = block_bounds(lines)
    if s is None:
        return lines
    i = s + 1
    while i < e:
        m = re.match(r"^(\s*)([A-Za-z0-9_.-]+):", lines[i])
        if m and m.group(2) == pid:
            indent = m.group(1)
            j = i + 1
            while j < len(lines) and (not lines[j].strip() or lines[j].startswith(indent + " ")):
                j += 1
            del lines[i:j]
            # drop a now-empty '    pid:' remnant can't happen; done
            return lines
        i += 1
    return lines

lines = load()
if op == "get":
    s, e = block_bounds(lines)
    if s is None:
        print("enabled 0")
        print("dir plugins")
    else:
        st = scan(lines[s + 1:e])
        print("enabled %d" % (1 if st["enabled"] else 0))
        print("dir %s" % (st["dir"] or "plugins"))
        for pid, ent in st["configs"].items():
            print("plugin %s %d" % (pid, 1 if ent["enabled"] else 0))
elif op == "get-enabled":
    s, e = block_bounds(lines)
    st = scan(lines[s + 1:e]) if s is not None else {"enabled": None}
    print(1 if st.get("enabled") else 0)
elif op == "set-global":
    save(set_global(lines, "true" if args[1] in ("1", "true") else "false"))
elif op == "set-plugin":
    save(set_plugin(lines, args[1], "true" if args[2] in ("1", "true") else "false"))
elif op == "remove-plugin":
    save(remove_plugin(lines, args[1]))
else:
    sys.stderr.write("unknown op\n")
    sys.exit(1)
PYEOF
}

plugins_enabled() {
  [ -f "$CONFIG" ] || return 1
  [ "$(plugin_config get-enabled 2>/dev/null)" = "1" ]
}

plugins_disable_all() {
  plugin_config set-global 0 2>/dev/null
  do_backup >/dev/null 2>&1 || true
}

# Install a plugin from a GitHub release: <owner/repo> [version]. Refuses to
# install anything the release does not ship a SHA-256 for - a plugin runs
# inside the gateway process with full access to its credentials, so an
# unverified download is a supply-chain hole, not a convenience.
plugin_add() {
  local repo="${1:-}" ver="${2:-}"
  case "$repo" in
    kiro-ha)   repo="nguyenha935/kiro-cpa-plugin" ;;
    kiro4cpa)  repo="AkkunYo/kiro4cpa-plugin" ;;
  esac
  case "$repo" in
    */*) ;;
    *) err "usage: plugin add <owner/repo> [version]"; return 1 ;;
  esac
  local arch
  case "$(dpkg --print-architecture)" in
    amd64) arch="amd64" ;;
    arm64) arch="arm64" ;;
    *) err "unsupported architecture"; return 1 ;;
  esac
  local api
  if [ -n "$ver" ]; then
    case "$ver" in v*) ;; *) ver="v$ver" ;; esac
    api="https://api.github.com/repos/$repo/releases/tags/$ver"
  else
    api="https://api.github.com/repos/$repo/releases/latest"
  fi
  local rel tmp
  tmp="$(mktemp -d)"
  rel="$(curl -fsSL -m 30 "$api" 2>/dev/null)" || { err "could not fetch release info for $repo"; rm -rf "$tmp"; return 1; }
  printf '%s' "$rel" > "$tmp/rel.json"
  local archive asset_url
  # NOTE: the JSON goes in via a file, not stdin - the python program itself
  # comes from a heredoc, which owns stdin.
  archive="$(python3 - "$arch" "$tmp/rel.json" <<'PY'
import json, sys
arch, path = sys.argv[1], sys.argv[2]
try:
    d = json.load(open(path))
except Exception:
    sys.exit(1)
for a in d.get("assets", []):
    n = a["name"].lower()
    if "linux" in n and arch in n and n.endswith((".tar.gz", ".tgz", ".zip")):
        print(a["name"])
        break
PY
)"
  [ -n "$archive" ] || { err "no linux-$arch archive asset in the release of $repo"; rm -rf "$tmp"; return 1; }
  asset_url="$(python3 - "$archive" "$tmp/rel.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[2]))
for a in d.get("assets", []):
    if a["name"] == sys.argv[1]:
        print(a["browser_download_url"])
        break
PY
)"
  # Checksum: checksums.txt (shasum format) or a per-asset .sha256 sidecar.
  local csum=""
  if curl -fsSL -m 60 -o "$tmp/$archive" "$asset_url" 2>/dev/null; then :; else
    err "download failed: $asset_url"; rm -rf "$tmp"; return 1
  fi
  if curl -fsSL -m 30 -o "$tmp/checksums.txt" \
       "$(dirname "$asset_url")/checksums.txt" 2>/dev/null \
     && grep -qE "[[:space:]]$archive(\\.|$)" "$tmp/checksums.txt" 2>/dev/null; then
    csum="$(grep -E "[[:space:]]$archive(\\.|$)" "$tmp/checksums.txt" | head -1 | awk '{print $1}')"
  elif curl -fsSL -m 30 -o "$tmp/archive.sha256" "$asset_url.sha256" 2>/dev/null; then
    csum="$(awk '{print $1}' "$tmp/archive.sha256")"
  fi
  if [ -z "$csum" ] || ! echo "$csum $tmp/$archive" | sha256sum -c - >/dev/null 2>&1; then
    err "SHA-256 verification failed (no checksum published for $archive, or mismatch)"
    err "refusing to install an unverified plugin into the gateway process"
    rm -rf "$tmp"
    return 1
  fi
  info "verified $archive (sha256 $csum)"
  # Extract and install every .so the archive ships.
  case "$archive" in
    *.zip) unzip -q -o "$tmp/$archive" -d "$tmp/x" ;;
    *) tar -xzf "$tmp/$archive" -C "$tmp/x" 2>/dev/null || mkdir -p "$tmp/x" && tar -xf "$tmp/$archive" -C "$tmp/x" ;;
  esac
  local found=0 so id
  mkdir -p "$PLUGIN_ARCH_DIR"
  while IFS= read -r -d '' so; do
    id="$(basename "$so" .so)"
    install -m 0755 "$so" "$PLUGIN_ARCH_DIR/$id.so"
    info "installed $PLUGIN_ARCH_DIR/$id.so"
    plugin_config set-plugin "$id" 1 2>/dev/null
    found=$((found + 1))
  done < <(find "$tmp/x" -type f -name '*.so' -print0 2>/dev/null)
  rm -rf "$tmp"
  [ "$found" -gt 0 ] || { err "no .so inside the archive"; return 1; }
  do_backup >/dev/null 2>&1 || true
  info "enabled $found plugin(s) in $CONFIG"
  info "restart to load: gcage cliproxy restart"
  info "then add the account from the WebUI: $MGMT_URL_HOST"
}

# Offline plugin updates, mirroring the sentinel pattern: a plugin release is
# vendored into the repo at /workspace/.devcontainer/cliproxy/plugins/<id>/
# (bin/<id>-v<ver>.so + .sha256 sidecar + VERSION), so an air-gapped machine
# updates by pulling the repo alone. vendor_update verifies the SHA-256 of
# every vendored .so - same rule as plugin_add, no unverified binary ever
# reaches the gateway process - then installs and enables it.
vendor_update() {
  local want="${1:-}"
  local srcs; srcs="$(plugin_source_dirs)"
  [ -n "$srcs" ] || { err "no plugin source dirs ($VENDORED_PLUGINS_DIR, $LOCAL_PLUGINS_DIR)"; return 1; }
  local any=0 id dir so sum version src
  while IFS= read -r src; do
  for dir in "$src"/*/; do
    [ -d "$dir" ] || continue
    id="$(basename "$dir")"
    if [ -n "$want" ] && [ "$want" != "$id" ]; then continue; fi
    any=1
    version="$(cat "$dir/VERSION" 2>/dev/null || echo unknown)"
    local installed=0
    for so in "$dir"/bin/*.so; do
      [ -f "$so" ] || continue
      sum="$(cat "$so.sha256" 2>/dev/null | awk '{print $1}')"
      if [ -z "$sum" ] || ! echo "$sum  $so" | sha256sum -c - >/dev/null 2>&1; then
        err "SHA-256 verification failed for $so - skipping ($id)"
        continue
      fi
      mkdir -p "$PLUGIN_ARCH_DIR"
      for old_so in "$PLUGIN_ARCH_DIR"/"$id"*.so; do
        if [ -f "$old_so" ] && [ "$(basename "$old_so")" != "$(basename "$so")" ]; then
          rm -f "$old_so"
        fi
      done
      install -m 0755 "$so" "$PLUGIN_ARCH_DIR/$(basename "$so")"
      info "verified + installed $(basename "$so") (sha256 ok)"
      installed=1
    done
    if [ "$installed" = 1 ]; then
      plugin_config set-plugin "$id" 1 2>/dev/null
      # Optional helper assets (e.g. a plugin's provisioning factory): land
      # next to the auth files so the plugin's page can use them offline.
      if [ -d "$dir/factory" ]; then
        mkdir -p "$STATE_DIR"
        for f in "$dir"/factory/*; do
          [ -f "$f" ] || continue
          case "$(basename "$f")" in
            *.example)
              [ -f "$STATE_DIR/$(basename "$f" .example)" ] || \
                install -m 0600 "$f" "$STATE_DIR/$(basename "$f" .example)"
              ;;
            *) install -m 0755 "$f" "$STATE_DIR/$(basename "$f")" ;;
          esac
        done
        info "factory helpers installed into $STATE_DIR (enable via the plugin page's Settings tab / config.yaml)"
      fi
      info "vendored plugin $id updated to v$version and enabled"
    fi
  done
  done <<<"$srcs"
  [ "$any" = 1 ] || { err "no vendored plugin matched '${want:-*}' under: $(echo $srcs)"; return 1; }
  do_backup >/dev/null 2>&1 || true
  if is_running; then
    info "restart to apply: gcage cliproxy restart"
  fi
}

ensure_vendored_plugins() {
  local missing=0 dir so id
  for dir in $(plugin_source_dirs | sed 's|$|/*/|'); do
    [ -d "$dir" ] || continue
    id="$(basename "$dir")"
    for so in "$dir"/bin/*.so; do
      [ -f "$so" ] || continue
      if [ ! -f "$PLUGIN_ARCH_DIR/$(basename "$so")" ]; then
        missing=1
        break 2
      fi
    done
  done
  if [ "$missing" = "1" ]; then
    info "syncing vendored/local plugins..."
    vendor_update
  fi
}

cmd_plugin() {
  local sub="${1:-list}"; shift 2>/dev/null || true
  case "$sub" in
    list|"")
      ensure_config || return 1
      local out
      out="$(plugin_config get 2>/dev/null)"
      local g
      g="$(printf '%s\n' "$out" | sed -n 's/^enabled //p')"
      info "plugins master switch: $([ "$g" = "1" ] && echo ON || echo OFF)   ('gcage cliproxy plugin on|off')"
      local any=0 so id pen
      for so in "$PLUGIN_ARCH_DIR"/*.so "$PLUGINS_DIR"/*.so; do
        [ -f "$so" ] || continue
        any=1
        id="$(basename "$so" .so | sed -E 's/-v[0-9]+(\.[0-9]+)*.*$//')"
        pen="$(printf '%s\n' "$out" | sed -n "s/^plugin $id //p")"
        [ -n "${pen:-}" ] || pen=0
        info "  $id  [$([ "$pen" = "1" ] && echo enabled || echo disabled)]  $so"
      done
      # Config entries without a file (leftovers) are worth showing too.
      local have_so f
      while read -r id; do
        have_so=0
        for f in "$PLUGIN_ARCH_DIR/$id"*.so "$PLUGINS_DIR/$id"*.so; do
          [ -f "$f" ] && { have_so=1; break; }
        done
        [ "$have_so" = "1" ] || info "  $id  [enabled, FILE MISSING - will not load]"
      done < <(printf '%s\n' "$out" | sed -n 's/^plugin \([A-Za-z0-9_.-]*\) 1$/\1/p')
      if [ "$any" = "0" ]; then
        info "  (no plugin binaries installed - 'gcage cliproxy plugin add <owner/repo>')"
      fi
      ;;
    add)    plugin_add "$@" ;;
    vendor-update) vendor_update "$1" ;;
    enable)
      [ -n "${1:-}" ] || { err "usage: plugin enable <id>"; return 1; }
      ensure_config || return 1
      plugin_config set-plugin "$1" 1 2>/dev/null
      do_backup >/dev/null 2>&1 || true
      info "enabled plugin $1 (master switch on) - restart to apply: gcage cliproxy restart" ;;
    disable)
      [ -n "${1:-}" ] || { err "usage: plugin disable <id>"; return 1; }
      ensure_config || return 1
      plugin_config set-plugin "$1" 0 2>/dev/null
      do_backup >/dev/null 2>&1 || true
      info "disabled plugin $1 - restart to apply: gcage cliproxy restart" ;;
    on)
      ensure_config || return 1
      plugin_config set-global 1 2>/dev/null
      do_backup >/dev/null 2>&1 || true
      info "plugins master switch ON - restart to apply: gcage cliproxy restart" ;;
    off)
      ensure_config || return 1
      plugin_config set-global 0 2>/dev/null
      do_backup >/dev/null 2>&1 || true
      info "plugins master switch OFF - restart to apply: gcage cliproxy restart" ;;
    remove)
      [ -n "${1:-}" ] || { err "usage: plugin remove <id>"; return 1; }
      ensure_config || return 1
      rm -f "$PLUGIN_ARCH_DIR/$1"*.so "$PLUGINS_DIR/$1"*.so "$PLUGIN_ARCH_DIR/.shadow/"*"$1"*.so 2>/dev/null || true
      plugin_config remove-plugin "$1" 2>/dev/null
      do_backup >/dev/null 2>&1 || true
      info "removed plugin $1 - restart to apply: gcage cliproxy restart" ;;
    *) err "usage: plugin [list|add|vendor-update|enable|disable|on|off|remove] ..."; return 1 ;;
  esac
}

cmd_restore() {
  if [ ! -d "$BACKUP_DIR" ] || [ -z "$(ls -A "$BACKUP_DIR" 2>/dev/null)" ]; then
    err "nothing to restore - $BACKUP_DIR is empty"
    return 1
  fi
  do_stop 1
  local n
  n="$(do_restore 1)"
  info "restored ${n:-0} file(s) from $BACKUP_DIR (overwriting live state)"
  ensure_config || return 1
  do_launch || return 1
  print_banner
}

cmd_key() { [ -f "$KEY_FILE" ] && cat "$KEY_FILE" || { err "no management key yet - run 'start'"; return 1; }; }
cmd_apikey() { [ -f "$API_KEY_FILE" ] && cat "$API_KEY_FILE" || { err "no client API key yet - run 'start'"; return 1; }; }
cmd_url() { echo "$MGMT_URL_HOST"; }
cmd_version() { echo "CLIProxyAPI: $(bin_version)"; }

usage() {
  cat <<EOF
Usage: cliproxy-ctl.sh <command>

  start     Ensure config + key exist, then start the gateway (idempotent).
            Prints the management URL and key.
  stop      Stop the gateway.
  restart   Restart the gateway.
  status    Show running state, config/log paths, URLs, and keys.
  key       Print the management key (WebUI / admin API).
  apikey    Print the client API key (provider-compatible LLM API).
  url       Print the management UI URL (host).
  rotate    Generate a new management key and restart.
  logs [n]  List the newest request logs (one file per LLM call).
            Subcommands: dir | last | tail | errors | clean.
  logging <on|off|status>
            Toggle full request/response logging (config key request-log)
            and restart. Logs land in the scratchpad dir, not the volume.
  backup    Snapshot config.yaml, the key files and every provider OAuth
            token to the scratchpad backup dir (also done automatically on
            start/stop and every CLIPROXY_SYNC_INTERVAL seconds). The same
            loop restarts the gateway if it dies (CLIPROXY_HEAL=0 to disable;
            restarts are logged to cliproxy-heal.log).
  restore   Push that backup back over the live state and restart.
  update    Update the gateway binary to the latest release and restart
            (also refreshes the auto-updating WebUI panel).
  plugin [list|add|enable|disable|on|off|remove]
            Manage native plugins. list shows what is installed and enabled;
            add <owner/repo> [version] installs from GitHub releases with
            SHA-256 verification; enable/disable toggle one plugin; on/off
            is the master switch; remove uninstalls. Changes apply on the
            next restart. If a plugin breaks the gateway, startup falls back
            to safe mode (plugins off) automatically.
  version   Print the installed gateway version.
EOF
}

case "${1:-start}" in
  start)   cmd_start ;;
  stop)    cmd_stop ;;
  restart) cmd_restart ;;
  status)  cmd_status ;;
  key)     cmd_key ;;
  apikey)  cmd_apikey ;;
  url)     cmd_url ;;
  rotate)  cmd_rotate ;;
  logs)    shift; cmd_logs "$@" ;;
  logging) shift; cmd_logging "$@" ;;
  backup)  cmd_backup ;;
  restore) cmd_restore ;;
  __sync-loop) cmd_sync_loop ;;
  update)  cmd_update ;;
  plugin)  shift; cmd_plugin "$@" ;;
  version) cmd_version ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
