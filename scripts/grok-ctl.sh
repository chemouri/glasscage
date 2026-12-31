#!/bin/bash
# Control script for the Grok CLI (xAI's `grok` / `agent` coding agent).
#
# Runs INSIDE the devcontainer (it's on the writable /workspace bind mount).
# Called on every container start by startup.d/35-grok.sh, and by hand via
# `devc grok <cmd>`. Everything here is idempotent - safe to re-run.
#
# Same shape as kimi-ctl.sh: Grok isn't a daemon either, so this exists to give
# it the three things every tool in this sandbox gets - a working directory on
# the host, logs somewhere visible, and credentials that survive a rebuild.
#
# Layout, and why:
#
#   /opt/grok/bin/            the `grok` and `agent` entry points
#   /opt/grok/downloads/      the actual 160 MB binary
#   ~/.grok/                  data: auth.json (the OIDC tokens), config.toml,
#                             sessions, memory, completions. A named volume, so
#                             it survives rebuild and down/up.
#   ~/.grok/downloads         a symlink into /opt/grok/downloads
#
# That last symlink is the load-bearing bit. The installer honours GROK_BIN_DIR
# for the entry points but hardcodes $HOME/.grok/downloads for the payload, and
# then symlinks the former at the latter. Left alone, 160 MB would land under
# $HOME, where the devcontainer uid-remap chown layer duplicates it on every
# rebuild (the same trap the OmniRoute npm prefix works around). Redirecting the
# leaf keeps the payload in /opt while every path the tool computes still works.
set -uo pipefail

STATE_DIR="${GROK_HOME:-$HOME/.grok}"
INSTALL_DIR="${GROK_INSTALL_DIR:-/opt/grok}"
BIN_DIR="$INSTALL_DIR/bin"
DOWNLOAD_DIR="$INSTALL_DIR/downloads"
BIN="$BIN_DIR/grok"

# Host-visible side, on the /scratchpad bind mount (not a volume, so it also
# outlives `devc destroy`):
#
#   $SCRATCH_DIR/         Grok's working directory (where you run it)
#   $SCRATCH_DIR/logs/    unified.jsonl, via a symlink from $STATE_DIR/logs
#   $SCRATCH_DIR/backup/  auth.json + config (see do_backup)
SCRATCH_DIR="${GROK_SCRATCH_DIR:-/scratchpad/grok}"
LOG_DIR="$SCRATCH_DIR/logs"
BACKUP_DIR="$SCRATCH_DIR/backup"

# GROK_LOG_FILE would move the log too, but it names a single file and only
# applies to processes that inherit it - a `grok` started from a plain shell
# would go back to writing into the volume. Symlinking the directory catches
# every invocation regardless of how it was launched.
LIVE_LOG_DIR="$STATE_DIR/logs"

# What it takes to not be asked to log in again, and to keep your settings.
# auth.json is the one that matters: it holds the OIDC access + refresh tokens.
# Sessions, docs/ and completions/ are deliberately not here - large, rebuilt on
# demand, and already in the named volume.
#
# Globbed rather than listed: Grok adds top-level state between releases
# (managed_config.toml, requirements.toml, mcp.json came in that way), and a
# hand-maintained list silently falls behind.
#
# No "*.md": Grok drops its own shipped README.md and CHANGELOG.md at the top
# level, and a 109 KB README in a credential backup is just noise (measured -
# the glob scooped it up on the first rebuild).
BACKUP_GLOBS=("*.toml" "*.json")
# ...minus the ones that are pure runtime noise. active_sessions.json tracks
# live PIDs, so restoring a stale copy into a fresh container is worse than
# useless; the rest are regenerable caches and changelog/version markers that
# only churn the backup.
BACKUP_SKIP=(
  "active_sessions.json" "usage-cache.json" "models_cache.json"
  "tip_cursor.json" "slash-mru.json" "version.json" "CHANGELOG.json"
)

# Belt and braces for whatever cache lands here next: credentials and config
# are never large, so anything over this is by definition not what we came for.
# Keeps a future top-level cache out of the backup without needing to learn its
# name first.
BACKUP_MAX_BYTES="${GROK_BACKUP_MAX_BYTES:-65536}"

