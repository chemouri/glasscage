#!/bin/bash
# Control script for the Mistral Vibe CLI (`vibe` / `vibe-acp`).
#
# Runs INSIDE the devcontainer (it's on the writable /workspace bind mount).
# Called on every container start by startup.d/37-vibe.sh, and by hand via
# `devc vibe <cmd>`. Everything here is idempotent - safe to re-run.
#
# Same shape as kimi-ctl.sh / grok-ctl.sh / kiro-ctl.sh: Vibe isn't a daemon, so
# this exists to give it the three things every tool in this sandbox gets - a
# working directory on the host, logs somewhere visible, and credentials that
# survive a rebuild.
#
# Layout, and why:
#
#   /opt/vibe/tools|python     the uv-managed tool + its CPython (image build;
#                              outside $HOME on purpose - the uid-remap chown
#                              layer would duplicate it)
#   /usr/local/bin/vibe        entry-point shim (uv tool bin dir; on PATH)
#   ~/.vibe                    data: config.toml, and .env - which holds the
#                              API key when no OS keyring exists. The container
#                              has no keyring, so .env IS the login. A named
#                              volume, so it survives rebuild and down/up.
#
# Auth is an API key (Mistral console -> API keys). `vibe` asks for it in the
# setup wizard; MISTRAL_API_KEY in the environment works too and is what this
# script writes into ~/.vibe/.env on `login` - fully headless, no browser.
set -uo pipefail

STATE_DIR="${VIBE_HOME:-$HOME/.vibe}"
ENV_FILE="$STATE_DIR/.env"
BIN="/usr/local/bin/vibe"

SCRATCH_DIR="${VIBE_SCRATCH_DIR:-/scratchpad/vibe}"
LOG_DIR="$SCRATCH_DIR/logs"
BACKUP_DIR="$SCRATCH_DIR/backup"

# ~/.vibe is small (config + .env), so the whole tree is snapshotted - Vibe
# adds files between releases that a hand-maintained list silently misses.
# The cap keeps a future cache out of the credential backup.
BACKUP_MAX_BYTES="${VIBE_BACKUP_MAX_BYTES:-1048576}"

SYNC_PID_FILE="/shared/logs/vibe-sync.pid"
SYNC_INTERVAL="${VIBE_SYNC_INTERVAL:-120}"

info() { echo "[vibe] $*"; }
warn() { echo "[vibe] WARN: $*" >&2; }
err()  { echo "[vibe] ERROR: $*" >&2; }

ensure_dirs() {
  mkdir -p "$SCRATCH_DIR" "$LOG_DIR" "$BACKUP_DIR" "$STATE_DIR" 2>/dev/null || true
  chmod 700 "$BACKUP_DIR" 2>/dev/null || true
}

# --- backup / restore -------------------------------------------------------

do_backup() {
  ensure_dirs
  local src dst copied=0 sz
  while IFS= read -r -d '' src; do
    sz="$(stat -c %s "$src" 2>/dev/null)" || continue
    [ "$sz" -le "$BACKUP_MAX_BYTES" ] || continue
    dst="$BACKUP_DIR/home/${src#"$STATE_DIR"/}"
    mkdir -p "$(dirname "$dst")" 2>/dev/null || continue
    cmp -s "$src" "$dst" 2>/dev/null && continue
    cp -p "$src" "$dst" 2>/dev/null || continue
    if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
    copied=$((copied + 1))
  done < <(find "$STATE_DIR" -type f -print0 2>/dev/null)
  echo "$copied"
}

# force=1 overwrites what's live; otherwise only missing files are filled in,
# which is what a fresh container (empty volume) needs and what must never
# clobber a newer live login.
do_restore() {
  local force="${1:-0}" src dst restored=0
  ensure_dirs
  [ -d "$BACKUP_DIR/home" ] || { echo 0; return; }
  while IFS= read -r -d '' src; do
    dst="$STATE_DIR/${src#"$BACKUP_DIR/home/"}"
    if [ -f "$dst" ] && [ "$force" != "1" ]; then continue; fi
    mkdir -p "$(dirname "$dst")" 2>/dev/null || continue
    cp -p "$src" "$dst" 2>/dev/null || continue
    if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
    restored=$((restored + 1))
  done < <(find "$BACKUP_DIR/home" -type f -print0 2>/dev/null)
  echo "$restored"
}

