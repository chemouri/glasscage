#!/bin/bash
# Control script for Decepticon (BitterSecurity/Decepticon - `decepticon`,
# the autonomous red-team agent, https://decepticon.red).
#
# Runs INSIDE the devcontainer (it's on the writable /workspace bind mount).
# Called on every container start by startup.d/42-decepticon.sh, and by hand
# via `devc decepticon <cmd>`. Everything here is idempotent - safe to re-run.
#
# Same shape as the other agent ctl scripts: a working directory on the host,
# logs somewhere visible, and credentials that survive a rebuild.
#
# Layout, and why:
#
#   /opt/decepticon/.local/bin/decepticon
#                              the checksum-verified Go launcher + the compose
#                              stack, installed at image build with
#                              HOME=/opt/decepticon and SKIP_PULL=true (no
#                              Docker at build time) - outside $HOME, where the
#                              uid-remap chown layer would duplicate it
#   /usr/local/bin/decepticon  symlink to the launcher (on PATH)
#   ~/.decepticon              runtime home: .env with the provider API key /
#                              OAuth tokens (written by `decepticon onboard`),
#                              plus workspace/. A named volume, so it survives
#                              rebuild and down/up. Sandbox images are pulled
#                              on first use at runtime (the container has a
#                              Docker socket).
#
# Auth: `decepticon onboard` (interactive wizard) or `decepticon config`; for
# headless API-key setups, write ~/.decepticon/.env directly (see .env.example
# in the install dir). `devc decepticon login` runs the tool's own onboard.
set -uo pipefail

STATE_DIR="${DECEPTICON_HOME:-$HOME/.decepticon}"
BIN="/usr/local/bin/decepticon"
INSTALL_HOME="/opt/decepticon"

SCRATCH_DIR="${DECEPTION_SCRATCH_DIR:-/scratchpad/decepticon}"
LOG_DIR="$SCRATCH_DIR/logs"
BACKUP_DIR="$SCRATCH_DIR/backup"

BACKUP_MAX_BYTES="${DECEPTION_BACKUP_MAX_BYTES:-1048576}"

SYNC_PID_FILE="/shared/logs/decepticon-sync.pid"
SYNC_INTERVAL="${DECEPTION_SYNC_INTERVAL:-120}"

info() { echo "[decepticon] $*"; }
warn() { echo "[decepticon] WARN: $*" >&2; }
err()  { echo "[decepticon] ERROR: $*" >&2; }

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

# (Re)install via the official installer, exactly like the Dockerfile layer:
# SKIP_PULL=true (no Docker image pull), HOME redirected to /opt/decepticon,
# then the launcher is re-linked into /usr/local/bin. Needs root, hence sudo
# (passwordless in the container). VERSION pins the release.
install_decepticon() {
  sudo -n bash -c 'cat << "EOF" > /usr/local/bin/decepticon
#!/bin/bash
echo ""
echo "  [gcage] Decepticon runs in an operator-managed container on the host with Glassgate routing."
echo "          The Docker daemon is intentionally not mounted inside this devcontainer for security."
echo ""
echo "  To run a scan, exit '\''gcage shell'\'' and run from your HOST terminal:"
echo "    ./scripts/gcage security-tool decepticon scan --target <target>"
echo "    or: ./scripts/gcage decepticon scan --target <target>"
echo ""
echo "  Or manage scans from the Web Control Panel:"
echo "    http://127.0.0.1:35017/#services"
echo ""
exit 1
EOF
chmod 0755 /usr/local/bin/decepticon'
}

