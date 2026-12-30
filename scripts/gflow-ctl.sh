#!/bin/bash
# Control script for gflow-cli (Google Flow MCP & OpenAI-compatible image gateway).
# Runs inside the devcontainer. Invoked by startup.d/29-gflow.sh and `gcage gflow ...`.
#
# Design highlights:
#   - State dir:   ~/.gflow (named volume, GFLOW_CLI_HOME)
#   - Outputs:     /scratchpad/gflow/output (host-visible)
#   - Backups:     /scratchpad/gflow/backup (60s WAL-safe sync loop, caches pruned)
#   - Logs/PID:    /shared/logs/gflow.{log,pid,port}
#   - Dynamic port: probes upward from GFLOW_PORT (default 8008) through 8040
#                  if the port is already busy inside the container, persisting
#                  the actually bound port to /shared/logs/gflow.port.
#   - Security:    non-loopback --host 0.0.0.0 requires GFLOW_CLI_DAEMON_TOKEN
#                  (enforced outermost by gflow serve; 401 without Bearer token).
set -uo pipefail

GFLOW_STATE_DIR="${GFLOW_STATE_DIR:-$HOME/.gflow}"
GFLOW_BIN="${GFLOW_BIN:-$(command -v gflow 2>/dev/null || echo /opt/gflow/bin/gflow)}"
GFLOW_VENV_PY="${GFLOW_VENV_PY:-/opt/gflow/bin/python}"
ENV_FILE="$GFLOW_STATE_DIR/.env"
CONFIG_FILE="$GFLOW_STATE_DIR/config.toml"
DB_FILE="$GFLOW_STATE_DIR/gflow.db"
LOG_DIR="${GFLOW_LOG_DIR:-/shared/logs}"
PID_FILE="$LOG_DIR/gflow.pid"
SYNC_PID_FILE="$LOG_DIR/gflow-sync.pid"
PORT_FILE="$LOG_DIR/gflow.port"
LOG_FILE="$LOG_DIR/gflow.log"
SCRATCH_DIR="${GFLOW_SCRATCH_DIR:-/scratchpad/gflow}"
BACKUP_DIR="$SCRATCH_DIR/backup"
OUTPUT_DIR="$SCRATCH_DIR/output"
BASE_PORT="${GFLOW_PORT:-8008}"
PORT_MAX="${GFLOW_PORT_MAX:-8040}"

info()  { printf '[gflow] %s\n' "$*"; }
warn()  { printf '[gflow] WARN: %s\n' "$*" >&2; }
error() { printf '[gflow] ERROR: %s\n' "$*" >&2; }

gen_token() {
  if command -v python3 >/dev/null 2>&1; then
    python3 -c 'import secrets; print("gf-" + secrets.token_hex(24))'
  elif command -v openssl >/dev/null 2>&1; then
    printf 'gf-%s\n' "$(openssl rand -hex 24)"
  else
    head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' | sed 's/^/gf-/; s/$/\n/'
  fi
}

ensure_dirs() {
  mkdir -p "$GFLOW_STATE_DIR" "$LOG_DIR" "$BACKUP_DIR" "$OUTPUT_DIR" 2>/dev/null || true
  chmod 700 "$GFLOW_STATE_DIR" 2>/dev/null || true
}

read_env_val() {
  local key="$1" file="${2:-$ENV_FILE}"
  [ -f "$file" ] || return 1
  sed -n -E "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*(.*)/\1/p" "$file" | tail -1 | sed -E "s/^['\"]//; s/['\"]$//"
}

set_env_val() {
  local key="$1" val="$2" file="${3:-$ENV_FILE}" tmp
  tmp="$(mktemp)"
  if [ -f "$file" ]; then
    grep -vE "^[[:space:]]*${key}=" "$file" > "$tmp" || true
  fi
  printf '%s=%s\n' "$key" "$val" >> "$tmp"
  mv "$tmp" "$file"
  chmod 600 "$file" 2>/dev/null || true
}