# --- install ----------------------------------------------------------------

# Reinstall if the shim is gone (wiped /usr/local/bin, or an image that predates
# Vibe). Same redirect-to-/opt as the Dockerfile, so nothing lands in $HOME;
# needs root for /usr/local/bin, hence sudo (passwordless in the container).
install_vibe() {
  local spec="mistral-vibe"
  [ -n "${1:-}" ] && spec="mistral-vibe==$1"
  sudo -n env \
    UV_TOOL_DIR=/opt/vibe/tools \
    UV_PYTHON_INSTALL_DIR=/opt/vibe/python \
    UV_TOOL_BIN_DIR=/usr/local/bin \
    uv tool install --python 3.14 "$spec" || return 1
  sudo -n chown -R "$(id -u):$(id -g)" /opt/vibe 2>/dev/null || true
}

ensure_installed() {
  [ -x "$BIN" ] && return 0
  info "binary missing at $BIN - installing..."
  install_vibe || { err "install failed"; return 1; }
}

# --- background snapshot loop ----------------------------------------------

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
    setsid "$0" __sync-loop >/dev/null 2>&1 &
  else
    nohup "$0" __sync-loop >/dev/null 2>&1 &
  fi
}

stop_sync() {
  sync_running && kill "$(cat "$SYNC_PID_FILE" 2>/dev/null)" 2>/dev/null
  rm -f "$SYNC_PID_FILE"
}

cmd_sync_loop() {
  ensure_dirs
  echo $$ > "$SYNC_PID_FILE"
  trap 'rm -f "$SYNC_PID_FILE"' EXIT
  while sleep "$SYNC_INTERVAL"; do
    do_backup >/dev/null 2>&1 || true
  done
}

# --- state -------------------------------------------------------------------

# Vibe has no keyring in the container, so the .env file is the whole login:
# either ~/.vibe/.env with a key, or MISTRAL_API_KEY in the environment.
logged_in() {
  [ -s "$ENV_FILE" ] && grep -qE '^[[:space:]]*(export[[:space:]]+)?MISTRAL_API_KEY=' "$ENV_FILE" 2>/dev/null && return 0
  [ -n "${MISTRAL_API_KEY:-}" ]
}

bin_version() {
  [ -x "$BIN" ] || { echo "not installed"; return; }
  "$BIN" --version 2>/dev/null | head -1 || echo "unknown"
}

print_banner() {
  info "Mistral Vibe CLI $(bin_version) - run 'vibe' from $SCRATCH_DIR"
  info "work dir : $SCRATCH_DIR"
  info "data dir : $STATE_DIR   (named volume: config.toml + .env API key)"
  info "binary   : $BIN -> /opt/vibe"
  info "logs     : $LOG_DIR"
  info "backup   : $BACKUP_DIR   (survives rebuild and destroy)"
  if logged_in; then
    info "auth     : configured (API key in ${ENV_FILE})"
  else
    warn "auth     : no API key - run 'devc vibe login' (paste a key from console.mistral.ai)"
  fi
}

cmd_ensure() {
  ensure_dirs
  local restored
  restored="$(do_restore 0)"
  [ "${restored:-0}" -gt 0 ] && info "restored $restored file(s) from $BACKUP_DIR"
  ensure_installed || return 1
  do_backup >/dev/null
  start_sync
  print_banner
}

