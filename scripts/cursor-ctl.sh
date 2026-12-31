#!/bin/bash
# Control script for the Cursor CLI (`agent`, legacy `cursor-agent`).
#
# Runs INSIDE the devcontainer (it's on the writable /workspace bind mount).
# Called on every container start by startup.d/38-cursor.sh, and by hand via
# `devc cursor <cmd>`. Everything here is idempotent - safe to re-run.
#
# Same shape as the other agent-CLI ctl scripts here. Layout, and why:
#
#   /opt/cursor/.local/share/cursor-agent/versions
#                              the ~1.6 GB payload, installed at image build
#                              with HOME=/opt/cursor so it stays out of $HOME
#                              (the uid-remap chown layer would duplicate it).
#   /usr/local/bin/agent        symlink to the payload binary (on PATH; the
#                              legacy name cursor-agent is linked too).
#   ~/.cursor                   data: agent-cli-state.json, dev-auth.json (the
#                              login). A named volume, so it survives rebuild
#                              and down/up. NOTE: at runtime the binary
#                              self-updates into $HOME/.local/share/cursor-agent
#                              - not persisted, but the image binary keeps
#                              working and the update re-applies itself.
#
# Login: `agent login` normally opens a browser; with NO_OPEN_BROWSER=1 it
# prints a URL to visit from any browser (device-code style) - which is what
# `devc cursor login` sets, since the container has no browser. An API key in
# CURSOR_API_KEY works too.
#
# COMMAND NAME: the binary's primary name is `agent`, but the Grok CLI ships
# an `agent` entry point too and sits EARLIER on PATH (/opt/grok/bin), so in
# this sandbox the Cursor CLI is reached as its legacy name `cursor-agent`
# (same binary, unshadowed). Both symlinks exist; only one can win `agent`.
set -uo pipefail

STATE_DIR="${CURSOR_STATE_DIR:-$HOME/.cursor}"
BIN="/usr/local/bin/cursor-agent"

SCRATCH_DIR="${CURSOR_SCRATCH_DIR:-/scratchpad/cursor}"
LOG_DIR="$SCRATCH_DIR/logs"
BACKUP_DIR="$SCRATCH_DIR/backup"

# ~/.cursor in the container is agent-only (no IDE here), so the whole tree is
# small; snapshot it all, with a cap so a future cache can't sneak in.
BACKUP_MAX_BYTES="${CURSOR_BACKUP_MAX_BYTES:-1048576}"

SYNC_PID_FILE="/shared/logs/cursor-sync.pid"
SYNC_INTERVAL="${CURSOR_SYNC_INTERVAL:-120}"

info() { echo "[cursor] $*"; }
warn() { echo "[cursor] WARN: $*" >&2; }
err()  { echo "[cursor] ERROR: $*" >&2; }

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

# Reinstall if the symlink is gone or dangling (wiped /opt, or an image that
# predates Cursor). The installer hardcodes $HOME paths, so HOME=/opt/cursor
# keeps the 1.6 GB payload out of the chowned $HOME - same trick as the image.
install_cursor() {
  local helper="/usr/local/lib/verified-install.sh" manifest="/workspace/.devcontainer/installer-sha256s.txt" sha="${CURSOR_INSTALLER_SHA256:-}"
  [ -x "$helper" ] || helper="/workspace/.devcontainer/bin/verified-install.sh"
  [ -n "$sha" ] || sha="$(awk '$1 == "cursor" {print $2; exit}' "$manifest" 2>/dev/null || true)"
  [ -n "$sha" ] || { err "missing pinned SHA-256 for cursor installer"; return 1; }
  sudo -n mkdir -p /opt/cursor || return 1
  sudo -n env HOME=/opt/cursor \
    "$helper" https://cursor.com/install "$sha" >/dev/null || return 1
  local ver_dir
  ver_dir="$(echo /opt/cursor/.local/share/cursor-agent/versions/* | head -1)"
  sudo -n ln -sfn "$ver_dir/cursor-agent" /usr/local/bin/agent || return 1
  sudo -n ln -sfn "$ver_dir/cursor-agent" /usr/local/bin/cursor-agent || true
}