load_env() {
  if [ -f "$ENV_FILE" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$ENV_FILE"
    set +a
  fi
  export GFLOW_CLI_HOME="${GFLOW_CLI_HOME:-$GFLOW_STATE_DIR}"
  export GFLOW_CLI_OUTPUT_DIR="${GFLOW_CLI_OUTPUT_DIR:-$OUTPUT_DIR}"
  export GFLOW_CLI_TELEMETRY="${GFLOW_CLI_TELEMETRY:-0}"
  export GFLOW_CLI_UPDATE_CHECK="${GFLOW_CLI_UPDATE_CHECK:-false}"
  export GFLOW_CLI_BROWSER_VISIBILITY="${GFLOW_CLI_BROWSER_VISIBILITY:-auto}"
  if [ -z "${CHROME_BINARY:-}" ]; then
    local script_dir wrapper
    script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    wrapper="$script_dir/gflow-chrome-wrapper.sh"
    if [ -x "$wrapper" ]; then
      export CHROME_BINARY="$wrapper"
    fi
  fi
}

pick_container_port() {
  local start="${1:-$BASE_PORT}" max="${2:-$PORT_MAX}"
  python3 - "$start" "$max" <<'PY'
import socket, sys
start = int(sys.argv[1])
end = int(sys.argv[2])
if end < start:
    end = start
for port in range(start, end + 1):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", port))
        print(port)
        sys.exit(0)
    except OSError:
        continue
    finally:
        s.close()
print(start)
sys.exit(1)
PY
}

active_port() {
  if [ -f "$PORT_FILE" ]; then
    local p
    p="$(tr -d '[:space:]' < "$PORT_FILE" 2>/dev/null || true)"
    if [[ "$p" =~ ^[0-9]+$ ]]; then
      printf '%s\n' "$p"
      return 0
    fi
  fi
  printf '%s\n' "$BASE_PORT"
}

host_port() {
  if [[ -n "${GFLOW_HOST_PORT:-}" && "${GFLOW_HOST_PORT}" =~ ^[0-9]+$ ]]; then
    printf '%s\n' "$GFLOW_HOST_PORT"
  else
    active_port
  fi
}

pid_alive() {
  local file="$1" pattern="${2:-}"
  [ -f "$file" ] || return 1
  local pid
  pid="$(tr -d '[:space:]' < "$file" 2>/dev/null || true)"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  if [ -n "$pattern" ]; then
    local cmdline
    cmdline="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
    [[ "$cmdline" == *"$pattern"* ]] || return 1
  fi
  return 0
}

wait_for_port() {
  local port="$1" timeout_s="${2:-12}" i
  for ((i=0; i<timeout_s*4; i++)); do
    if python3 - "$port" <<'PY' >/dev/null 2>&1
import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(0.25)
try:
    s.connect(("127.0.0.1", int(sys.argv[1])))
    sys.exit(0)
except OSError:
    sys.exit(1)
finally:
    s.close()
PY
    then
      return 0
    fi
    sleep 0.25
  done
  return 1
}

browser_status() {
  if [ -n "${CHROME_BINARY:-}" ] && [ -x "${CHROME_BINARY}" ]; then
    printf 'CHROME_BINARY=%s' "$CHROME_BINARY"
  elif [ -x /opt/google/chrome/chrome ]; then
    printf 'google-chrome (/opt/google/chrome/chrome)'
  elif command -v google-chrome >/dev/null 2>&1; then
    printf 'google-chrome (%s)' "$(command -v google-chrome)"
  elif command -v chromium >/dev/null 2>&1; then
    printf 'chromium (%s)' "$(command -v chromium)"
  elif ls "$HOME/.cache/ms-playwright"/chromium-*/chrome-*/chrome >/dev/null 2>&1; then
    printf 'playwright-chromium (%s)' "$(ls -d "$HOME/.cache/ms-playwright"/chromium-*/chrome-*/chrome | head -1)"
  else
    printf 'MISSING (Chrome/Chromium required; Camoufox is Firefox/Gecko and unsupported)'
  fi
}

sqlite_backup() {
  local src="$1" dst="$2"
  [ -f "$src" ] || return 0
  mkdir -p "$(dirname "$dst")"
  local tmp="${dst}.tmp.$$"
  if command -v sqlite3 >/dev/null 2>&1; then
    if sqlite3 "$src" ".backup '$tmp'" 2>/dev/null; then
      mv -f "$tmp" "$dst"
      chmod 600 "$dst" 2>/dev/null || true
      return 0
    fi
    rm -f "$tmp"
  fi
  if python3 - "$src" "$tmp" <<'PY' 2>/dev/null
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
PY
  then
    mv -f "$tmp" "$dst"
    chmod 600 "$dst" 2>/dev/null || true
    return 0
  fi
  rm -f "$tmp"
  cp -f "$src" "$dst" && chmod 600 "$dst" 2>/dev/null || true
}

copy_pruned_profile() {
  local src="$1" dst="$2"
  [ -d "$src" ] || return 0
  mkdir -p "$dst"
  if command -v rsync >/dev/null 2>&1; then
    rsync -a --delete \
      --exclude='Cache/' \
      --exclude='Code Cache/' \
      --exclude='GPUCache/' \
      --exclude='DawnCache/' \
      --exclude='DawnWebGPUCache/' \
      --exclude='DawnGraphiteCache/' \
      --exclude='ShaderCache/' \
      --exclude='GrShaderCache/' \
      --exclude='Crashpad/' \
      --exclude='Service Worker/CacheStorage/' \
      --exclude='blob_storage/' \
      --exclude='Singleton*' \
      --exclude='LOCK' \
      --exclude='*.log' \
      "$src/" "$dst/" 2>/dev/null || true
  else
    python3 - "$src" "$dst" <<'PY'
import os, shutil, sys
src, dst = sys.argv[1], sys.argv[2]
skip_dirs = {
    "Cache", "Code Cache", "GPUCache", "DawnCache", "DawnWebGPUCache",
    "DawnGraphiteCache", "ShaderCache", "GrShaderCache", "Crashpad",
    "CacheStorage", "blob_storage",
}
for root, dirs, files in os.walk(src):
    dirs[:] = [d for d in dirs if d not in skip_dirs]
    rel = os.path.relpath(root, src)
    target_root = dst if rel == "." else os.path.join(dst, rel)
    os.makedirs(target_root, exist_ok=True)
    for name in files:
        if name == "LOCK" or name.startswith("Singleton") or name.endswith(".log"):
            continue
        s = os.path.join(root, name)
        t = os.path.join(target_root, name)
        if os.path.isfile(s) and not os.path.islink(s):
            shutil.copy2(s, t)
PY
  fi
}

do_backup() {
  ensure_dirs
  if [ -f "$ENV_FILE" ]; then
    cp -f "$ENV_FILE" "$BACKUP_DIR/.env"
    chmod 600 "$BACKUP_DIR/.env" 2>/dev/null || true
  fi
  if [ -f "$CONFIG_FILE" ]; then
    cp -f "$CONFIG_FILE" "$BACKUP_DIR/config.toml"
    chmod 600 "$BACKUP_DIR/config.toml" 2>/dev/null || true
  elif [ -f "$ENV_FILE" ]; then
    rm -f "$BACKUP_DIR/config.toml"
  fi
  if [ -f "$DB_FILE" ]; then
    sqlite_backup "$DB_FILE" "$BACKUP_DIR/gflow.db"
  fi
  local prof
  for prof in "$GFLOW_STATE_DIR"/profile_*; do
    [ -d "$prof" ] || continue
    copy_pruned_profile "$prof" "$BACKUP_DIR/$(basename "$prof")"
  done
  if [ -f "$ENV_FILE" ]; then
    for prof in "$BACKUP_DIR"/profile_*; do
      [ -d "$prof" ] || continue
      if [ ! -d "$GFLOW_STATE_DIR/$(basename "$prof")" ]; then
        rm -rf "$prof"
      fi
    done
  fi
  return 0
}

do_restore() {
  local force="${1:-0}"
  ensure_dirs
  local restored=0
  if [ -f "$BACKUP_DIR/.env" ] && { [ ! -f "$ENV_FILE" ] || [ "$force" = "1" ]; }; then
    cp -f "$BACKUP_DIR/.env" "$ENV_FILE"
    chmod 600 "$ENV_FILE" 2>/dev/null || true
    restored=1
  fi
  if [ -f "$BACKUP_DIR/config.toml" ] && { [ ! -f "$CONFIG_FILE" ] || [ "$force" = "1" ]; }; then
    cp -f "$BACKUP_DIR/config.toml" "$CONFIG_FILE"
    chmod 600 "$CONFIG_FILE" 2>/dev/null || true
    restored=1
  fi
  if [ -f "$BACKUP_DIR/gflow.db" ] && { [ ! -f "$DB_FILE" ] || [ "$force" = "1" ]; }; then
    cp -f "$BACKUP_DIR/gflow.db" "$DB_FILE"
    chmod 600 "$DB_FILE" 2>/dev/null || true
    restored=1
  fi
  local prof
  for prof in "$BACKUP_DIR"/profile_*; do
    [ -d "$prof" ] || continue
    local dest
    dest="$GFLOW_STATE_DIR/$(basename "$prof")"
    if [ ! -d "$dest" ] || [ "$force" = "1" ]; then
      copy_pruned_profile "$prof" "$dest"
      restored=1
    fi
  done
  [ "$restored" = "1" ] && return 0 || return 1
}

ensure_config() {
  ensure_dirs
  if [ ! -f "$ENV_FILE" ]; then
    do_restore 0 >/dev/null 2>&1 || true
  fi
  if [ ! -f "$ENV_FILE" ]; then
    local token
    token="$(gen_token)"
    cat <<EOF > "$ENV_FILE"
GFLOW_CLI_DAEMON_TOKEN=$token
PROXY_API_KEY=$token
GFLOW_CLI_OUTPUT_DIR=$OUTPUT_DIR
GFLOW_CLI_TELEMETRY=0
GFLOW_CLI_UPDATE_CHECK=false
GFLOW_CLI_BROWSER_VISIBILITY=auto
EOF
    chmod 600 "$ENV_FILE" 2>/dev/null || true
    info "seeded fresh config at $ENV_FILE" >&2
  else
    local cur
    cur="$(read_env_val GFLOW_CLI_DAEMON_TOKEN || true)"
    if [ -z "$cur" ]; then
      cur="$(read_env_val PROXY_API_KEY || true)"
      [ -n "$cur" ] || cur="$(gen_token)"
      set_env_val GFLOW_CLI_DAEMON_TOKEN "$cur"
      set_env_val PROXY_API_KEY "$cur"
    fi
    # Drop deprecated GFLOW_CLI_HOME from .env if an earlier run wrote it
    # (gflow resolves home before reading ~/.gflow/.env; load_env exports it).
    if grep -qE '^[[:space:]]*GFLOW_CLI_HOME=' "$ENV_FILE" 2>/dev/null; then
      local tmp
      tmp="$(mktemp)"
      grep -vE '^[[:space:]]*GFLOW_CLI_HOME=' "$ENV_FILE" > "$tmp" || true
      mv "$tmp" "$ENV_FILE"
      chmod 600 "$ENV_FILE" 2>/dev/null || true
    fi
    [ -n "$(read_env_val GFLOW_CLI_OUTPUT_DIR || true)" ] || set_env_val GFLOW_CLI_OUTPUT_DIR "$OUTPUT_DIR"
    [ -n "$(read_env_val GFLOW_CLI_TELEMETRY || true)" ] || set_env_val GFLOW_CLI_TELEMETRY "0"
    [ -n "$(read_env_val GFLOW_CLI_UPDATE_CHECK || true)" ] || set_env_val GFLOW_CLI_UPDATE_CHECK "false"
    [ -n "$(read_env_val GFLOW_CLI_BROWSER_VISIBILITY || true)" ] || set_env_val GFLOW_CLI_BROWSER_VISIBILITY "auto"
  fi
}

start_sync_loop() {
  if pid_alive "$SYNC_PID_FILE" "gflow-ctl.sh"; then
    return 0
  fi
  nohup "$0" __sync-loop >/dev/null 2>&1 < /dev/null &
  echo $! > "$SYNC_PID_FILE"
}

stop_sync_loop() {
  if [ -f "$SYNC_PID_FILE" ]; then
    local spid
    spid="$(tr -d '[:space:]' < "$SYNC_PID_FILE" 2>/dev/null || true)"
    if [[ "$spid" =~ ^[0-9]+$ ]] && kill -0 "$spid" 2>/dev/null; then
      kill "$spid" 2>/dev/null || true
    fi
    rm -f "$SYNC_PID_FILE"
  fi
}

cmd_start() {
  ensure_config
  if [ ! -x "$GFLOW_BIN" ]; then
    error "gflow binary not found at $GFLOW_BIN (is INSTALL_GFLOW=1 and container rebuilt?)"
    return 1
  fi
  if pid_alive "$PID_FILE" "gflow"; then
    local p hp
    p="$(active_port)"
    hp="$(host_port)"
    info "already running (pid $(cat "$PID_FILE"), container :$p, host http://127.0.0.1:$hp)"
    start_sync_loop
    return 0
  fi
  rm -f "$PID_FILE"

  local port
  port="$(pick_container_port "$BASE_PORT" "$PORT_MAX")" || {
    error "no free container port found in ${BASE_PORT}..${PORT_MAX}"
    return 1
  }
  if [ "$port" != "$BASE_PORT" ]; then
    info "container port $BASE_PORT is busy; probing upward -> bound :$port"
  fi

  load_env
  printf '%s\n' "$port" > "$PORT_FILE"
  info "starting gflow serve on 0.0.0.0:$port (log: $LOG_FILE)..."
  nohup "$GFLOW_BIN" serve --host 0.0.0.0 --port "$port" --transport http >> "$LOG_FILE" 2>&1 < /dev/null &
  local pid=$!
  echo "$pid" > "$PID_FILE"

  if ! wait_for_port "$port" 15; then
    if ! kill -0 "$pid" 2>/dev/null; then
      error "gflow serve exited early; tail of $LOG_FILE:"
      tail -n 20 "$LOG_FILE" >&2 || true
      rm -f "$PID_FILE"
      return 1
    fi
    warn "port $port did not respond within 15s (process pid $pid still alive)"
  fi

  start_sync_loop
  local hp
  hp="$(host_port)"
  info "started (pid $pid, container :$port, host http://127.0.0.1:$hp, mcp /mcp, api /v1)"
  return 0
}

cmd_stop() {
  stop_sync_loop
  if [ -f "$PID_FILE" ]; then
    local pid
    pid="$(tr -d '[:space:]' < "$PID_FILE" 2>/dev/null || true)"
    if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      for _ in $(seq 1 20); do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.25
      done
      kill -9 "$pid" 2>/dev/null || true
      info "stopped (pid $pid)"
    fi
    rm -f "$PID_FILE"
  else
    info "not running"
  fi
}

cmd_status() {
  ensure_config
  load_env
  local p hp state="stopped" pid="-" token_set="no"
  p="$(active_port)"
  hp="$(host_port)"
  if pid_alive "$PID_FILE" "gflow"; then
    state="running"
    pid="$(cat "$PID_FILE")"
  fi
  [ -n "$(read_env_val GFLOW_CLI_DAEMON_TOKEN || true)" ] && token_set="yes"
  printf 'gflow:    %s (pid %s)\n' "$state" "$pid"
  printf 'port:     container :%s (base :%s..%s), host :%s\n' "$p" "$BASE_PORT" "$PORT_MAX" "$hp"
  printf 'url:      http://127.0.0.1:%s\n' "$hp"
  printf 'mcp:      http://127.0.0.1:%s/mcp\n' "$hp"
  printf 'openai:   http://127.0.0.1:%s/v1\n' "$hp"
  printf 'home:     %s\n' "$GFLOW_STATE_DIR"
  printf 'output:   %s\n' "$OUTPUT_DIR"
  printf 'backup:   %s\n' "$BACKUP_DIR"
  printf 'token:    %s (run: gcage gflow key)\n' "$token_set"
  printf 'browser:  %s\n' "$(browser_status)"
  if [ -x "$GFLOW_BIN" ]; then
    printf 'binary:   %s\n' "$GFLOW_BIN"
  else
    printf 'binary:   MISSING (%s)\n' "$GFLOW_BIN"
  fi
}

cmd_url() {
  ensure_config
  printf 'http://127.0.0.1:%s\n' "$(host_port)"
}

cmd_key() {
  ensure_config
  local val
  val="$(read_env_val GFLOW_CLI_DAEMON_TOKEN || true)"
  if [ -z "$val" ]; then
    val="$(read_env_val PROXY_API_KEY || true)"
  fi
  [ -n "$val" ] || { error "no token configured in $ENV_FILE"; return 1; }
  printf '%s\n' "$val"
}

ensure_desktop_login_prompt() {
  local display_ctl="${GFLOW_DISPLAY_CTL:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/display-ctl.sh}"
  local display_state="unavailable" desktop_url="" status_out=""

  if [ -x "$display_ctl" ]; then
    status_out="$("$display_ctl" status 2>/dev/null || true)"
    if ! printf '%s\n' "$status_out" | grep -q 'running' || ! printf '%s\n' "$status_out" | grep -q 'noVNC Web UI : http'; then
      info "virtual desktop is not running; starting display service..."
      if ! "$display_ctl" start >/dev/null 2>&1; then
        warn "could not start virtual desktop; run 'gcage display start' and 'gcage display logs'"
      fi
      status_out="$("$display_ctl" status 2>/dev/null || true)"
    fi
    if printf '%s\n' "$status_out" | grep -q 'running'; then
      display_state="running"
    else
      display_state="stopped"
    fi
    desktop_url="$("$display_ctl" url 2>/dev/null | tail -n 1 || true)"
  else
    warn "display controller not found at $display_ctl"
  fi

  printf '\n'
  printf '  Glasscage Virtual Desktop  [gflow login]\n'
  printf '  ──────────────────────────────────────────────────────────\n'
  if [ -n "$desktop_url" ]; then
    printf '  Open URL   : %s\n' "$desktop_url"
  else
    printf '  Open URL   : unavailable (run: gcage display start && gcage display url)\n'
  fi
  printf '  Desktop    : %s (DISPLAY=%s, noVNC token-auth)\n' "$display_state" "${DISPLAY:-:99}"
  printf '  Next step  : Open the URL above in your browser to sign in to Google Flow.\n'
  printf '  Upload OK  : For local image/video uploads, accept Flow'\''s one-time upload-terms dialog\n'
  printf '               (or run '\''gcage gflow cli auth accept-upload-terms'\'' once as the owner).\n'
  printf '  Switch     : Run '\''gcage gflow logout'\'' first to switch Google accounts (or pass --profile <name>).\n'
  printf '\n'
}

