#!/bin/bash
# Control script for the Kiro CLI (AWS's `kiro-cli` coding agent).
#
# Runs INSIDE the devcontainer (it's on the writable /workspace bind mount).
# Called on every container start by startup.d/36-kiro.sh, and by hand via
# `devc kiro <cmd>`. Everything here is idempotent - safe to re-run.
#
# Same shape as grok-ctl.sh / kimi-ctl.sh: Kiro isn't a daemon either, so this
# exists to give it the three things every tool in this sandbox gets - a
# working directory on the host, logs somewhere visible, and credentials that
# survive a rebuild.
#
# Layout, and why it is TWO state locations (both named volumes, see
# devcontainer.json):
#
#   /usr/local/bin/kiro-cli     the binary. The installer hardcodes its two
#                               destinations (~/.local/bin or /usr/local/bin),
#                               so the image installs globally - outside $HOME,
#                               where the devcontainer uid-remap chown layer
#                               would duplicate its 273 MB.
#   ~/.kiro                     settings (KIRO_HOME): settings/cli.json, device
#                               registration.
#   ~/.local/share/kiro-cli     XDG data (KIRO_DATA_DIR): data.sqlite3 - the
#                               secret-store database that carries the Builder
#                               ID / device-flow and social (Google/GitHub)
#                               tokens. This, not a JSON file, is "what it
#                               takes to not be asked to log in again".
#
# Host-visible side, on the /scratchpad bind mount (not a volume, so it also
# outlives `devc destroy`):
#
#   $SCRATCH_DIR/         Kiro's working directory (where you run it)
#   $SCRATCH_DIR/logs/    headless-chat log (KIRO_CHAT_LOG_FILE, set in
#                         devcontainer.json) + anything else kiro drops there
#   $SCRATCH_DIR/backup/  ~/.kiro snapshot + data.sqlite3 (see do_backup)
#
# Login: the container has no browser, so use the device flow -
#   kiro-cli login --use-device-flow
# It prints a URL + user code; open the URL on the host (or phone), sign in
# with the Google/Gmail account, enter the code. `devc kiro login` wraps it.
set -uo pipefail

STATE_DIR="${KIRO_HOME:-$HOME/.kiro}"
DATA_DIR="${KIRO_DATA_DIR:-$HOME/.local/share/kiro-cli}"
DB="$DATA_DIR/data.sqlite3"
BIN="/usr/local/bin/kiro-cli"

SCRATCH_DIR="${KIRO_SCRATCH_DIR:-/scratchpad/kiro}"
LOG_DIR="$SCRATCH_DIR/logs"
BACKUP_DIR="$SCRATCH_DIR/backup"

# What gets backed up: everything under ~/.kiro (settings + device
# registration - small), plus the secret-store SQLite. The DB also holds
# conversations, so it gets its own, generous size cap: it is monolithic, and
# without it a `devc rebuild` (which rotates the named volumes when
# devcontainer.json changes) loses the login.
BACKUP_MAX_BYTES="${KIRO_BACKUP_MAX_BYTES:-65536}"
BACKUP_DB_MAX_BYTES="${KIRO_BACKUP_DB_MAX_BYTES:-67108864}"   # 64 MiB

SYNC_PID_FILE="/shared/logs/kiro-sync.pid"
SYNC_INTERVAL="${KIRO_SYNC_INTERVAL:-120}"

INSTALL_URL="${KIRO_INSTALL_URL:-https://cli.kiro.dev/install}"

info() { echo "[kiro] $*"; }
warn() { echo "[kiro] WARN: $*" >&2; }
err()  { echo "[kiro] ERROR: $*" >&2; }

ensure_dirs() {
  mkdir -p "$SCRATCH_DIR" "$LOG_DIR" "$BACKUP_DIR" "$STATE_DIR/settings" \
    "$DATA_DIR" 2>/dev/null || true
  # The backup holds the token DB, i.e. live refresh tokens.
  chmod 700 "$BACKUP_DIR" 2>/dev/null || true
}