cmd_status() {
  info "installed: $(bin_version) at $BIN"
  info "work dir : $SCRATCH_DIR"
  info "data dir : $STATE_DIR ($(find "$STATE_DIR" -type f 2>/dev/null | wc -l) file(s))"
  info "logs     : $LOG_DIR ($(ls -1 "$LOG_DIR" 2>/dev/null | wc -l) file(s))"
  info "backup   : $BACKUP_DIR ($(ls -1 "$BACKUP_DIR" 2>/dev/null | wc -l) entr(y/ies))$(sync_running && echo ' [auto-sync running]')"
  if logged_in; then
    info "auth     : configured (API key present)"
  else
    warn "auth     : not configured - run 'devc vibe login'"
  fi
}

# Headless login: take the key from MISTRAL_API_KEY (or ask for it on stdin)
# and write ~/.vibe/.env - exactly what Vibe's own wizard does when there is
# no OS keyring, which in this container there isn't. No browser involved.
cmd_login() {
  ensure_dirs
  local key="${MISTRAL_API_KEY:-}"
  if [ -z "$key" ]; then
    printf '[vibe] Paste your Mistral API key (console.mistral.ai -> API keys): '
    read -r key
  fi
  if [ -z "$key" ]; then
    err "no key provided - set MISTRAL_API_KEY or paste one"
    return 1
  fi
  umask 077
  printf 'MISTRAL_API_KEY=%s\n' "$key" > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  do_backup >/dev/null
  info "API key written to $ENV_FILE - run 'vibe' from $SCRATCH_DIR to start"
}

cmd_logs() {
  local sub="${1:-list}"; shift 2>/dev/null || true
  case "$sub" in
    dir|path) echo "$LOG_DIR" ;;
    clean)
      rm -f "$LOG_DIR"/*.log 2>/dev/null
      info "cleared $LOG_DIR" ;;
    list|"")
      info "log dir : $LOG_DIR   (Vibe logs to the terminal; drop your own captures here)"
      ls -lt "$LOG_DIR" 2>/dev/null | sed 's/^/[vibe]   /' ;;
    *) err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

cmd_backup() {
  local n
  n="$(do_backup)"
  info "backed up ${n:-0} changed file(s) to $BACKUP_DIR"
  ls -1 "$BACKUP_DIR" 2>/dev/null | sed 's/^/[vibe]   /'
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
  old="$(bin_version)"
  info "updating Mistral Vibe CLI (current: $old)..."
  install_vibe "${1:-}" || { err "update failed"; return 1; }
  new="$(bin_version)"
  info "installed Mistral Vibe $new (was: $old)"
  do_backup >/dev/null
}

usage() {
  cat <<EOF
Usage: vibe-ctl.sh <command>

  ensure    Wire everything up: restore the backup into a fresh volume,
            install the binary if missing, snapshot, and start the background
            backup loop. Idempotent; this is what startup.d/37-vibe.sh runs
            on every container start.
  login     Headless sign-in: write the Mistral API key (from MISTRAL_API_KEY
            or pasted on stdin) into ~/.vibe/.env - no browser needed. Get a
            key at console.mistral.ai -> API keys.
  status    Version, paths, login state.
  logs      Show the log dir (subcommands: dir | clean).
  backup    Snapshot ~/.vibe to the scratchpad backup dir (also automatic on
            start and every VIBE_SYNC_INTERVAL seconds, default ${SYNC_INTERVAL}s).
  restore   Push that backup back over the live state dir.
  update [version]
            Reinstall the tool (latest, or a specific X.Y.Z).
  version   Print the installed version.
  home      Print the data directory.

Vibe's working directory in this sandbox is $SCRATCH_DIR.
EOF
}

case "${1:-ensure}" in
  ensure|start) cmd_ensure ;;
  login)     cmd_login ;;
  status)    cmd_status ;;
  logs)      shift; cmd_logs "$@" ;;
  backup)    cmd_backup ;;
  restore)   cmd_restore ;;
  update)    shift; cmd_update "$@" ;;
  version)   echo "Mistral Vibe CLI: $(bin_version)" ;;
  home)      echo "$STATE_DIR" ;;
  sync-stop) stop_sync; info "backup loop stopped" ;;
  __sync-loop) cmd_sync_loop ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