cmd_login() {
  local arg rc=0
  for arg in "$@"; do
    case "$arg" in
      -h|--help)
        ensure_config
        load_env
        exec "$GFLOW_BIN" auth login "$@"
        ;;
    esac
  done
  ensure_config
  load_env
  export DISPLAY="${DISPLAY:-:99}"
  ensure_desktop_login_prompt
  info "browser: $(browser_status)"
  "$GFLOW_BIN" auth login "$@" || rc=$?
  do_backup >/dev/null 2>&1 || true
  return "$rc"
}

cmd_logout() {
  local arg rc=0
  for arg in "$@"; do
    case "$arg" in
      -h|--help)
        ensure_config
        load_env
        exec "$GFLOW_BIN" auth logout "$@"
        ;;
    esac
  done
  ensure_config
  load_env
  "$GFLOW_BIN" auth logout "$@" || rc=$?
  do_backup >/dev/null 2>&1 || true
  return "$rc"
}

cmd_rotate() {
  ensure_config
  local was_running=0 token
  pid_alive "$PID_FILE" "gflow" && was_running=1
  token="$(gen_token)"
  set_env_val GFLOW_CLI_DAEMON_TOKEN "$token"
  set_env_val PROXY_API_KEY "$token"
  do_backup >/dev/null 2>&1 || true
  if [ "$was_running" = "1" ]; then
    cmd_stop >/dev/null
    cmd_start >/dev/null
  fi
  printf '%s\n' "$token"
}