SYNC_PID_FILE="/shared/logs/grok-sync.pid"
SYNC_INTERVAL="${GROK_SYNC_INTERVAL:-120}"

INSTALL_URL="${GROK_INSTALL_URL:-https://x.ai/cli/install.sh}"

info() { echo "[grok] $*"; }
warn() { echo "[grok] WARN: $*" >&2; }
err()  { echo "[grok] ERROR: $*" >&2; }

ensure_dirs() {
  mkdir -p "$SCRATCH_DIR" "$LOG_DIR" "$BACKUP_DIR" "$STATE_DIR" \
    "$BIN_DIR" "$DOWNLOAD_DIR" 2>/dev/null || true
  # The backup holds auth.json, i.e. live refresh tokens.
  chmod 700 "$BACKUP_DIR" 2>/dev/null || true
}

# Keep the 160 MB payload out of $HOME - see the header. Only ever replaces a
# path that is already a symlink or an empty directory, so a real downloads
# directory with binaries in it is migrated rather than dropped.
wire_downloads() {
  local live="$STATE_DIR/downloads"
  if [ -L "$live" ]; then
    [ "$(readlink -f "$live")" = "$(readlink -f "$DOWNLOAD_DIR")" ] && return 0
    rm -f "$live"
  elif [ -d "$live" ]; then
    cp -a "$live/." "$DOWNLOAD_DIR/" 2>/dev/null || true
    rm -rf "$live"
  fi
  ln -sfn "$DOWNLOAD_DIR" "$live" 2>/dev/null \
    || warn "could not link $live -> $DOWNLOAD_DIR"
}

wire_logs() {
  ensure_dirs
  if [ -L "$LIVE_LOG_DIR" ]; then
    [ "$(readlink -f "$LIVE_LOG_DIR")" = "$(readlink -f "$LOG_DIR")" ] && return 0
    rm -f "$LIVE_LOG_DIR"
  elif [ -d "$LIVE_LOG_DIR" ]; then
    cp -a "$LIVE_LOG_DIR/." "$LOG_DIR/" 2>/dev/null || true
    rm -rf "$LIVE_LOG_DIR"
  fi
  ln -sfn "$LOG_DIR" "$LIVE_LOG_DIR" 2>/dev/null \
    && info "logs -> $LOG_DIR" \
    || warn "could not link $LIVE_LOG_DIR -> $LOG_DIR"
}

skip_file() {
  local name="$1" s
  for s in "${BACKUP_SKIP[@]}"; do [ "$name" = "$s" ] && return 0; done
  return 1
}

too_big() {
  local sz
  sz="$(stat -c %s "$1" 2>/dev/null)" || return 1
  [ "${sz:-0}" -gt "$BACKUP_MAX_BYTES" ]
}

do_backup() {
  ensure_dirs
  local g src dst copied=0
  for g in "${BACKUP_GLOBS[@]}"; do
    for src in "$STATE_DIR"/$g; do
      [ -f "$src" ] || continue
      skip_file "$(basename "$src")" && continue
      too_big "$src" && continue
      dst="$BACKUP_DIR/$(basename "$src")"
      cmp -s "$src" "$dst" 2>/dev/null && continue
      cp -p "$src" "$dst" 2>/dev/null || continue
      if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
      copied=$((copied + 1))
    done
  done
  echo "$copied"
}

