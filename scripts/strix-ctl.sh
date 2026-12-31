#!/bin/bash
# Control script for Strix (usestrix/strix - `strix`, the open-source AI
# pentesting agent).
#
# Runs INSIDE the devcontainer (it's on the writable /workspace bind mount).
# Called on every container start by startup.d/41-strix.sh, and by hand via
# `devc strix <cmd>`. Everything here is idempotent - safe to re-run.
#
# Same shape as vibe-ctl.sh: a working directory on the host, logs somewhere
# visible, and credentials that survive a rebuild.
#
# Layout, and why:
#
#   /opt/strix/tools|python    the uv-managed tool + its CPython (image build;
#                              outside $HOME on purpose - the uid-remap chown
#                              layer would duplicate the ~360 MB tool)
#   /usr/local/bin/strix       entry-point shim (uv tool bin dir; on PATH)
#   ~/.strix                   config (cli-config.json) + ChatGPT OAuth
#                              credentials from `strix auth login`. A named
#                              volume, so it survives rebuild and down/up.
#
# Auth is either an LLM API key (LLM_API_KEY + STRIX_LLM, any litellm
# provider - fully headless, no login command needed) or subscription OAuth:
# `strix auth login chatgpt [--manual]` (device flow; --manual prints a URL +
# code to enter on any browser - what `devc strix login` runs). Scans execute
# in a Docker sandbox (ghcr.io/usestrix/sandbox image, pulled on first run);
# the container has a Docker socket. Results land in strix_runs/ under the
# working directory.
set -uo pipefail

STATE_DIR="${STRIX_HOME:-$HOME/.strix}"
BIN="/usr/local/bin/strix"

SCRATCH_DIR="${STRIX_SCRATCH_DIR:-/scratchpad/strix}"
LOG_DIR="$SCRATCH_DIR/logs"
BACKUP_DIR="$SCRATCH_DIR/backup"

BACKUP_MAX_BYTES="${STRIX_BACKUP_MAX_BYTES:-1048576}"

SYNC_PID_FILE="/shared/logs/strix-sync.pid"
SYNC_INTERVAL="${STRIX_SYNC_INTERVAL:-120}"

info() { echo "[strix] $*"; }
warn() { echo "[strix] WARN: $*" >&2; }
err()  { echo "[strix] ERROR: $*" >&2; }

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

# Reinstall if the shim is gone (wiped /usr/local/bin, or an image that
# predates Strix). Same redirect-to-/opt as the Dockerfile; needs root for
# /usr/local/bin, hence sudo (passwordless in the container).
install_strix() {
  sudo -n bash -c 'cat << "EOF" > /usr/local/bin/strix
#!/bin/bash
echo ""
echo "  [gcage] Strix runs in an operator-managed container on the host with Glassgate routing."
echo "          The Docker daemon is intentionally not mounted inside this devcontainer for security."
echo ""
echo "  To run a scan, exit '\''gcage shell'\'' and run from your HOST terminal:"
echo "    ./scripts/gcage security-tool strix scan --target <target>"
echo "    or: ./scripts/gcage strix scan --target <target>"
echo ""
echo "  Or manage scans from the Web Control Panel:"
echo "    http://127.0.0.1:35017/#services"
echo ""
exit 1
EOF
chmod 0755 /usr/local/bin/strix'
}