cmd_update() {
  if ! command -v uv >/dev/null 2>&1; then
    error "uv not found"
    return 1
  fi
  if [ ! -x "$GFLOW_VENV_PY" ]; then
    error "gflow venv not found at $GFLOW_VENV_PY"
    return 1
  fi
  local was_running=0
  pid_alive "$PID_FILE" "gflow" && was_running=1
  info "upgrading gflow-cli[chain,tts] in /opt/gflow..."
  uv pip install --python "$GFLOW_VENV_PY" -U "gflow-cli[chain,tts]" || return 1
  if [ "$was_running" = "1" ]; then
    cmd_stop
    cmd_start
  fi
  cmd_version
}

cmd_version() {
  if [ -x "$GFLOW_BIN" ]; then
    "$GFLOW_BIN" --version
  else
    error "gflow binary not found at $GFLOW_BIN"
    return 1
  fi
}

cmd_logs() {
  mkdir -p "$LOG_DIR"
  touch "$LOG_FILE"
  case "${1:-}" in
    tail|-f|--follow) tail -n 50 -f "$LOG_FILE" ;;
    *) tail -n 100 "$LOG_FILE" ;;
  esac
}

cmd_mcp() {
  ensure_config
  local hp
  hp="$(host_port)"
  cat <<EOF
{
  "mcpServers": {
    "gflow": {
      "type": "http",
      "url": "http://127.0.0.1:${hp}/mcp",
      "headers": {
        "Authorization": "Bearer <output of: gcage gflow key>"
      }
    }
  }
}
EOF
}