# force=1 overwrites what's live; otherwise only missing files are filled in,
# which is what a fresh container (empty volume) needs and what must never
# clobber a newer live login.
do_restore() {
  local force="${1:-0}" src dst restored=0
  mkdir -p "$STATE_DIR" 2>/dev/null || true
  for src in "$BACKUP_DIR"/*; do
    [ -f "$src" ] || continue
    dst="$STATE_DIR/$(basename "$src")"
    [ -f "$dst" ] && [ "$force" != "1" ] && continue
    cp -p "$src" "$dst" 2>/dev/null || continue
    if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
    restored=$((restored + 1))
  done
  echo "$restored"
}

# Reinstall if the entry point is gone or dangling. The image installs it, so
# this only fires on a wiped /opt or a container built before Grok was in the
# image. wire_downloads runs first so the installer's own
# $HOME/.grok/downloads mkdir lands in /opt.
install_grok() {
  ensure_dirs
  wire_downloads
  local helper="/usr/local/lib/verified-install.sh" manifest="/workspace/.devcontainer/installer-sha256s.txt" sha="${GROK_INSTALLER_SHA256:-}"
  [ -x "$helper" ] || helper="/workspace/.devcontainer/bin/verified-install.sh"
  [ -n "$sha" ] || sha="$(awk '$1 == "grok" {print $2; exit}' "$manifest" 2>/dev/null || true)"
  [ -n "$sha" ] || { err "missing pinned SHA-256 for grok installer"; return 1; }
  GROK_BIN_DIR="$BIN_DIR" "$helper" "$INSTALL_URL" "$sha" ${1:+"$1"} || return 1
}

ensure_installed() {
  [ -x "$BIN" ] && [ -e "$BIN" ] && return 0
  info "binary missing or dangling at $BIN - installing..."
  install_grok || { err "install failed"; return 1; }
}

# Same fallback as kimi-ctl.sh: the image puts $BIN_DIR on PATH for every shell,
# but a container built before Grok was in the image has no such ENV. Grok ships
# two entry points, so link both.
wire_path() {
  case ":${PATH:-}:" in *":$BIN_DIR:"*) return 0 ;; esac
  local d="$HOME/.local/bin"
  mkdir -p "$d" 2>/dev/null || return 0
  ln -sfn "$BIN" "$d/grok" 2>/dev/null || return 0
  ln -sfn "$BIN_DIR/agent" "$d/agent" 2>/dev/null || true
  info "linked $d/{grok,agent} -> $BIN_DIR (this container predates the image install)"
}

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

# Grok rotates the access token in auth.json on its own schedule (the refresh
# flow fires ~5 minutes before expiry), so a snapshot taken once at start goes
# stale mid-session. Poll instead - a few cmp'd small files every couple of
# minutes.
cmd_sync_loop() {
  ensure_dirs
  echo $$ > "$SYNC_PID_FILE"
  trap 'rm -f "$SYNC_PID_FILE"' EXIT
  while sleep "$SYNC_INTERVAL"; do
    do_backup >/dev/null 2>&1 || true
  done
}

logged_in() { [ -s "$STATE_DIR/auth.json" ]; }

bin_version() {
  [ -x "$BIN" ] || { echo "not installed"; return; }
  "$BIN" --version 2>/dev/null | head -1 || echo "unknown"
}

print_banner() {
  info "Grok CLI $(bin_version) - run 'grok' from $SCRATCH_DIR"
  info "work dir : $SCRATCH_DIR"
  info "data dir : $STATE_DIR   (named volume: sessions, memory, auth)"
  info "binary   : $BIN -> $DOWNLOAD_DIR"
  info "logs     : $LOG_DIR"
  info "backup   : $BACKUP_DIR   (survives rebuild and destroy)"
  if logged_in; then
    info "auth     : signed in (auth.json present)"
  else
    warn "auth     : not signed in - run 'grok login' inside the container"
  fi
}

cmd_ensure() {
  ensure_dirs
  wire_downloads
  local restored
  restored="$(do_restore 0)"
  [ "${restored:-0}" -gt 0 ] && info "restored $restored file(s) from $BACKUP_DIR"
  ensure_installed || return 1
  wire_path
  wire_logs
  do_backup >/dev/null
  start_sync
  print_banner
}

cmd_status() {
  info "installed: $(bin_version) at $BIN"
  info "work dir : $SCRATCH_DIR"
  info "data dir : $STATE_DIR"
  info "payload  : $DOWNLOAD_DIR ($(du -sh "$DOWNLOAD_DIR" 2>/dev/null | cut -f1))$([ -L "$STATE_DIR/downloads" ] && echo ' [linked]' || echo ' [NOT linked - run ensure]')"
  info "logs     : $LOG_DIR ($(ls -1 "$LOG_DIR" 2>/dev/null | wc -l) file(s))$([ -L "$LIVE_LOG_DIR" ] && echo ' [linked]' || echo ' [NOT linked - run ensure]')"
  info "backup   : $BACKUP_DIR ($(ls -1 "$BACKUP_DIR" 2>/dev/null | wc -l) file(s))$(sync_running && echo ' [auto-sync running]')"
  logged_in && info "auth     : signed in" || warn "auth     : not signed in - run 'grok login'"
}

cmd_logs() {
  local sub="${1:-list}"; shift 2>/dev/null || true
  local main="$LOG_DIR/unified.jsonl"
  case "$sub" in
    dir|path) echo "$LOG_DIR" ;;
    last|cat)
      [ -f "$main" ] || { err "no log yet at $main - run grok once"; return 1; }
      cat "$main" ;;
    tail)
      [ -f "$main" ] || { err "no log yet at $main - run grok once"; return 1; }
      tail -n "${1:-50}" -F "$main" ;;
    # The log is NDJSON, so pretty-printing it is the common case.
    json)
      [ -f "$main" ] || { err "no log yet at $main"; return 1; }
      tail -n "${1:-20}" "$main" | jq . ;;
    errors)
      [ -f "$main" ] || { err "no log yet at $main"; return 1; }
      grep -E '"lvl":"(error|warn)"' "$main" | tail -n "${1:-20}" ;;
    clean)
      rm -f "$LOG_DIR"/*.jsonl "$LOG_DIR"/*.log 2>/dev/null
      info "cleared $LOG_DIR" ;;
    list|"")
      info "log file: $main$([ -L "$LIVE_LOG_DIR" ] || echo '   (NOT linked - run ensure)')"
      ls -lt "$LOG_DIR" 2>/dev/null | sed 's/^/[grok]   /' ;;
    *) err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

cmd_backup() {
  local n
  n="$(do_backup)"
  info "backed up ${n:-0} changed file(s) to $BACKUP_DIR"
  ls -1 "$BACKUP_DIR" 2>/dev/null | sed 's/^/[grok]   /'
}

cmd_restore() {
  if [ ! -d "$BACKUP_DIR" ] || [ -z "$(ls -A "$BACKUP_DIR" 2>/dev/null)" ]; then
    err "nothing to restore - $BACKUP_DIR is empty"
    return 1
  fi
  local n
  n="$(do_restore 1)"
  info "restored ${n:-0} file(s) from $BACKUP_DIR (overwriting live state)"
  info "start a new 'grok' session to pick them up"
}

cmd_update() {
  local old new
  old="$(bin_version)"
  info "updating Grok CLI (current: $old)..."
  install_grok "${1:-}" || { err "update failed"; return 1; }
  new="$(bin_version)"
  info "installed Grok CLI $new (was: $old)"
  do_backup >/dev/null
}

usage() {
  cat <<EOF
Usage: grok-ctl.sh <command>

  ensure    Wire everything up: keep the binary payload out of \$HOME, restore
            the backup into a fresh data dir, install the binary if missing,
            link the log dir onto the host, snapshot, and start the background
            backup loop. Idempotent; this is what startup.d/35-grok.sh runs on
            every container start.
  status    Version, paths, payload size, link state, login state.
  logs      Show the log dir (subcommands: dir | last | tail [n] | json [n] |
            errors [n] | clean). Grok's log is $LOG_DIR/unified.jsonl.
  backup    Snapshot auth.json and the config files to the scratchpad backup
            dir (also done automatically on start and every
            GROK_SYNC_INTERVAL seconds, default ${SYNC_INTERVAL}s - Grok
            rotates its access token mid-session, so a one-off snapshot goes
            stale).
  restore   Push that backup back over the live data dir.
  update [version]
            Reinstall the binary (latest stable, or a specific X.Y.Z).
  version   Print the installed version.
  home      Print the data directory.

Grok's working directory in this sandbox is $SCRATCH_DIR.
Sessions, memory and worktrees live in $STATE_DIR ('grok sessions', 'grok du').
EOF
}

case "${1:-ensure}" in
  ensure|start) cmd_ensure ;;
  status)   cmd_status ;;
  logs)     shift; cmd_logs "$@" ;;
  backup)   cmd_backup ;;
  restore)  cmd_restore ;;
  update)   shift; cmd_update "$@" ;;
  version)  echo "Grok CLI: $(bin_version)" ;;
  home)     echo "$STATE_DIR" ;;
  sync-stop) stop_sync; info "backup loop stopped" ;;
  __sync-loop) cmd_sync_loop ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
