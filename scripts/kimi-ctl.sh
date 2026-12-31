#!/bin/bash
# Control script for Kimi Code (the `kimi` CLI agent).
#
# Runs INSIDE the devcontainer (it's on the writable /workspace bind mount).
# Called on every container start by startup.d/30-kimi.sh, and by hand via
# `devc kimi <cmd>`. Everything here is idempotent - safe to re-run.
#
# Kimi Code is not a daemon, so unlike the gateway control scripts there is
# nothing to start, stop or supervise. What it *does* need is the same three
# things every other tool in this sandbox gets:
#
#   1. a working directory on the host   -> /scratchpad/kimi
#   2. its logs somewhere visible        -> /scratchpad/kimi/logs
#   3. credentials that survive a rebuild-> /scratchpad/kimi/backup + secrets/kimi
#
# Kimi keeps the binary and the data in two independently configurable places
# (KIMI_INSTALL_DIR vs KIMI_CODE_HOME), which is what lets us split them:
#
#   /opt/kimi-code/           binary only. Outside $HOME on purpose - the
#                             devcontainer uid-remap chown layer duplicates
#                             everything under $HOME, and this binary is 174 MB.
#                             Reinstalled by the image on every rebuild.
#   ~/.kimi-code/             data: config.toml (holds the provider API key),
#                             device_id, sessions, cache, telemetry. A named
#                             volume, so it survives rebuild and down/up.
set -uo pipefail

STATE_DIR="${KIMI_CODE_HOME:-$HOME/.kimi-code}"
INSTALL_DIR="${KIMI_INSTALL_DIR:-/opt/kimi-code}"
BIN="$INSTALL_DIR/bin/kimi"

# Everything the host should be able to see lives under one scratchpad folder -
# /scratchpad is a bind mount of the repo's scratchpad/, not a volume, so it
# also outlives `devc destroy`.
#
#   $SCRATCH_DIR/         Kimi's working directory (where you run it)
#   $SCRATCH_DIR/logs/    kimi-code.log, via a symlink from $STATE_DIR/logs
#   $SCRATCH_DIR/backup/  config.toml + identity + trust state (see do_backup)
SCRATCH_DIR="${KIMI_SCRATCH_DIR:-/scratchpad/kimi}"
LOG_DIR="$SCRATCH_DIR/logs"
BACKUP_DIR="$SCRATCH_DIR/backup"

# Kimi resolves its log directory as <KIMI_CODE_HOME>/logs with no full-path
# override (KIMI_CODE_LOG_DIR_NAME only renames the leaf), so the way to get the
# logs onto the host is to make that leaf a symlink.
LIVE_LOG_DIR="$STATE_DIR/logs"

# Identity + config, i.e. what it takes to not be asked to log in again and not
# lose your model/theme/trust choices. Sessions, cache and telemetry are
# deliberately NOT here: they are large, they live in the named volume, and
# nothing breaks without them.
#
# Globbed rather than listed one by one because Kimi adds top-level state files
# between releases (mcp.json, themes, plugin state) and a hand-maintained list
# silently falls behind - which is exactly how the Claude oauthAccount file went
# missing from secrets/ once already.
# server.token is the persistent bearer token for `kimi web`. It is not a
# *.toml/*.json, and without it a rebuild silently invalidates every bookmarked
# http://localhost:58628/#token=... URL.
# credentials/ holds the OAuth tokens written by `kimi login`, one file per
# managed provider ("managed:kimi-code" -> credentials/kimi-code.json). It is
# the reason this loop runs on a timer at all: the access token lives 15
# minutes and Kimi rewrites the file in place on every refresh, so a snapshot
# taken only at container start would be stale within the hour. The refresh
# token beside it is what actually has to survive a rebuild.
BACKUP_GLOBS=("*.toml" "*.json" "device_id" "region" "server.token" "SYSTEM.md" "AGENTS.md")
BACKUP_DIRS=("credentials" "workspace-trust" "themes" "skills")

# Same guard as grok-ctl.sh: credentials and config are never large, so a size
# cap keeps a future top-level cache out of the backup without having to learn
# its name first.
BACKUP_MAX_BYTES="${KIMI_BACKUP_MAX_BYTES:-65536}"