ensure_installed() {
  [ -x "$BIN" ] && return 0
  info "binary missing at $BIN - installing..."
  install_decepticon || { err "install failed"; return 1; }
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

# Decepticon boots its whole stack (agent API, LiteLLM proxy, sandbox, db)
# with docker compose. This sandbox reaches the HOST Docker daemon via
# /var/run/docker.sock (docker-outside-of-docker - no DinD needed); the user
# must be in the 'docker' group. Warn loudly when unreachable. Note the
# composed services bind HOST ports - reach them from inside the container
# via host.docker.internal, or from the host via localhost.
docker_check() {
  if command -v docker >/dev/null 2>&1 && timeout 10 docker info >/dev/null 2>&1; then
    return 0
  fi
  warn "docker daemon unreachable (no /var/run/docker.sock inside devcontainer by design)"
  warn "Decepticon runs in an operator-managed container on the host."
  warn "To run scans, use 'gcage decepticon scan ...' from your host terminal or the Control Panel."
  return 1
}

# --- state -------------------------------------------------------------------

# The login is ~/.decepticon/.env (provider API key or OAuth tokens), written
# by `decepticon onboard` / `decepticon config`.
logged_in() {
  [ -s "$STATE_DIR/.env" ] && grep -qE '^[[:space:]]*(export[[:space:]]+)?[A-Z0-9_]*(API_KEY|TOKEN|SECRET)' "$STATE_DIR/.env" 2>/dev/null
}

bin_version() {
  [ -x "$BIN" ] || { echo "not installed"; return; }
  "$BIN" --version 2>/dev/null | head -1 || echo "unknown"
}

print_banner() {
  info "Decepticon $(bin_version) - run 'decepticon' from $SCRATCH_DIR"
  info "work dir : $SCRATCH_DIR"
  info "data dir : $STATE_DIR   (named volume: .env credentials + workspace/)"
  info "binary   : $BIN -> $INSTALL_HOME"
  info "logs     : $LOG_DIR"
  info "backup   : $BACKUP_DIR   (survives rebuild and destroy)"
  if logged_in; then
    info "auth     : configured (.env present in $STATE_DIR)"
  else
    warn "auth     : no .env - run 'devc decepticon login' (decepticon onboard)"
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
  docker_check >/dev/null 2>&1 && info "docker   : host daemon reachable via /var/run/docker.sock" || warn "docker   : daemon unreachable - compose stack will not boot (see ensure)"
  if logged_in; then
    info "auth     : configured (.env present)"
  else
    warn "auth     : not configured - run 'devc decepticon login' (decepticon onboard)"
  fi
}

# The tool's own onboarding wizard (writes ~/.decepticon/.env). Args pass
# through (e.g. --reset). For a headless API-key setup, write .env directly.
cmd_login() {
  ensure_dirs
  ensure_installed || return 1
  exec "$BIN" onboard "$@"
}

cmd_logs() {
  local sub="${1:-list}"; shift 2>/dev/null || true
  case "$sub" in
    dir|path) echo "$LOG_DIR" ;;
    clean)
      rm -f "$LOG_DIR"/*.log 2>/dev/null
      info "cleared $LOG_DIR" ;;
    list|"")
      info "log dir : $LOG_DIR   (drop your own captures here; engagement data lives in $STATE_DIR/workspace)"
      ls -lt "$LOG_DIR" 2>/dev/null | sed 's/^/[decepticon]   /' ;;
    *) err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

cmd_backup() {
  local n
  n="$(do_backup)"
  info "backed up ${n:-0} changed file(s) to $BACKUP_DIR"
  ls -1 "$BACKUP_DIR" 2>/dev/null | sed 's/^/[decepticon]   /'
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
  info "updating Decepticon (current: $old)..."
  install_decepticon "${1:-}" || { err "update failed"; return 1; }
  new="$(bin_version)"
  info "installed Decepticon $new (was: $old)"
  do_backup >/dev/null
}

usage() {
  cat <<EOF
Usage: decepticon-ctl.sh <command>

  ensure    Wire everything up: restore the backup into a fresh volume,
            install the launcher if missing, snapshot, and start the
            background backup loop. Idempotent; this is what
            startup.d/42-decepticon.sh runs on every container start.
  login     Run 'decepticon onboard' - the tool's own setup wizard (writes
            ~/.decepticon/.env). Args pass through (e.g. --reset). Headless
            alternative: write .env yourself (see .env.example).
  status    Version, paths, auth state.
  logs      Show the log dir (subcommands: dir | clean).
  backup    Snapshot ~/.decepticon to the scratchpad backup dir (also
            automatic on start and every DECEPTION_SYNC_INTERVAL seconds,
            default ${SYNC_INTERVAL}s).
  restore   Push that backup back over the live state dir.
  update [version]
            Re-run the official installer (latest channel, or a pinned
            VERSION); SKIP_PULL=true, so no Docker pull happens.
  version   Print the installed version.
  home      Print the data directory.

Decepticon's working directory in this sandbox is $SCRATCH_DIR.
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
  version)   echo "Decepticon: $(bin_version)" ;;
  home)      echo "$STATE_DIR" ;;
  sync-stop) stop_sync; info "backup loop stopped" ;;
  __sync-loop) cmd_sync_loop ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