# --- backup / restore -------------------------------------------------------

# Snapshot ~/.kiro (file by file, size-capped) + the secret-store SQLite.
# The DB is written by any live kiro process, so prefer sqlite3's consistent
# `.backup` when available (same reasoning as backup-secrets.sh); a raw copy is
# the fallback and is fine at container start, when nothing is running.
copy_db() {
  local dst="$1" tmp sz
  [ -f "$DB" ] || return 1
  sz="$(stat -c %s "$DB" 2>/dev/null)" || return 1
  [ "$sz" -le "$BACKUP_DB_MAX_BYTES" ] || {
    warn "data.sqlite3 is $sz bytes (cap $BACKUP_DB_MAX_BYTES) - not backing it up"
    return 1
  }
  if command -v sqlite3 >/dev/null 2>&1; then
    tmp="$(mktemp "$BACKUP_DIR/.db-XXXXXX")" || return 1
    if sqlite3 "$DB" ".backup '$tmp'" 2>/dev/null; then
      mv -f "$tmp" "$dst"
      return 0
    fi
    rm -f "$tmp"
  fi
  cp -p "$DB" "$dst"
}

do_backup() {
  ensure_dirs
  local src dst copied=0 sz
  # Recursively the whole of ~/.kiro - it is small, and Kiro adds files here
  # between releases that a hand-maintained list would silently miss.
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
  if cmp -s "$DB" "$BACKUP_DIR/data.sqlite3" 2>/dev/null; then
    :
  else
    copy_db "$BACKUP_DIR/data.sqlite3" && copied=$((copied + 1))
  fi
  echo "$copied"
}

# force=1 overwrites what's live; otherwise only missing files are filled in,
# which is what a fresh container (empty volume) needs and what must never
# clobber a newer live login.
do_restore() {
  local force="${1:-0}" src dst restored=0
  ensure_dirs
  if [ -d "$BACKUP_DIR/home" ]; then
    while IFS= read -r -d '' src; do
      dst="$STATE_DIR/${src#"$BACKUP_DIR/home/"}"
      if [ -f "$dst" ] && [ "$force" != "1" ]; then continue; fi
      mkdir -p "$(dirname "$dst")" 2>/dev/null || continue
      cp -p "$src" "$dst" 2>/dev/null || continue
      if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
      restored=$((restored + 1))
    done < <(find "$BACKUP_DIR/home" -type f -print0 2>/dev/null)
  fi
  src="$BACKUP_DIR/data.sqlite3"
  if [ -f "$src" ]; then
    dst="$DB"
    if [ ! -f "$dst" ] || [ "$force" = "1" ]; then
      # Only ever restore the DB when kiro is not running - never over a live
      # writer's file. do_restore's callers (container start, explicit
      # restore) satisfy that by construction.
      if cp -p "$src" "$dst" 2>/dev/null; then
        if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
        restored=$((restored + 1))
      fi
    fi
  fi
  echo "$restored"
}

# --- install ----------------------------------------------------------------

# Reinstall if the binary is gone. The image installs it (see the Dockerfile),
# so this only fires on a wiped /usr/local/bin or a container whose image
# predates Kiro. --force keeps the installer non-interactive, --no-modify-path
# stops it editing shell rc files (PATH already covers /usr/local/bin), and
# Q_INSTALL_GLOBAL is what selects /usr/local/bin at all - it needs root, hence
# sudo (the container gives vscode passwordless sudo).
install_kiro() {
  local helper="/usr/local/lib/verified-install.sh" manifest="/workspace/.devcontainer/installer-sha256s.txt" sha="${KIRO_INSTALLER_SHA256:-}"
  [ -x "$helper" ] || helper="/workspace/.devcontainer/bin/verified-install.sh"
  [ -n "$sha" ] || sha="$(awk '$1 == "kiro" {print $2; exit}' "$manifest" 2>/dev/null || true)"
  [ -n "$sha" ] || { err "missing pinned SHA-256 for kiro installer"; return 1; }
  sudo -n env Q_INSTALL_GLOBAL=1 \
    "$helper" "$INSTALL_URL" "$sha" --no-modify-path --force ${1:+--version "$1"} \
    || return 1
}