# config.toml carries the provider API key in plaintext and credentials/ carries
# live OAuth tokens, so nothing here is safe to hand out.
SYNC_PID_FILE="/shared/logs/kimi-sync.pid"
SYNC_INTERVAL="${KIMI_SYNC_INTERVAL:-120}"

# Where the installer lives. The international (.ai) mirror, matching the rest
# of this sandbox's Kimi wiring (`devc omniroute kimi-host`); the .com host is
# the China-mainland channel and stamps region=mainland-cn into the data dir.
INSTALL_BASE="${KIMI_INSTALL_BASE:-https://code.kimi.ai/kimi-code}"

info() { echo "[kimi] $*"; }
warn() { echo "[kimi] WARN: $*" >&2; }
err()  { echo "[kimi] ERROR: $*" >&2; }

ensure_dirs() {
  mkdir -p "$SCRATCH_DIR" "$LOG_DIR" "$BACKUP_DIR" "$STATE_DIR" 2>/dev/null || true
  # The backup holds config.toml, and that holds the provider API key.
  chmod 700 "$BACKUP_DIR" 2>/dev/null || true
}

# Point <data dir>/logs at the scratchpad. If Kimi already wrote a real
# directory there (it does on first run, before this ever gets a chance), move
# what's in it across rather than throwing the logs away.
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

# Copy config + identity out to the scratchpad backup, skipping files that
# already match. Quiet by design: this runs on every start and on a timer.
_copy_out() {
  local src="$1" dst="$2" sz
  sz="$(stat -c %s "$src" 2>/dev/null || echo 0)"
  [ "$sz" -gt "$BACKUP_MAX_BYTES" ] && return 1
  cmp -s "$src" "$dst" 2>/dev/null && return 1
  cp -p "$src" "$dst" 2>/dev/null || return 1
  if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
  return 0
}