ensure_installed() {
  [ -x "$BIN" ] && [ -e "$BIN" ] && return 0
  info "binary missing or dangling at $BIN - installing..."
  install_cursor || { err "install failed"; return 1; }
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

# Local login check: dev-auth.json is what `agent login` writes.
logged_in() {
  [ -n "${CURSOR_API_KEY:-}" ] && return 0
  [ -n "$(find "$STATE_DIR" -maxdepth 2 -name 'dev-auth.json' -size +0 2>/dev/null | head -1)" ]
}

bin_version() {
  [ -x "$BIN" ] || { echo "not installed"; return; }
  "$BIN" --version 2>/dev/null | head -1 || echo "unknown"
}

print_banner() {
  info "Cursor CLI $(bin_version) - run 'cursor-agent' from $SCRATCH_DIR ('agent' invokes Grok CLI)"
  info "work dir : $SCRATCH_DIR"
  info "data dir : $STATE_DIR   (named volume: agent-cli-state, dev-auth)"
  info "binary   : $BIN -> /opt/cursor"
  info "logs     : $LOG_DIR"
  info "backup   : $BACKUP_DIR   (survives rebuild and destroy)"
  if logged_in; then
    info "auth     : signed in (dev-auth.json present)"
  else
    warn "auth     : not signed in - run 'devc cursor login' (device code, no browser needed)"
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
  info "command  : cursor-agent (bare 'agent' on PATH resolves to Grok CLI)"
  info "work dir : $SCRATCH_DIR"
  info "data dir : $STATE_DIR ($(find "$STATE_DIR" -type f 2>/dev/null | wc -l) file(s))"
  info "logs     : $LOG_DIR ($(ls -1 "$LOG_DIR" 2>/dev/null | wc -l) file(s))"
  info "backup   : $BACKUP_DIR ($(ls -1 "$BACKUP_DIR" 2>/dev/null | wc -l) entr(y/ies))$(sync_running && echo ' [auto-sync running]')"
  if logged_in; then
    info "auth     : signed in"
  else
    warn "auth     : not signed in - run 'devc cursor login'"
  fi
}

# Headless login: NO_OPEN_BROWSER=1 makes `agent login` print the URL instead
# of trying to open a browser - open it on the host (or phone), approve, done.
cmd_login() {
  NO_OPEN_BROWSER=1 exec "$BIN" login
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
      ls -lt "$LOG_DIR" 2>/dev/null | sed 's/^/[cursor]   /' ;;
    *) err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

cmd_backup() {
  local n
  n="$(do_backup)"
  info "backed up ${n:-0} changed file(s) to $BACKUP_DIR"
  ls -1 "$BACKUP_DIR" 2>/dev/null | sed 's/^/[cursor]   /'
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
  info "updating Cursor CLI (current: $old)..."
  install_cursor || { err "update failed"; return 1; }
  new="$(bin_version)"
  info "installed Cursor CLI $new (was: $old)"
  do_backup >/dev/null
}

usage() {
  cat <<EOF
Usage: cursor-ctl.sh <command>

  ensure    Wire everything up: restore the backup into a fresh volume,
            reinstall the binary if missing, snapshot, and start the
            background backup loop. Idempotent; this is what
            startup.d/38-cursor.sh runs on every container start.
  login     agent login with NO_OPEN_BROWSER=1 - prints a URL, open it in any
            browser and approve. No browser inside the container needed.
            (CURSOR_API_KEY in the environment works too.)
  status    Version, paths, login state.
  logs      Show the log dir (subcommands: dir | clean).
  backup    Snapshot ~/.cursor to the scratchpad backup dir (also automatic
            on start and every CURSOR_SYNC_INTERVAL seconds, default
            ${SYNC_INTERVAL}s).
  restore   Push that backup back over the live state dir.
  update    Re-run the official installer (it always ships the latest build).
  version   Print the installed version.
  home      Print the data directory.

Cursor CLI's working directory in this sandbox is $SCRATCH_DIR.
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
  version)   echo "Cursor CLI: $(bin_version)" ;;
  home)      echo "$STATE_DIR" ;;
  sync-stop) stop_sync; info "backup loop stopped" ;;
  __sync-loop) cmd_sync_loop ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