ensure_installed() {
  [ -x "$BIN" ] && return 0
  info "binary missing at $BIN - installing..."
  install_kiro || { err "install failed"; return 1; }
}

wire_path() {
  [ -x "$BIN" ] && return 0
  case ":${PATH:-}:" in *":/usr/local/bin:"*) return 0 ;; esac
  local d="$HOME/.local/bin"
  mkdir -p "$d" 2>/dev/null || return 0
  ln -sfn "$BIN" "$d/kiro-cli" 2>/dev/null \
    && info "linked $d/kiro-cli -> $BIN (this container predates the image install)"
}

# --- background snapshot loop ----------------------------------------------

# Kiro rotates its tokens in the secret-store DB on its own schedule (the
# refresh fires shortly before expiry), so a snapshot taken once at start goes
# stale mid-session. Poll instead - two cmp'd files every couple of minutes.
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

# Local, network-free login check: the secret-store DB holds the tokens in its
# auth_kv table. Empty table (or no DB) = not logged in. `kiro-cli whoami` is
# the authoritative network check; this one is cheap enough for a status line.
# python3's stdlib sqlite3 is guaranteed in the image - unlike the sqlite3 CLI,
# and unlike the naive "DB is non-empty" fallback it replaced, which reported
# signed-in for a fresh logged-out DB.
logged_in() {
  [ -f "$DB" ] || return 1
  [ "$(python3 -c '
import sqlite3, sys
try:
    db = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
    print(db.execute("SELECT COUNT(*) FROM auth_kv").fetchone()[0])
except Exception:
    print(0)' "$DB" 2>/dev/null)" -gt 0 ]
}

bin_version() {
  [ -x "$BIN" ] || { echo "not installed"; return; }
  "$BIN" --version 2>/dev/null | head -1 || echo "unknown"
}

print_banner() {
  info "Kiro CLI $(bin_version) - run 'kiro-cli' from $SCRATCH_DIR"
  info "work dir : $SCRATCH_DIR"
  info "settings : $STATE_DIR   (named volume)"
  info "data     : $DATA_DIR   (named volume: secret-store DB, conversations)"
  info "binary   : $BIN"
  info "logs     : $LOG_DIR"
  info "backup   : $BACKUP_DIR   (survives rebuild and destroy)"
  if logged_in; then
    info "auth     : signed in (tokens in data.sqlite3)"
  else
    warn "auth     : not signed in - run 'devc kiro login' (device flow; no browser needed)"
  fi
}

cmd_ensure() {
  ensure_dirs
  local restored
  restored="$(do_restore 0)"
  [ "${restored:-0}" -gt 0 ] && info "restored $restored file(s) from $BACKUP_DIR"
  ensure_installed || return 1
  wire_path
  do_backup >/dev/null
  start_sync
  print_banner
}

cmd_status() {
  info "installed: $(bin_version) at $BIN"
  info "work dir : $SCRATCH_DIR"
  info "settings : $STATE_DIR ($(find "$STATE_DIR" -type f 2>/dev/null | wc -l) file(s))"
  info "data     : $DATA_DIR ($(du -sh "$DATA_DIR" 2>/dev/null | cut -f1))"
  info "logs     : $LOG_DIR ($(ls -1 "$LOG_DIR" 2>/dev/null | wc -l) file(s))"
  info "backup   : $BACKUP_DIR ($(ls -1 "$BACKUP_DIR" 2>/dev/null | wc -l) entr(y/ies))$(sync_running && echo ' [auto-sync running]')"
  if logged_in; then
    info "auth     : signed in (local token check)"
    "$BIN" whoami 2>/dev/null | sed 's/^/[kiro]   /' || true
  else
    warn "auth     : not signed in - run 'devc kiro login' (device flow; no browser needed)"
  fi
}

cmd_login() {
  # The container has no browser: always the device flow, exactly as the user
  # runs it. Prints a URL + user code to open/enter from any browser.
  exec "$BIN" login --use-device-flow
}

cmd_logs() {
  local sub="${1:-list}"; shift 2>/dev/null || true
  local main="$LOG_DIR/headless-chat.log"
  case "$sub" in
    dir|path) echo "$LOG_DIR" ;;
    last|cat)
      [ -f "$main" ] || { err "no log yet at $main - run a headless chat once"; return 1; }
      cat "$main" ;;
    tail)
      [ -f "$main" ] || { err "no log yet at $main - run a headless chat once"; return 1; }
      tail -n "${1:-50}" -F "$main" ;;
    clean)
      rm -f "$LOG_DIR"/*.log 2>/dev/null
      info "cleared $LOG_DIR" ;;
    list|"")
      info "log dir : $LOG_DIR (headless chat logs land here via KIRO_CHAT_LOG_FILE)"
      ls -lt "$LOG_DIR" 2>/dev/null | sed 's/^/[kiro]   /' ;;
    *) err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

cmd_backup() {
  local n
  n="$(do_backup)"
  info "backed up ${n:-0} changed file(s) to $BACKUP_DIR"
  ls -1 "$BACKUP_DIR" 2>/dev/null | sed 's/^/[kiro]   /'
}

cmd_restore() {
  if [ ! -d "$BACKUP_DIR" ] || [ -z "$(ls -A "$BACKUP_DIR" 2>/dev/null)" ]; then
    err "nothing to restore - $BACKUP_DIR is empty"
    return 1
  fi
  local n
  n="$(do_restore 1)"
  info "restored ${n:-0} file(s) from $BACKUP_DIR (overwriting live state)"
  info "start a new 'kiro-cli' session to pick them up"
}

cmd_update() {
  local old new
  old="$(bin_version)"
  info "updating Kiro CLI (current: $old)..."
  install_kiro "${1:-}" || { err "update failed"; return 1; }
  new="$(bin_version)"
  info "installed Kiro CLI $new (was: $old)"
  do_backup >/dev/null
}

usage() {
  cat <<EOF
Usage: kiro-ctl.sh <command>

  ensure    Wire everything up: restore the backup into fresh volumes, install
            the binary if missing, snapshot, and start the background backup
            loop. Idempotent; this is what startup.d/36-kiro.sh runs on every
            container start.
  login     kiro-cli login --use-device-flow - the no-browser sign-in: it
            prints a URL + user code, open/enter them from any browser and
            sign in with your Google/Gmail (or GitHub) account.
  status    Version, paths, login state (plus 'kiro-cli whoami' when signed in).
  logs      Show the log dir (subcommands: dir | last | tail [n] | clean).
            Headless chat logs land in $LOG_DIR via KIRO_CHAT_LOG_FILE.
  backup    Snapshot ~/.kiro + the secret-store DB to the scratchpad backup
            dir (also done automatically on start and every
            KIRO_SYNC_INTERVAL seconds, default ${SYNC_INTERVAL}s - the DB's
            tokens rotate mid-session, so a one-off snapshot goes stale).
  restore   Push that backup back over the live state dirs.
  update [version]
            Reinstall the binary (latest stable, or a specific X.Y.Z).
  version   Print the installed version.
  home      Print the settings directory.

Kiro's working directory in this sandbox is $SCRATCH_DIR.
Tokens and conversations live in $DATA_DIR (named volume).
EOF
}

case "${1:-ensure}" in
  ensure|start) cmd_ensure ;;
  login)     shift; cmd_login "$@" ;;
  status)    cmd_status ;;
  logs)      shift; cmd_logs "$@" ;;
  backup)    cmd_backup ;;
  restore)   cmd_restore ;;
  update)    shift; cmd_update "$@" ;;
  version)   echo "Kiro CLI: $(bin_version)" ;;
  home)      echo "$STATE_DIR" ;;
  sync-stop) stop_sync; info "backup loop stopped" ;;
  __sync-loop) cmd_sync_loop ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