do_backup() {
  ensure_dirs
  local g src dst copied=0
  for g in "${BACKUP_GLOBS[@]}"; do
    for src in "$STATE_DIR"/$g; do
      [ -f "$src" ] || continue
      _copy_out "$src" "$BACKUP_DIR/$(basename "$src")" && copied=$((copied + 1))
    done
  done
  local d
  for d in "${BACKUP_DIRS[@]}"; do
    [ -d "$STATE_DIR/$d" ] || continue
    mkdir -p "$BACKUP_DIR/$d" 2>/dev/null || continue
    chmod 700 "$BACKUP_DIR/$d" 2>/dev/null || true
    for src in "$STATE_DIR/$d"/*; do
      [ -f "$src" ] || continue
      _copy_out "$src" "$BACKUP_DIR/$d/$(basename "$src")" && copied=$((copied + 1))
    done
  done
  echo "$copied"
}

# Pull the backup back into the data dir. force=1 overwrites what's live;
# otherwise only missing files are filled in, which is what a fresh container
# (empty volume) needs and what must never clobber a newer live login.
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
  local d
  for d in "${BACKUP_DIRS[@]}"; do
    [ -d "$BACKUP_DIR/$d" ] || continue
    mkdir -p "$STATE_DIR/$d" 2>/dev/null || continue
    for src in "$BACKUP_DIR/$d"/*; do
      [ -f "$src" ] || continue
      dst="$STATE_DIR/$d/$(basename "$src")"
      [ -f "$dst" ] && [ "$force" != "1" ] && continue
      cp -p "$src" "$dst" 2>/dev/null || continue
      if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
      restored=$((restored + 1))
    done
  done
  echo "$restored"
}

# Reinstall the binary if it isn't there. The image installs it, so this only
# fires when someone wiped /opt/kimi-code or is running the script on a
# container built before Kimi was part of the image.
install_kimi() {
  local version="${1:-}"
  local helper="/usr/local/lib/verified-install.sh" manifest="/workspace/.devcontainer/installer-sha256s.txt" sha="${KIMI_INSTALLER_SHA256:-}"
  [ -x "$helper" ] || helper="/workspace/.devcontainer/bin/verified-install.sh"
  [ -n "$sha" ] || sha="$(awk '$1 == "kimi" {print $2; exit}' "$manifest" 2>/dev/null || true)"
  [ -n "$sha" ] || { err "missing pinned SHA-256 for kimi installer"; return 1; }
  mkdir -p "$INSTALL_DIR" 2>/dev/null || true
  KIMI_INSTALL_DIR="$INSTALL_DIR" KIMI_NO_MODIFY_PATH=1 KIMI_VERSION="$version" \
    "$helper" "$INSTALL_BASE/install.sh" "$sha" || return 1
}

ensure_installed() {
  [ -x "$BIN" ] && return 0
  info "binary missing at $BIN - installing..."
  install_kimi || { err "install failed"; return 1; }
}

# The image puts $INSTALL_DIR/bin on PATH for every shell (see the ENV in the
# Dockerfile), which is what a non-interactive `bash -c kimi ...` needs. On a
# container built before Kimi was part of the image there is no such ENV, so
# fall back to a symlink in ~/.local/bin - already on PATH, and harmless once
# the real ENV exists because this then does nothing.
wire_path() {
  case ":${PATH:-}:" in *":$INSTALL_DIR/bin:"*) return 0 ;; esac
  local d="$HOME/.local/bin"
  mkdir -p "$d" 2>/dev/null || return 0
  ln -sfn "$BIN" "$d/kimi" 2>/dev/null \
    && info "linked $d/kimi -> $BIN (this container predates the image install)"
}

sync_running() {
  local pid
  [ -f "$SYNC_PID_FILE" ] || return 1
  pid="$(cat "$SYNC_PID_FILE" 2>/dev/null)"
  [ -n "$pid" ] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  # Cross-check /proc rather than pgrep -f: that pattern also matches any shell
  # whose command line merely mentions __sync-loop, including a human debugging
  # this script.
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

# Kimi rewrites config.toml itself on `/login`, `/model`, `/theme` and friends,
# and there's no hook to hang off, so poll. Cheap: a handful of cmp'd small
# files every couple of minutes.
cmd_sync_loop() {
  ensure_dirs
  echo $$ > "$SYNC_PID_FILE"
  trap 'rm -f "$SYNC_PID_FILE"' EXIT
  while sleep "$SYNC_INTERVAL"; do
    do_backup >/dev/null 2>&1 || true
  done
}

logged_in() {
  grep -qE '^[[:space:]]*api_key[[:space:]]*=[[:space:]]*"[^"]+"' "$STATE_DIR/config.toml" 2>/dev/null
}

bin_version() {
  [ -x "$BIN" ] || { echo "not installed"; return; }
  "$BIN" --version 2>/dev/null | head -1 || echo "unknown"
}

cfg_get() {
  sed -n -E "s|^${1}[[:space:]]*=[[:space:]]*\"?([^\"]*)\"?[[:space:]]*$|\1|p" \
    "$STATE_DIR/config.toml" 2>/dev/null | head -1
}

print_banner() {
  info "Kimi Code $(bin_version) - run 'kimi' from $SCRATCH_DIR"
  info "work dir : $SCRATCH_DIR"
  info "data dir : $STATE_DIR   (named volume: sessions, cache, config)"
  info "binary   : $BIN"
  info "logs     : $LOG_DIR"
  info "backup   : $BACKUP_DIR   (survives rebuild and destroy)"
  info "model    : $(cfg_get default_model || echo '?')"
  if logged_in; then
    info "auth     : configured (provider key in config.toml)"
  else
    warn "auth     : not configured - run 'kimi login' inside the container"
  fi
}

cmd_ensure() {
  ensure_dirs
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
  info "logs     : $LOG_DIR ($(ls -1 "$LOG_DIR" 2>/dev/null | wc -l) file(s))$([ -L "$LIVE_LOG_DIR" ] && echo ' [linked]' || echo ' [NOT linked - run ensure]')"
  info "backup   : $BACKUP_DIR ($(ls -1 "$BACKUP_DIR" 2>/dev/null | wc -l) entr(y/ies))$(sync_running && echo ' [auto-sync running]')"
  info "model    : $(cfg_get default_model || echo '?')"
  info "region   : $(cat "$STATE_DIR/region" 2>/dev/null || echo '?')"
  logged_in && info "auth     : configured" || warn "auth     : not configured - run 'kimi login'"
  info "sessions : $(ls -1 "$STATE_DIR/sessions" 2>/dev/null | wc -l) workspace(s) in $STATE_DIR/sessions"
}

cmd_logs() {
  local sub="${1:-list}"; shift 2>/dev/null || true
  local main="$LOG_DIR/kimi-code.log"
  case "$sub" in
    dir|path) echo "$LOG_DIR" ;;
    last|cat)
      [ -f "$main" ] || { err "no log yet at $main - run kimi once"; return 1; }
      cat "$main" ;;
    tail)
      [ -f "$main" ] || { err "no log yet at $main - run kimi once"; return 1; }
      tail -n "${1:-50}" -F "$main" ;;
    clean)
      rm -f "$LOG_DIR"/*.log 2>/dev/null
      info "cleared $LOG_DIR" ;;
    list|"")
      info "log dir : $LOG_DIR$([ -L "$LIVE_LOG_DIR" ] || echo '   (NOT linked - run ensure)')"
      ls -lt "$LOG_DIR" 2>/dev/null | sed 's/^/[kimi]   /' ;;
    *) err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

# Prompts and replies are not in the log file - they're in the per-workspace
# session store, which is where `kimi -S` reads them from too. Laid out as
# sessions/<workspace-id>/session_<uuid>/{state.json,agents,logs}, so the useful
# unit to list is the session directory, not the files inside it. Each session
# also carries its own logs/ - those are per-conversation and stay in the volume;
# $LOG_DIR only holds the process-wide kimi-code.log.
cmd_sessions() {
  local d="$STATE_DIR/sessions"
  [ -d "$d" ] || { info "no sessions yet"; return 0; }
  info "session store: $d   (resume with 'kimi -S')"
  info "index        : $STATE_DIR/session_index.jsonl"
  find "$d" -mindepth 2 -maxdepth 2 -type d -printf '%T@ %TY-%Tm-%Td %TH:%TM  %p\n' 2>/dev/null \
    | sort -rn | head -"${1:-20}" | cut -d' ' -f2- | sed 's/^/[kimi]   /'
}

cmd_backup() {
  local n
  n="$(do_backup)"
  info "backed up ${n:-0} changed file(s) to $BACKUP_DIR"
  ls -1 "$BACKUP_DIR" 2>/dev/null | sed 's/^/[kimi]   /'
}

cmd_restore() {
  if [ ! -d "$BACKUP_DIR" ] || [ -z "$(ls -A "$BACKUP_DIR" 2>/dev/null)" ]; then
    err "nothing to restore - $BACKUP_DIR is empty"
    return 1
  fi
  local n
  n="$(do_restore 1)"
  info "restored ${n:-0} file(s) from $BACKUP_DIR (overwriting live state)"
  info "start a new 'kimi' session to pick them up"
}

cmd_update() {
  local old new
  old="$(bin_version)"
  info "updating Kimi Code (current: $old)..."
  install_kimi "${1:-}" || { err "update failed"; return 1; }
  new="$(bin_version)"
  info "installed Kimi Code $new (was: $old)"
  do_backup >/dev/null
}

usage() {
  cat <<EOF
Usage: kimi-ctl.sh <command>

  ensure    Wire everything up: restore the backup into a fresh data dir,
            install the binary if missing, link the log dir onto the host,
            snapshot, and start the background backup loop. Idempotent; this
            is what startup.d/30-kimi.sh runs on every container start.
  status    Version, paths, model, region, login state, session count.
  logs      Show the log dir (subcommands: dir | last | tail [n] | clean).
            Kimi's log is $LOG_DIR/kimi-code.log.
  sessions  List the newest session files (the prompts/replies live here,
            not in the log).
  backup    Snapshot config.toml, identity and trust state to the scratchpad
            backup dir (also done automatically on start and every
            KIMI_SYNC_INTERVAL seconds, default ${SYNC_INTERVAL}s).
  restore   Push that backup back over the live data dir.
  update [version]
            Reinstall the binary (latest, or a specific version) into
            $INSTALL_DIR.
  version   Print the installed version.
  home      Print the data directory.

Kimi's working directory in this sandbox is $SCRATCH_DIR.
EOF
}

case "${1:-ensure}" in
  ensure|start) cmd_ensure ;;
  status)   cmd_status ;;
  logs)     shift; cmd_logs "$@" ;;
  sessions) shift; cmd_sessions "$@" ;;
  backup)   cmd_backup ;;
  restore)  cmd_restore ;;
  update)   shift; cmd_update "$@" ;;
  version)  echo "Kimi Code: $(bin_version)" ;;
  home)     echo "$STATE_DIR" ;;
  sync-stop) stop_sync; info "backup loop stopped" ;;
  __sync-loop) cmd_sync_loop ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
