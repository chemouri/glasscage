#!/bin/bash
# Generic controller for desktop (GUI / Electron) apps running inside the
# devcontainer on the virtual display. trae-ide is the first registered
# app; adding another desktop app = one file in scripts/desktop-apps/<app>.conf
# plus an INSTALL_<APP> switch in .devcontainer/tools.env - NOT a copy of this
# engine. See docs/references/desktop-apps.md.
#
# Runs INSIDE the devcontainer. Called on every container start by
# startup.d/39-desktop.sh, and by hand via `devc desktop <app> <cmd>`
# (per-app shims like scripts/trae-ide-ctl.sh also work - they just exec
# this script with the app name).
#
# Display stack (scripts/display-ctl.sh): Xvfb :99, x11vnc 127.0.0.1:5900,
# the tokenized noVNC link from `gcage display url`. Apps that speak CDP get
# --remote-debugging-address=127.0.0.1 --remote-debugging-port=$DESKTOP_CDP_PORT
# (loopback only). Humans drive the app through noVNC; automation through CDP.
#
# App definition (scripts/desktop-apps/<app>.conf, sourced by load_app):
#   DESKTOP_INSTALL_DIR   install root (default /opt/<app>)
#   DESKTOP_BIN           binary (default $DESKTOP_INSTALL_DIR/<app>)
#   DESKTOP_LINK          PATH symlink (default /usr/local/bin/<app>)
#   DESKTOP_CONFIG_DIR    state dir that IS the login (default ~/.config/<App>)
#   DESKTOP_DATA_DIR      optional second state dir (e.g. ~/.trae)
#   DESKTOP_EXTRA_DIRS    optional array of "<label>:<dir>" pairs for extra state dirs
#   DESKTOP_CDP_PORT      if set and DESKTOP_ELECTRON=1, pass CDP flags
#   DESKTOP_ELECTRON      1 -> add --no-sandbox --disable-gpu --disable-dev-shm-usage --enable-unsafe-swiftshader
#   DESKTOP_ARGS          extra args (string, word-split)
#   DESKTOP_AUTOSTART     0/1 (default 1) - launch on `ensure`
#   DESKTOP_VERSION_FILE / DESKTOP_VERSION_JQ   version source (never run the
#                         binary for --version: Electron builds hang on it)
#   DESKTOP_LOGIN_NOTE    extra text for the `login` command
#   optional hooks (name has '-' -> '_'): desktop_seed_<app>() run on every
#   ensure/start (enforce privacy settings etc.), desktop_update_<app>()
#   for the `update` command (download + sha256 + swap, like the Dockerfile
#   layer).
#
# Layout per app: work dir + logs + backup at /scratchpad/<app>/,
# pid files in /shared/logs/desktop-<app>*.pid. The 120s sync loop mirrors
# the config/data dirs into /scratchpad/<app>/backup/ (layout: config/...,
# home/...), interchangeable with the host-side secrets seam
# (scripts/_secret_paths.sh - add the app's paths there too).
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPS_DIR="$SCRIPT_DIR/desktop-apps"
DISPLAY_NUM="${DISPLAY_NUM:-:99}"
NOVNC_PORT="${NOVNC_PORT:-7900}"
NOVNC_HINT="gcage display url  (tokenized noVNC on :${NOVNC_PORT})"
SYNC_INTERVAL="${DESKTOP_SYNC_INTERVAL:-120}"
BACKUP_MAX_BYTES="${DESKTOP_BACKUP_MAX_BYTES:-8388608}"
HEAL="${DESKTOP_HEAL:-1}"
HEAL_MAX="${DESKTOP_HEAL_MAX:-5}"
HEAL_STABLE="${DESKTOP_HEAL_STABLE:-10}"
# Safe defaults so usage() works before any app is loaded (set -u).
APP="${APP:-}"
CDP_PORT="${CDP_PORT:-0}"

# Chromium/Electron/OpenCode profile dirs that are re-derivable - never backed up.
PRUNE_NAMES=(Cache "Code Cache" CachedData CachedProfilesData CachedConfigurations \
  GPUCache DawnGraphiteCache DawnWebGPUCache logs log crash_dumps Crashpad \
  "Service Worker" workspaceStorage History blob-storage blob_storage \
  "Shared Dictionary" Dictionaries monitor node_modules free-auto-analytics)

info() { echo "[desktop:$APP] $*"; }
warn() { echo "[desktop:$APP] WARN: $*" >&2; }
err()  { echo "[desktop:$APP] ERROR: $*" >&2; }