cmd_sync_loop() {
  while true; do
    sleep 60
    do_backup >/dev/null 2>&1 || true
  done
}

usage() {
  cat <<'EOF'
Usage: gflow-ctl.sh <command> [args...]

Commands:
  start | stop | restart   Manage the gflow serve daemon
  status                   Show state, bound port, URLs, browser & backup paths
  url                      Print the host gateway URL
  port                     Print the active container port
  key | apikey             Print the daemon bearer token (GFLOW_CLI_DAEMON_TOKEN)
  rotate                   Rotate the daemon bearer token and restart if running
  update                   Upgrade gflow-cli[chain,tts] via uv
  version                  Print installed gflow-cli version
  backup | restore [--force]  Snapshot/restore state & pruned profile dirs
  logs [tail|-f]           Show or follow gflow logs
  home                     Print GFLOW_CLI_HOME (~/.gflow)
  login [args...]          Open interactive Google Flow sign-in on DISPLAY=:99
  logout [args...]         Remove a saved Google Flow session (to switch accounts)
  doctor [args...]         Run gflow doctor + browser availability check
  credits [args...]        Show Google Flow credits
  mcp                      Print MCP HTTP server JSON config snippet
  cli <args...>            Run arbitrary gflow CLI command with env loaded
EOF
}

