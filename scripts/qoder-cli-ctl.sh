#!/bin/bash
# Qoder CLI management (vendor binary qodercli); isolated QODER_CONFIG_DIR.
# Restore/snapshot loop follows cursor-ctl.sh. No IDE or executable state.
set -uo pipefail

STATE_DIR="${QODER_CLI_STATE_DIR:-$HOME/.config/qoder-cli}"
export QODER_CONFIG_DIR="$STATE_DIR"
export DO_NOT_TRACK=1
BIN="/usr/local/bin/qodercli"

SCRATCH_DIR="${QODER_CLI_SCRATCH_DIR:-/scratchpad/qoder-cli}"
LOG_DIR="$SCRATCH_DIR/logs"
BACKUP_DIR="$SCRATCH_DIR/backup"

# CLI-only config; executable plugin/download caches are not snapshotted.
BACKUP_MAX_BYTES="${QODER_CLI_BACKUP_MAX_BYTES:-1048576}"

SYNC_PID_FILE="/shared/logs/qoder-cli-sync.pid"
SYNC_INTERVAL="${QODER_CLI_SYNC_INTERVAL:-120}"

info() { echo "[qoder-cli] $*"; }
warn() { echo "[qoder-cli] WARN: $*" >&2; }
err()  { echo "[qoder-cli] ERROR: $*" >&2; }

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
  done < <(find "$STATE_DIR" \( -name plugins -o -name bin -o -name cache -o -name external-commands -o -name logs \) -prune -o -type f ! -executable -print0 2>/dev/null)
  echo "$copied"
}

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

# Shared checksum-verified installer; no executable trees in state volumes.
install_qoder_cli() {
  sudo -n env QODER_CLI_VERSION="${QODER_CLI_VERSION:-1.1.111}" bash "$(dirname "${BASH_SOURCE[0]}")/install-qoder.sh" cli
}

ensure_installed() {
  [ -x "$BIN" ] && [ -e "$BIN" ] && return 0
  . "$(dirname "${BASH_SOURCE[0]}")/_tools.sh"
  tool_enabled qoder-cli || { err "disabled: enable qoder-cli and rebuild first"; return 1; }
  info "binary missing or dangling at $BIN - installing..."
  install_qoder_cli || { err "install failed"; return 1; }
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

# Credential presence is only a heuristic; vendor status is authoritative.
logged_in() {
  [ -n "${QODER_CLI_API_KEY:-}" ] && return 0
  [ -n "$(find "$STATE_DIR" -maxdepth 2 -name 'subscription_credentials.json' -size +0 2>/dev/null | head -1)" ]
}

bin_version() {
  [ -x "$BIN" ] || { echo "not installed"; return; }
  "$BIN" --version 2>/dev/null | head -1 || echo "unknown"
}

print_banner() {
  info "Qoder CLI $(bin_version) - run 'qodercli' from $SCRATCH_DIR"
  info "work dir : $SCRATCH_DIR"
  info "data dir : $STATE_DIR   (named volume: CLI config and credentials)"
  info "binary   : $BIN -> /opt/qoder-cli"
  info "logs     : $LOG_DIR"
  info "backup   : $BACKUP_DIR   (survives rebuild and destroy)"
  if logged_in; then
    info "auth     : signed in (subscription_credentials.json present)"
  else
    warn "auth     : not signed in - run 'devc qoder-cli login'"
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
    info "auth     : signed in"
  else
    warn "auth     : not signed in - run 'devc qoder-cli login'"
  fi
}

# Use the vendor's interactive login flow (desktop browser available).
cmd_login() {
  exec "$BIN" login
}

cmd_logs() {
  local sub="${1:-list}"; shift 2>/dev/null || true
  case "$sub" in
    dir|path) echo "$LOG_DIR" ;;
    clean)
      rm -f "$LOG_DIR"/*.log 2>/dev/null
      info "cleared $LOG_DIR" ;;
    list|"")
      info "log dir : $LOG_DIR   (the agent logs to the terminal; drop your own captures here)"
      ls -lt "$LOG_DIR" 2>/dev/null | sed 's/^/[qoder-cli]   /' ;;
    *) err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

cmd_backup() {
  local n
  n="$(do_backup)"
  info "backed up ${n:-0} changed file(s) to $BACKUP_DIR"
  ls -1 "$BACKUP_DIR" 2>/dev/null | sed 's/^/[qoder-cli]   /'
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
  . "$(dirname "${BASH_SOURCE[0]}")/_tools.sh"
  tool_enabled qoder-cli || { err "disabled: enable qoder-cli before updating"; return 1; }
  local old new
  old="$(bin_version)"
  info "updating Qoder CLI (current: $old)..."
  install_qoder_cli || { err "update failed"; return 1; }
  new="$(bin_version)"
  info "installed Qoder CLI $new (was: $old)"
  do_backup >/dev/null
}

usage() {
  cat <<EOF
Usage: qoder-cli-ctl.sh <command>

  ensure    Wire everything up: restore the backup into a fresh volume,
            reinstall the binary if missing, snapshot, and start the
            background backup loop. Idempotent; this is what
            startup.d/38-qoder-cli.sh runs on every container start.
  login     Run the vendor's interactive sign-in flow.
  run       Pass arguments to qodercli using the isolated CLI config root.
  status    Version, paths, login state.
  logs      Show the log dir (subcommands: dir | clean).
  backup    Snapshot CLI state to the scratchpad backup dir (also automatic
            on start and every QODER_CLI_SYNC_INTERVAL seconds, default
            ${SYNC_INTERVAL}s).
  restore   Push that backup back over the live state dir.
  update    Reinstall the pinned, checksum-verified official release.
  version   Print the installed version.
  home      Print the data directory.

Qoder CLI's working directory in this sandbox is $SCRATCH_DIR.
EOF
}

case "${1:-ensure}" in
  ensure|start) cmd_ensure ;;
  login)     cmd_login ;;
  status)    cmd_status ;;
  logs)      shift; cmd_logs "$@" ;;
  backup)    cmd_backup ;;
  restore)   cmd_restore ;;
  update)    cmd_update ;;
  version)   echo "Qoder CLI: $(bin_version)" ;;
  home)      echo "$STATE_DIR" ;;
  run)       shift; exec "$BIN" "$@" ;;
  stop|sync-stop) stop_sync; info "backup loop stopped" ;;
  __sync-loop) cmd_sync_loop ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