list_apps() {
  local f
  for f in "$APPS_DIR"/*.conf; do
    [ -e "$f" ] && basename "$f" .conf
  done
}

# load_app <name> - source its conf and apply defaults. Sets APP + all
# DESKTOP_* vars plus derived paths.
load_app() {
  APP="$1"
  local conf="$APPS_DIR/$APP.conf"
  [ -f "$conf" ] || { err "unknown desktop app: $APP (no $conf)"; return 1; }
  DESKTOP_EXTRA_DIRS=()
  # shellcheck disable=SC1090
  . "$conf"
  APP_SUFFIX="$(printf '%s' "$APP" | tr '-' '_')"
  DESKTOP_INSTALL_DIR="${DESKTOP_INSTALL_DIR:-/opt/$APP}"
  DESKTOP_BIN="${DESKTOP_BIN:-$DESKTOP_INSTALL_DIR/$APP}"
  DESKTOP_LINK="${DESKTOP_LINK:-/usr/local/bin/$APP}"
  DESKTOP_CONFIG_DIR="${DESKTOP_CONFIG_DIR:-$HOME/.config/$APP}"
  DESKTOP_DATA_DIR="${DESKTOP_DATA_DIR:-}"
  DESKTOP_CDP_PORT="${DESKTOP_CDP_PORT:-}"
  DESKTOP_WEBKIT_INSPECTOR_PORT="${DESKTOP_WEBKIT_INSPECTOR_PORT:-}"
  DESKTOP_MARIONETTE_PORT="${DESKTOP_MARIONETTE_PORT:-}"
  DESKTOP_ELECTRON="${DESKTOP_ELECTRON:-1}"
  DESKTOP_ARGS="${DESKTOP_ARGS:-}"
  DESKTOP_AUTOSTART="${DESKTOP_AUTOSTART:-1}"
  DESKTOP_DISPLAY_NAME="${DESKTOP_DISPLAY_NAME:-$APP}"
  DESKTOP_URL_PROTOCOL="${DESKTOP_URL_PROTOCOL:-}"
  DESKTOP_VERSION_FILE="${DESKTOP_VERSION_FILE:-}"
  DESKTOP_VERSION_JQ="${DESKTOP_VERSION_JQ:-.version}"
  DESKTOP_LOGIN_NOTE="${DESKTOP_LOGIN_NOTE:-}"
  CDP_PORT="${DESKTOP_CDP_PORT:-0}"
  CDP_URL="http://127.0.0.1:${CDP_PORT}"
  SCRATCH_DIR="${DESKTOP_SCRATCH_DIR:-/scratchpad/$APP}"
  LOG_DIR="$SCRATCH_DIR/logs"
  LOG_FILE="$LOG_DIR/desktop-$APP.log"
  HEAL_LOG="$LOG_DIR/desktop-$APP-heal.log"
  BACKUP_DIR="$SCRATCH_DIR/backup"
  PID_FILE="/shared/logs/desktop-$APP.pid"
  EXIT_FILE="/shared/logs/desktop-$APP.exit"
  STOPPED_FLAG="/shared/logs/desktop-$APP.stopped"
  SYNC_PID_FILE="/shared/logs/desktop-$APP-sync.pid"
  return 0
}

ensure_dirs() {
  mkdir -p "$SCRATCH_DIR" "$LOG_DIR" "$BACKUP_DIR" "$DESKTOP_CONFIG_DIR" 2>/dev/null || true
  [ -n "$DESKTOP_DATA_DIR" ] && mkdir -p "$DESKTOP_DATA_DIR" 2>/dev/null || true
  local entry dir
  for entry in ${DESKTOP_EXTRA_DIRS[@]+"${DESKTOP_EXTRA_DIRS[@]}"}; do
    dir="${entry#*:}"
    [ -n "$dir" ] && mkdir -p "$dir" 2>/dev/null || true
  done
  chmod 700 "$BACKUP_DIR" 2>/dev/null || true
}

# --- optional per-app hooks ---------------------------------------------------

seed_hook() {
  local fn="desktop_seed_$APP_SUFFIX"
  if declare -f "$fn" >/dev/null 2>&1; then "$fn"; fi
}

update_hook() {
  local fn="desktop_update_$APP_SUFFIX"
  if declare -f "$fn" >/dev/null 2>&1; then "$fn"; return; fi
  warn "no update flow defined for $APP (define desktop_update_$APP_SUFFIX in $APPS_DIR/$APP.conf)"
  return 1
}

# --- backup / restore --------------------------------------------------------

backup_sources() {
  local prune=() p entry dir
  for p in "${PRUNE_NAMES[@]}"; do
    [ ${#prune[@]} -gt 0 ] && prune+=(-o)
    prune+=(-name "$p")
  done
  { find "$DESKTOP_CONFIG_DIR" \( "${prune[@]}" \) -prune -o \
      -type f ! -name 'code.lock' ! -name 'DevToolsActivePort' \
      ! -name 'Singleton*' ! -name '.org.chromium.Chromium.*' -print0 2>/dev/null
    if [ -n "$DESKTOP_DATA_DIR" ]; then
      find "$DESKTOP_DATA_DIR" \( "${prune[@]}" \) -prune -o \
        -type f ! -name '*-wal' ! -name '*-shm' ! -name '*-journal' -print0 2>/dev/null
    fi
    for entry in ${DESKTOP_EXTRA_DIRS[@]+"${DESKTOP_EXTRA_DIRS[@]}"}; do
      dir="${entry#*:}"
      [ -n "$dir" ] && [ -d "$dir" ] || continue
      find "$dir" \( "${prune[@]}" \) -prune -o \
        -type f ! -name '*-wal' ! -name '*-shm' ! -name '*-journal' -print0 2>/dev/null
    done
  }
}

map_src_to_backup_rel() {
  local src="$1" entry label dir
  case "$src" in
    "$DESKTOP_CONFIG_DIR"/*) printf 'config/%s' "${src#"$DESKTOP_CONFIG_DIR"/}"; return 0 ;;
    "$DESKTOP_DATA_DIR"/*)   [ -n "$DESKTOP_DATA_DIR" ] && { printf 'home/%s' "${src#"$DESKTOP_DATA_DIR"/}"; return 0; } ;;
  esac
  for entry in ${DESKTOP_EXTRA_DIRS[@]+"${DESKTOP_EXTRA_DIRS[@]}"}; do
    label="${entry%%:*}"
    dir="${entry#*:}"
    if [ -n "$label" ] && [ -n "$dir" ] && [[ "$src" == "$dir"/* ]]; then
      printf '%s/%s' "$label" "${src#"$dir"/}"
      return 0
    fi
  done
  return 1
}

map_backup_rel_to_dst() {
  local rel="$1" entry label dir
  case "$rel" in
    config/*) printf '%s/%s' "$DESKTOP_CONFIG_DIR" "${rel#config/}"; return 0 ;;
    home/*)   [ -n "$DESKTOP_DATA_DIR" ] && { printf '%s/%s' "$DESKTOP_DATA_DIR" "${rel#home/}"; return 0; } ;;
  esac
  for entry in ${DESKTOP_EXTRA_DIRS[@]+"${DESKTOP_EXTRA_DIRS[@]}"}; do
    label="${entry%%:*}"
    dir="${entry#*:}"
    if [ -n "$label" ] && [ -n "$dir" ] && [[ "$rel" == "$label"/* ]]; then
      printf '%s/%s' "$dir" "${rel#"$label"/}"
      return 0
    fi
  done
  return 1
}

do_backup() {
  ensure_dirs
  local src dst rel copied=0 sz
  while IFS= read -r -d '' src; do
    sz="$(stat -c %s "$src" 2>/dev/null)" || continue
    [ "$sz" -le "$BACKUP_MAX_BYTES" ] || continue
    rel="$(map_src_to_backup_rel "$src")" || continue
    dst="$BACKUP_DIR/$rel"
    mkdir -p "$(dirname "$dst")" 2>/dev/null || continue
    cmp -s "$src" "$dst" 2>/dev/null && continue
    cp -p "$src" "$dst" 2>/dev/null || continue
    if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
    copied=$((copied + 1))
  done < <(backup_sources)
  echo "$copied"
}

# force=1 overwrites what's live; otherwise only missing files are filled in,
# which is what a fresh container (empty volume) needs and what must never
# clobber a newer live login.
do_restore() {
  local force="${1:-0}" src dst rel restored=0
  ensure_dirs
  [ -d "$BACKUP_DIR" ] || { echo 0; return; }
  while IFS= read -r -d '' src; do
    rel="${src#"$BACKUP_DIR"/}"
    dst="$(map_backup_rel_to_dst "$rel")" || continue
    if [ -f "$dst" ] && [ "$force" != "1" ]; then continue; fi
    mkdir -p "$(dirname "$dst")" 2>/dev/null || continue
    cp -p "$src" "$dst" 2>/dev/null || continue
    if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
    restored=$((restored + 1))
  done < <(find "$BACKUP_DIR" -type f ! -name 'code.lock' ! -name 'DevToolsActivePort' ! -name 'Singleton*' ! -name '.org.chromium.Chromium.*' -print0 2>/dev/null)
  echo "$restored"
}

# --- background snapshot loop ------------------------------------------------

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
  if command -v setsid >/dev/null 2>&1; then
    setsid "$0" "$APP" __sync-loop </dev/null >/dev/null 2>&1 &
  else
    nohup "$0" "$APP" __sync-loop </dev/null >/dev/null 2>&1 &
  fi
}

stop_sync() {
  sync_running && kill "$(cat "$SYNC_PID_FILE" 2>/dev/null)" 2>/dev/null
  rm -f "$SYNC_PID_FILE"
}

heal_log() {
  printf '[%s] %s\n' "$(date -Is 2>/dev/null || date)" "$*" >> "$HEAL_LOG" 2>/dev/null || true
}

cmd_sync_loop() {
  local restarts=0 stable=0
  load_app "$APP" || exit 1
  ensure_dirs
  echo $$ > "$SYNC_PID_FILE"
  trap 'rm -f "$SYNC_PID_FILE"' EXIT
  while sleep "$SYNC_INTERVAL"; do
    do_backup >/dev/null 2>&1 || true
    # Only auto-heal when an app was started (PID_FILE present) and did not
    # stop/close cleanly (exit 0 = user closed window; non-zero = crash).
    [ "$HEAL" = "1" ] && [ -f "$PID_FILE" ] && [ -x "$DESKTOP_BIN" ] || continue
    if is_running; then
      stable=$((stable + 1))
      if [ "$stable" -ge "$HEAL_STABLE" ] && [ "$restarts" -gt 0 ]; then
        heal_log "stable for $stable checks - restart budget reset"
        restarts=0
      fi
      continue
    fi
    if [ -f "$STOPPED_FLAG" ]; then
      continue
    fi
    if [ -f "$EXIT_FILE" ] && [ "$(cat "$EXIT_FILE" 2>/dev/null || true)" = "0" ]; then
      continue
    fi
    stable=0
    if [ "$restarts" -ge "$HEAL_MAX" ]; then
      continue
    fi
    restarts=$((restarts + 1))
    local exit_rc
    exit_rc="$(cat "$EXIT_FILE" 2>/dev/null || echo unknown)"
    heal_log "$APP crashed (exit=$exit_rc) - restarting (attempt $restarts/$HEAL_MAX)"
    if do_launch >>"$HEAL_LOG" 2>&1; then
      heal_log "restarted, pid $(cat "$PID_FILE" 2>/dev/null)"
    elif [ "$restarts" -ge "$HEAL_MAX" ]; then
      heal_log "gave up after $HEAL_MAX attempts - see $LOG_FILE, then run 'devc desktop $APP start'"
    fi
  done
}

# --- process control ----------------------------------------------------------

is_running() {
  local pid
  if [ -f "$PID_FILE" ]; then
    pid="$(cat "$PID_FILE" 2>/dev/null)"
    [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && return 0
  fi
  pgrep -f "^$DESKTOP_BIN" >/dev/null 2>&1 || pgrep -x "$(basename "$DESKTOP_BIN")" >/dev/null 2>&1
}

app_version() {
  if [ -n "$DESKTOP_VERSION_FILE" ] && [ -f "$DESKTOP_VERSION_FILE" ] && command -v jq >/dev/null 2>&1; then
    jq -r "$DESKTOP_VERSION_JQ // \"unknown\"" "$DESKTOP_VERSION_FILE" 2>/dev/null
  elif [ -x "$DESKTOP_BIN" ]; then
    echo "installed (no version file configured)"
  else
    echo "not installed"
  fi
}

cdp_version() {
  [ "$CDP_PORT" = "0" ] && return 0
  curl -fsS --max-time 3 "$CDP_URL/json/version" 2>/dev/null | jq -r '.Browser // empty' 2>/dev/null
}

# Source optional provider/secret .env files dropped into $BACKUP_DIR/env/*.env
# or $DESKTOP_CONFIG_DIR/*.env before starting the desktop app (adapted from
# OpenWork's start-daytona-electron.sh /daytona-secrets/*.env pattern).
source_app_secret_envs() {
  local env_file
  shopt -s nullglob
  for env_file in "$BACKUP_DIR"/env/*.env "$DESKTOP_CONFIG_DIR"/*.env ${DESKTOP_DATA_DIR:+"$DESKTOP_DATA_DIR"/*.env}; do
    if [ -f "$env_file" ]; then
      set -a
      # shellcheck disable=SC1090
      . "$env_file"
      set +a
    fi
  done
  shopt -u nullglob
}

# Propagate the system/Glassgate CA bundle into desktop (Electron/Node/Python/curl)
# child processes when present, preserving any explicit overrides.
export_ca_bundle_env() {
  local ca_bundle="/etc/ssl/certs/ca-certificates.crt"
  if [ -f "$ca_bundle" ]; then
    export SSL_CERT_FILE="${SSL_CERT_FILE:-$ca_bundle}"
    export NODE_EXTRA_CA_CERTS="${NODE_EXTRA_CA_CERTS:-$ca_bundle}"
    export REQUESTS_CA_BUNDLE="${REQUESTS_CA_BUNDLE:-$ca_bundle}"
    export CURL_CA_BUNDLE="${CURL_CA_BUNDLE:-$ca_bundle}"
  fi
}

do_launch() {
  ensure_dirs
  # Remove stale Chromium Singleton* locks left after an unclean container stop.
  if [ "$DESKTOP_ELECTRON" = "1" ] && ! is_running; then
    rm -f "$DESKTOP_CONFIG_DIR"/Singleton* 2>/dev/null || true
  fi
  rm -f "$STOPPED_FLAG" "$EXIT_FILE" 2>/dev/null || true
  seed_hook
  source_app_secret_envs
  export_ca_bundle_env
  if [ -x "$SCRIPT_DIR/display-ctl.sh" ]; then
    "$SCRIPT_DIR/display-ctl.sh" start >/dev/null 2>&1 || warn "display-ctl start failed - is Xvfb up?"
  fi
  [ -n "${DISPLAY:-}" ] || export DISPLAY="$DISPLAY_NUM"
  local dbus_sock="/shared/logs/dbus-session.sock"
  local xdg_rt
  xdg_rt="/tmp/xdg-runtime-$(id -un 2>/dev/null || echo vscode)"
  mkdir -p "$xdg_rt" 2>/dev/null && chmod 700 "$xdg_rt" 2>/dev/null || true
  export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-$xdg_rt}"
  if [ -S "$dbus_sock" ]; then
    export DBUS_SESSION_BUS_ADDRESS="unix:path=$dbus_sock"
  fi
  export GTK_MODULES="${GTK_MODULES:-gail:atk-bridge}"
  export GTK_A11Y="${GTK_A11Y:-atk}"
  export QT_ACCESSIBILITY="${QT_ACCESSIBILITY:-1}"
  export ACCESSIBILITY_ENABLED="${ACCESSIBILITY_ENABLED:-1}"
  local args=()
  if [ "$DESKTOP_ELECTRON" = "1" ]; then
    export ELECTRON_DISABLE_SANDBOX=1
    args+=(--no-sandbox --disable-gpu --disable-dev-shm-usage --enable-unsafe-swiftshader)
    [ -S "$dbus_sock" ] && args+=(--password-store=gnome-libsecret)
  fi
  [ -n "$DESKTOP_CDP_PORT" ] && args+=(--remote-debugging-address=127.0.0.1 --remote-debugging-port="$DESKTOP_CDP_PORT")
  [ -n "$DESKTOP_WEBKIT_INSPECTOR_PORT" ] && export WEBKIT_INSPECTOR_HTTP_SERVER="127.0.0.1:${DESKTOP_WEBKIT_INSPECTOR_PORT}"
  [ -n "$DESKTOP_MARIONETTE_PORT" ] && args+=(--marionette)
  if [ -n "$DESKTOP_ARGS" ]; then
    local -a _desktop_extra_args=()
    read -r -a _desktop_extra_args <<< "$DESKTOP_ARGS"
    args+=("${_desktop_extra_args[@]}")
  fi
  info "launching $APP on DISPLAY=$DISPLAY_NUM${DESKTOP_CDP_PORT:+ (CDP $CDP_URL)} ..."
  # Raise soft nofile limit (Docker often defaults to 1024, which triggers
  # Chromium ERR_INSUFFICIENT_RESOURCES on multi-window Electron apps), and
  # setsid + wrapper so the app survives docker exec teardown while recording
  # its exit code (0 = user closed window cleanly; non-zero = crash -> heal).
  ( cur_h="$(ulimit -Hn 2>/dev/null || echo 0)"
    if [ "$cur_h" = "unlimited" ] || [ "${cur_h:-0}" -ge 65536 ]; then
      ulimit -Sn 65536 2>/dev/null || true
    elif [ "${cur_h:-0}" -gt 1024 ]; then
      ulimit -Sn "$cur_h" 2>/dev/null || true
    fi
    setsid bash -c '
      pid_file="$1" exit_file="$2" log_file="$3" disp="$4" bin="$5"
      shift 5
      DISPLAY="$disp" "$bin" "$@" </dev/null >>"$log_file" 2>&1 &
      child=$!
      echo "$child" > "$pid_file"
      wait "$child"
      echo "$?" > "$exit_file"
    ' _ "$PID_FILE" "$EXIT_FILE" "$LOG_FILE" "$DISPLAY_NUM" "$DESKTOP_BIN" ${args[@]+"${args[@]}"} </dev/null >/dev/null 2>&1 & )
  local i ver=""
  for i in $(seq 1 30); do
    sleep 1
    if [ "$CDP_PORT" != "0" ]; then
      ver="$(cdp_version)"
      [ -n "$ver" ] && break
    fi
    [ -s "$PID_FILE" ] && is_running && [ "$CDP_PORT" = "0" ] && break
    if [ -f "$EXIT_FILE" ]; then
      err "process died (exit $(cat "$EXIT_FILE" 2>/dev/null)) - see $LOG_FILE"
      return 1
    fi
  done
  if [ "$CDP_PORT" = "0" ]; then
    info "started (pid $(cat "$PID_FILE" 2>/dev/null))"
  elif [ -n "$ver" ]; then
    info "started (pid $(cat "$PID_FILE" 2>/dev/null)), CDP: $ver"
  else
    warn "CDP not answering on $CDP_URL yet - check $LOG_FILE (the app may still be starting)"
  fi
  return 0
}

cmd_start() {
  ensure_dirs
  if [ ! -x "$DESKTOP_BIN" ]; then
    err "binary missing at $DESKTOP_BIN - rebuild the image (INSTALL_$(printf '%s' "${APP^^}" | tr '-' '_')=1) or define desktop_update_$APP_SUFFIX"
    return 1
  fi
  if is_running; then
    seed_hook
    info "already running (pid $(cat "$PID_FILE" 2>/dev/null))"
  else
    do_launch || return 1
  fi
  do_backup >/dev/null
  start_sync
  return 0
}

cmd_stop() {
  ensure_dirs
  touch "$STOPPED_FLAG" 2>/dev/null || true
  echo "0" > "$EXIT_FILE" 2>/dev/null || true
  stop_sync
  if is_running; then
    info "stopping $APP..."
    local pid i
    pid="$(cat "$PID_FILE" 2>/dev/null)"
    [ -n "$pid" ] && kill "$pid" 2>/dev/null
    pkill -f "^$DESKTOP_BIN" 2>/dev/null
    pkill -x "$(basename "$DESKTOP_BIN")" 2>/dev/null
    for i in $(seq 1 12); do
      is_running || break
      sleep 0.5
    done
    if is_running; then
      pkill -9 -f "^$DESKTOP_BIN" 2>/dev/null
      pkill -9 -x "$(basename "$DESKTOP_BIN")" 2>/dev/null
      sleep 0.5
    fi
    # Clean up any bundled sidecars (e.g. opencode/opencode2 under /opt/openwork)
    # that may have inherited the DevTools listening fd and would otherwise block
    # re-binding DESKTOP_CDP_PORT on immediate restart.
    [ -n "$DESKTOP_INSTALL_DIR" ] && pkill -f "^$DESKTOP_INSTALL_DIR/" 2>/dev/null || true
    sleep 0.3
    rm -f "$PID_FILE"
    info "stopped"
  else
    rm -f "$PID_FILE"
    info "not running"
  fi
  do_backup >/dev/null
}

cmd_ensure() {
  ensure_dirs
  local restored
  restored="$(do_restore 0)"
  [ "${restored:-0}" -gt 0 ] && info "restored $restored file(s) from $BACKUP_DIR"
  if [ ! -x "$DESKTOP_BIN" ]; then
    warn "binary missing at $DESKTOP_BIN (image has INSTALL_$(printf '%s' "${APP^^}" | tr '-' '_')=0, or not built yet)"
  fi
  seed_hook
  do_backup >/dev/null
  start_sync
  if [ "$DESKTOP_AUTOSTART" = "1" ]; then
    cmd_start || warn "autostart failed - start it later with 'devc desktop $APP start'"
  fi
  print_banner
}

print_banner() {
  info "$APP $(app_version)"
  info "binary    : $DESKTOP_LINK -> $DESKTOP_BIN"
  info "config    : $DESKTOP_CONFIG_DIR   (named volume - the login lives here)"
  [ -n "$DESKTOP_DATA_DIR" ] && info "data      : $DESKTOP_DATA_DIR   (named volume)"
  info "work dir  : $SCRATCH_DIR"
  info "logs      : $LOG_DIR  (app log: $LOG_FILE)"
  info "backup    : $BACKUP_DIR   (survives rebuild and destroy)"
  if is_running; then
    info "process   : running (pid $(cat "$PID_FILE" 2>/dev/null)) on DISPLAY=$DISPLAY_NUM"
  else
    info "process   : not running - 'devc desktop $APP start'"
  fi
  info "human UI  : $NOVNC_HINT"
  [ "$CDP_PORT" != "0" ] && info "automation: CDP $CDP_URL/json/version (loopback only)"
}

cmd_status() {
  info "installed : $(app_version) at $DESKTOP_BIN"
  info "config    : $DESKTOP_CONFIG_DIR ($(find "$DESKTOP_CONFIG_DIR" -type f 2>/dev/null | wc -l) file(s))"
  [ -n "$DESKTOP_DATA_DIR" ] && info "data      : $DESKTOP_DATA_DIR ($(find "$DESKTOP_DATA_DIR" -type f 2>/dev/null | wc -l) file(s))"
  info "work dir  : $SCRATCH_DIR"
  info "logs      : $LOG_DIR"
  info "backup    : $BACKUP_DIR ($(find "$BACKUP_DIR" -type f 2>/dev/null | wc -l) file(s))$(sync_running && echo ' [auto-sync running]')"
  if is_running; then
    info "process   : running (pid $(cat "$PID_FILE" 2>/dev/null)) on DISPLAY=${DISPLAY:-$DISPLAY_NUM}"
  elif [ -f "$EXIT_FILE" ] && [ "$(cat "$EXIT_FILE" 2>/dev/null || true)" = "0" ]; then
    info "process   : closed cleanly (exit 0; won't auto-reopen)"
  else
    info "process   : not running"
  fi
  local cdp
  cdp="$(cdp_version)"
  if [ "$CDP_PORT" != "0" ]; then
    if [ -n "$cdp" ]; then info "CDP       : $CDP_URL/json/version -> $cdp"
    else info "CDP       : $CDP_URL not answering"; fi
  fi
  info "human UI  : $NOVNC_HINT"
  [ -s "$HEAL_LOG" ] && info "last heal : $(tail -1 "$HEAL_LOG")"
  if [ -s "$DESKTOP_CONFIG_DIR/Cookies" ] \
    || [ -s "$DESKTOP_CONFIG_DIR/User/globalStorage/state.vscdb" ] \
    || [ -s "$DESKTOP_CONFIG_DIR/openwork-server-tokens.json" ] \
    || { [ -n "$DESKTOP_DATA_DIR" ] && { [ -s "$DESKTOP_DATA_DIR/tokens.json" ] || [ -s "$DESKTOP_DATA_DIR/runtime.sqlite" ]; }; } \
    || [ -n "$(find "$DESKTOP_CONFIG_DIR" -name '*.vscdb' -size +0 2>/dev/null | head -1)" ]; then
    info "auth      : profile present in $DESKTOP_CONFIG_DIR (sign in via noVNC if the app asks)"
  else
    warn "auth      : no login state yet - run 'devc desktop $APP login' and sign in via noVNC"
  fi
}

# Login is the app's own GUI flow, driven through the noVNC desktop - there
# is no headless login path for desktop apps. `login` makes sure the app is
# running and prints the instructions.
cmd_login() {
  cmd_start || return 1
  local auth_url=""
  [ -x "$SCRIPT_DIR/display-ctl.sh" ] && auth_url="$("$SCRIPT_DIR/display-ctl.sh" url 2>/dev/null || true)"
  cat <<EOF
[desktop:$APP] Sign in inside the app window:
  1. Open the virtual desktop:  ${auth_url:-$(printf 'run `gcage display url`')}
     (on your host, the devcontainer publishes this port - same URL, host side)
  2. In the $APP window, use its normal sign-in flow.
$DESKTOP_LOGIN_NOTE
  3. Verify with 'gcage desktop $APP status'. Automation can drive the same
     session via CDP $CDP_URL (loopback only; use gcage exec/shell from the host).
EOF
  do_backup >/dev/null
}

cmd_open() {
  if [ -x "$SCRIPT_DIR/display-ctl.sh" ]; then
    "$SCRIPT_DIR/display-ctl.sh" url 2>/dev/null || echo "$NOVNC_HINT"
  else
    echo "$NOVNC_HINT"
  fi
  [ "$CDP_PORT" != "0" ] && echo "$CDP_URL/json/version"
}

# Hand a custom URI scheme callback (e.g. trae://..., openwork://...) to the app
# so OAuth / connect-link sign-in flows triggered in the desktop browser complete
# inside the running app instance. Uses start_new_session + close_fds via Python
# so PTY teardown never kills the callback launch.
cmd_open_url() {
  local uri="${1:-}"
  [ -n "$uri" ] || { err "open-url requires a URI argument"; return 1; }
  [ -x "$DESKTOP_BIN" ] || { err "not installed"; return 1; }
  ensure_dirs
  seed_hook
  source_app_secret_envs
  export_ca_bundle_env
  if [ -x "$SCRIPT_DIR/display-ctl.sh" ]; then
    "$SCRIPT_DIR/display-ctl.sh" start >/dev/null 2>&1 || true
  fi
  local dbus_sock="/shared/logs/dbus-session.sock"
  local xdg_rt
  xdg_rt="/tmp/xdg-runtime-$(id -un 2>/dev/null || echo vscode)"
  mkdir -p "$xdg_rt" 2>/dev/null && chmod 700 "$xdg_rt" 2>/dev/null || true
  export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-$xdg_rt}"
  [ -S "$dbus_sock" ] && export DBUS_SESSION_BUS_ADDRESS="unix:path=$dbus_sock"
  local args=()
  if [ "$DESKTOP_ELECTRON" = "1" ]; then
    export ELECTRON_DISABLE_SANDBOX=1
    args+=(--no-sandbox --disable-gpu --disable-dev-shm-usage --enable-unsafe-swiftshader)
    [ -S "$dbus_sock" ] && args+=(--password-store=gnome-libsecret)
    args+=(--open-url "$uri")
  else
    args+=("$uri")
  fi
  DISPLAY="${DISPLAY:-$DISPLAY_NUM}" python3 - "$LOG_FILE" "$DESKTOP_BIN" "${args[@]}" <<'PY'
import os, subprocess, sys
log_path, *cmd = sys.argv[1:]
with open(log_path, "ab", buffering=0) as log:
    subprocess.Popen(
        cmd,
        env=os.environ.copy(),
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        close_fds=True,
    )
PY
}

cmd_logs() {
  local sub="${1:-list}"; shift 2>/dev/null || true
  case "$sub" in
    dir|path) echo "$LOG_DIR" ;;
    clean) rm -f "$LOG_DIR"/*.log 2>/dev/null; info "cleared $LOG_DIR" ;;
    list|"")
      info "log dir : $LOG_DIR"
      ls -lt "$LOG_DIR" 2>/dev/null | sed "s/^/[desktop:$APP]   /"
      info "app log : $LOG_FILE (tail with: devc desktop $APP logs tail)"
      ;;
    tail) tail -n "${1:-50}" "$LOG_FILE" 2>/dev/null | sed "s/^/[desktop:$APP]   /" ;;
    *) err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

cmd_backup() {
  local n
  n="$(do_backup)"
  info "backed up ${n:-0} changed file(s) to $BACKUP_DIR"
}

cmd_restore() {
  if [ ! -d "$BACKUP_DIR" ] || [ -z "$(ls -A "$BACKUP_DIR" 2>/dev/null)" ]; then
    err "nothing to restore - $BACKUP_DIR is empty"
    return 1
  fi
  local n
  n="$(do_restore 1)"
  info "restored ${n:-0} file(s) from $BACKUP_DIR (overwriting live state)"
}

cmd_update() {
  local old new
  old="$(app_version)"
  info "updating $APP (current: $old)..."
  update_hook || { err "update failed"; return 1; }
  new="$(app_version)"
  info "installed $APP $new (was: $old)"
  if is_running; then
    cmd_stop
    cmd_start || true
  fi
  do_backup >/dev/null
}

usage() {
  cat <<EOF
Usage: desktop-ctl.sh list | status | ensure-all | <app> <command>

  list                 Registered desktop apps (scripts/desktop-apps/*.conf)
  status               status for every registered desktop app
  ensure-all           ensure every app enabled in .devcontainer/tools.env

Per app (app = trae-ide today; add more via scripts/desktop-apps/<app>.conf):
  ensure     restore backup into a fresh volume, seed hooks, autostart (unless
             DESKTOP_AUTOSTART=0), snapshot, start the backup loop. Idempotent.
  start      launch on DISPLAY=$DISPLAY_NUM (CDP on 127.0.0.1:${CDP_PORT:-<per app>} if set)
  stop       stop the app
  restart    stop + start
  status     version, paths, process, CDP, login-state heuristic
  login      ensure running + print the noVNC sign-in instructions
  open       print the endpoints (noVNC URL, CDP /json/version)
  run        pass args straight to the app binary
  logs       dir | clean | tail [n]
  backup     snapshot config+data dirs to /scratchpad/<app>/backup
  restore    push that backup back over the live state
  update     per-app update hook (download + sha256 + swap)
  version    print the installed version
  home       print the config and data directories

Endpoints: human UI  $NOVNC_HINT
           automation  CDP on 127.0.0.1:${CDP_PORT:-<per app>} (loopback only)
EOF
}

# --- main ----------------------------------------------------------------------

case "${1:-}" in
  list)
    for a in $(list_apps); do
      load_app "$a" || continue
      echo "$a  bin=$DESKTOP_BIN  config=$DESKTOP_CONFIG_DIR  cdp=${DESKTOP_CDP_PORT:-no}  $([ -x "$DESKTOP_BIN" ] && echo installed || echo 'not installed')"
    done
    ;;
  status)
    for a in $(list_apps); do
      "$0" "$a" status
    done
    ;;
  ensure-all)
    [ -f "$SCRIPT_DIR/_tools.sh" ] && . "$SCRIPT_DIR/_tools.sh"
    for a in $(list_apps); do
      if [ -f "$SCRIPT_DIR/_tools.sh" ] && ! tool_enabled "$a"; then
        echo "[startup] desktop app $a disabled in .devcontainer/tools.env, skipping"
        continue
      fi
      "$0" "$a" ensure
    done
    ;;
  __sync-loop|*)
    # first arg is the app for every per-app command
    if [ $# -ge 2 ]; then
      APP="$1"; shift
      load_app "$APP" || exit 1
      case "${1:-}" in
        ensure)    cmd_ensure ;;
        start)     cmd_start ;;
        stop)      cmd_stop ;;
        restart)   cmd_stop; cmd_start ;;
        status)    cmd_status ;;
        login)     cmd_login ;;
        open|url)  cmd_open ;;
        open-url)  shift; cmd_open_url "$@" ;;
        run)       shift; [ -x "$DESKTOP_BIN" ] || { err "not installed"; exit 1; }
                   export_ca_bundle_env
                   # shellcheck disable=SC2086
                   DISPLAY="${DISPLAY:-$DISPLAY_NUM}" exec "$DESKTOP_BIN" $DESKTOP_ARGS "$@" ;;
        logs)      shift; cmd_logs "$@" ;;
        backup)    cmd_backup ;;
        restore)   cmd_restore ;;
        update)    shift; cmd_update "$@" ;;
        version)   echo "$APP: $(app_version)" ;;
        home)      echo "$DESKTOP_CONFIG_DIR (config/login)"; [ -n "$DESKTOP_DATA_DIR" ] && echo "$DESKTOP_DATA_DIR (data)" ;;
        sync-stop) stop_sync; info "backup loop stopped" ;;
        __sync-loop) cmd_sync_loop ;;
        -h|--help|help) usage ;;
        *) err "unknown command: $1"; usage; exit 1 ;;
      esac
    else
      usage
    fi
    ;;
esac