action="${1:-status}"
shift || true

case "$action" in
  start)    cmd_start ;;
  stop)     cmd_stop ;;
  restart)  cmd_stop; cmd_start ;;
  status)   cmd_status ;;
  url)      cmd_url ;;
  port)     active_port ;;
  key|apikey) cmd_key ;;
  rotate)   cmd_rotate ;;
  update)   cmd_update ;;
  version)  cmd_version ;;
  backup)   do_backup && info "backed up state to $BACKUP_DIR" ;;
  restore)
    force=0
    [ "${1:-}" = "--force" ] && force=1
    if do_restore "$force"; then
      info "restored state from $BACKUP_DIR"
    else
      warn "nothing restored from $BACKUP_DIR"
    fi
    ;;
  logs)     cmd_logs "${1:-}" ;;
  home)     printf '%s\n' "$GFLOW_STATE_DIR" ;;
  login)    cmd_login "$@" ;;
  logout)   cmd_logout "$@" ;;
  doctor)
    ensure_config
    load_env
    info "browser: $(browser_status)"
    exec "$GFLOW_BIN" doctor "$@"
    ;;
  credits)
    ensure_config
    load_env
    if [ $# -eq 0 ]; then
      exec "$GFLOW_BIN" credits list
    fi
    exec "$GFLOW_BIN" credits "$@"
    ;;
  mcp)      cmd_mcp ;;
  cli)
    ensure_config
    load_env
    exec "$GFLOW_BIN" "$@"
    ;;
  __sync-loop) cmd_sync_loop ;;
  __pick-port) pick_container_port "${1:-$BASE_PORT}" "${2:-$PORT_MAX}" ;;
  -h|--help|help) usage ;;
  *)
    error "unknown command: $action"
    usage >&2
    exit 1
    ;;
esac