ensure_installed() {
  [ -x "$BIN" ] && return 0
  info "binary missing at $BIN - installing..."
  install_strix || { err "install failed"; return 1; }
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

# --- docker check ------------------------------------------------------------

# Strix runs each scan in a Docker sandbox. This sandbox reaches the HOST
# Docker daemon via /var/run/docker.sock (docker-outside-of-docker - no DinD
# needed); the user must be in the 'docker' group. Warn loudly when the
# daemon is unreachable, because the failure otherwise only surfaces deep
# inside a scan run.
docker_check() {
  if command -v docker >/dev/null 2>&1 && timeout 10 docker info >/dev/null 2>&1; then
    return 0
  fi
  warn "docker daemon unreachable (no /var/run/docker.sock inside devcontainer by design)"
  warn "Strix runs in an operator-managed container on the host."
  warn "To run scans, use 'gcage strix scan --target <target>' from your host terminal or the Control Panel."
  return 1
}

# --- state -------------------------------------------------------------------

# Two auth modes: LLM_API_KEY in the env (headless, no login) or the ChatGPT
# subscription OAuth stored by `strix auth login`.
logged_in() {
  [ -n "${LLM_API_KEY:-}" ] && return 0
  [ -x "$BIN" ] || return 1
  grep -qiE "logged in|authenticated|active" < <("$BIN" auth status </dev/null 2>/dev/null) && return 0
  return 1
}

bin_version() {
  [ -x "$BIN" ] || { echo "not installed"; return; }
  "$BIN" --version 2>/dev/null | head -1 || echo "unknown"
}

print_banner() {
  info "Strix $(bin_version) - run 'strix -t <target>' from $SCRATCH_DIR"
  info "work dir : $SCRATCH_DIR   (scan results land in $SCRATCH_DIR/strix_runs/)"
  info "data dir : $STATE_DIR   (named volume: cli-config.json + OAuth)"
  info "binary   : $BIN -> /opt/strix"
  info "logs     : $LOG_DIR"
  info "backup   : $BACKUP_DIR   (survives rebuild and destroy)"
  if logged_in; then
    info "auth     : configured (LLM_API_KEY or strix auth)"
  else
    warn "auth     : none - export LLM_API_KEY+STRIX_LLM, or run 'devc strix login' (ChatGPT OAuth)"
  fi
}

cmd_ensure() {
  ensure_dirs
  local restored
  restored="$(do_restore 0)"
  [ "${restored:-0}" -gt 0 ] && info "restored $restored file(s) from $BACKUP_DIR"
  ensure_installed || return 1
  docker_check || true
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
  docker_check >/dev/null 2>&1 && info "docker   : host daemon reachable via /var/run/docker.sock" || warn "docker   : daemon unreachable - scans will fail (see ensure)"
  if logged_in; then
    info "auth     : configured"
    [ -x "$BIN" ] && "$BIN" auth status </dev/null 2>/dev/null | sed 's/^/[strix]   /' || true
  else
    warn "auth     : not configured - export LLM_API_KEY+STRIX_LLM or run 'devc strix login'"
  fi
}

# Subscription OAuth, headless: `strix auth login chatgpt --manual` prints a
# URL + code to complete on any browser. With LLM_API_KEY set there is
# nothing to do - say so instead of starting an OAuth flow.
cmd_login() {
  ensure_dirs
  ensure_installed || return 1
  if [ -n "${LLM_API_KEY:-}" ]; then
    info "LLM_API_KEY is set - no login needed; STRIX_LLM=${STRIX_LLM:-<unset, defaults apply>}"
    return 0
  fi
  exec "$BIN" auth login chatgpt --manual "$@"
}

cmd_logs() {
  local sub="${1:-list}"; shift 2>/dev/null || true
  case "$sub" in
    dir|path) echo "$LOG_DIR" ;;
    clean)
      rm -f "$LOG_DIR"/*.log 2>/dev/null
      info "cleared $LOG_DIR" ;;
    list|"")
      info "log dir : $LOG_DIR   (drop your own captures here; strix also writes strix_runs/ under $SCRATCH_DIR)"
      ls -lt "$LOG_DIR" 2>/dev/null | sed 's/^/[strix]   /' ;;
    *) err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

cmd_backup() {
  local n
  n="$(do_backup)"
  info "backed up ${n:-0} changed file(s) to $BACKUP_DIR"
  ls -1 "$BACKUP_DIR" 2>/dev/null | sed 's/^/[strix]   /'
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
  info "updating Strix (current: $old)..."
  install_strix "${1:-}" || { err "update failed"; return 1; }
  new="$(bin_version)"
  info "installed Strix $new (was: $old)"
  do_backup >/dev/null
}

usage() {
  cat <<EOF
Usage: strix-ctl.sh <command>

  ensure    Wire everything up: restore the backup into a fresh volume,
            install the tool if missing, snapshot, and start the background
            backup loop. Idempotent; this is what startup.d/41-strix.sh runs
            on every container start.
  login     ChatGPT subscription OAuth, headless: runs 'strix auth login
            chatgpt --manual' (prints a URL + code to complete on any
            browser). No-op when LLM_API_KEY is set (API-key mode needs no
            login). Extra args are passed through.
  status    Version, paths, auth state.
  logs      Show the log dir (subcommands: dir | clean).
  backup    Snapshot ~/.strix to the scratchpad backup dir (also automatic on
            start and every STRIX_SYNC_INTERVAL seconds, default ${SYNC_INTERVAL}s).
  restore   Push that backup back over the live state dir.
  update [version]
            Reinstall the tool (latest, or a specific X.Y.Z).
  version   Print the installed version.
  home      Print the data directory.

Strix's working directory in this sandbox is $SCRATCH_DIR.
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
  version)   echo "Strix: $(bin_version)" ;;
  home)      echo "$STATE_DIR" ;;
  sync-stop) stop_sync; info "backup loop stopped" ;;
  __sync-loop) cmd_sync_loop ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
