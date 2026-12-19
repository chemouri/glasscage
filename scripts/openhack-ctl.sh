#!/bin/bash
# Control script for OpenHack (openhackai/OpenHack - AI source scanner and
# pentest harness with a web dashboard).
#
# Runs INSIDE the devcontainer, which has no Docker by design. The real work -
# the pinned binary, the dashboard, pentests - happens in the operator container
# `gcage-sec-openhack` that `gcage openhack ...` (scripts/security-runtime.py)
# manages from the HOST. This script is the devcontainer half of the seam:
#
#   * keeps the `openhack` stub on PATH (Dockerfile layer, re-created if lost)
#   * reads the state file the host runtime writes
#     (/scratchpad/security-tools/openhack/state.json: pin, dashboard port/URL)
#     so `status`, `url`, `version`, `home`, `logs` work from in here
#   * points the host-only actions (start/stop/update/backup/restore) at the
#     right `gcage openhack` command instead of failing obscurely
#
# Layout:
#   /scratchpad/security-tools/openhack/            host-side state root (bind mount)
#       .openhack/    OpenHack home: provider keys, scans, findings, notes
#       backup/       openhack-home.tgz written by `gcage openhack backup`
#                     (listed in scripts/_secret_paths.sh -> secrets/)
#       logs/         dashboard.log
#       ui.port       the free loopback port probed at first start
#       state.json    written by the host runtime
#
# Idempotent, safe to re-run. Called on every start by startup.d/43-openhack.sh.
set -uo pipefail

SEC_DIR="${OPENHACK_SEC_DIR:-/scratchpad/security-tools/openhack}"
STATE_FILE="$SEC_DIR/state.json"
HOME_DIR="$SEC_DIR/.openhack"
BACKUP_DIR="$SEC_DIR/backup"
LOG_DIR="$SEC_DIR/logs"
PLUGIN_JSON="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/security-tools/openhack.json"
STUB="/usr/local/bin/openhack"

info() { echo "[openhack] $*"; }
warn() { echo "[openhack] WARN: $*" >&2; }
err()  { echo "[openhack] ERROR: $*" >&2; }

pin_version() {
  python3 - "$PLUGIN_JSON" <<'PY' 2>/dev/null || echo unknown
import json, sys
print(json.load(open(sys.argv[1]))["version"])
PY
}

state_field() {
  [ -f "$STATE_FILE" ] || return 1
  python3 - "$STATE_FILE" "$1" <<'PY' 2>/dev/null
import json, sys
v = json.load(open(sys.argv[1])).get(sys.argv[2])
print("" if v is None else v)
PY
}

ensure_stub() {
  [ -x "$STUB" ] && return 0
  info "PATH stub missing at $STUB - recreating"
  sudo -n bash -c "printf '%s\n' '#!/bin/sh' \
    'echo \"[gcage] OpenHack runs in an operator container on the host (Docker is not mounted here).\"' \
    'echo \"        From your HOST terminal: gcage openhack provision --confirm   (first time)\"' \
    'echo \"                                 gcage openhack url                   (dashboard)\"' \
    'exit 1' > '$STUB' && chmod 0755 '$STUB'" || { err "could not recreate $STUB"; return 1; }
}

host_only() {
  err "'$1' needs Docker, which this container does not have."
  err "Run from your HOST terminal: gcage openhack $1"
  return 2
}

cmd_ensure() {
  ensure_stub || return 1
  info "pinned release : $(pin_version)  (scripts/security-tools/openhack.json)"
  if [ -f "$STATE_FILE" ]; then
    info "dashboard      : $(state_field ui_url)   (on the HOST; host loopback only, no login upstream)"
  else
    info "dashboard      : not provisioned yet - from the HOST run: gcage openhack provision --confirm"
  fi
  info "home           : $HOME_DIR"
  return 0
}

cmd_status() {
  info "pinned release : $(pin_version)"
  if [ ! -f "$STATE_FILE" ]; then
    warn "not provisioned (no $STATE_FILE) - from the HOST: gcage openhack provision --confirm"
    return 1
  fi
  info "dashboard      : $(state_field ui_url)"
  info "state written  : $(date -d "@$(state_field updated)" '+%F %T' 2>/dev/null || echo unknown)"
  info "home           : $HOME_DIR"
  info "backup         : $(ls -1 "$BACKUP_DIR" 2>/dev/null | wc -l) file(s) in $BACKUP_DIR"
  info "live status    : from the HOST run 'gcage openhack status' or 'gcage openhack doctor'"
}

cmd_url() {
  local url
  url="$(state_field ui_url)"
  [ -n "$url" ] || { err "no dashboard URL yet - provision from the HOST: gcage openhack provision --confirm"; return 1; }
  echo "$url"
}

cmd_logs() {
  if [ -f "$LOG_DIR/dashboard.log" ]; then tail -n "${1:-80}" "$LOG_DIR/dashboard.log"
  else warn "no log at $LOG_DIR/dashboard.log"; return 1; fi
}

usage() {
  cat <<EOF
Usage: openhack-ctl.sh <command>

  ensure|start  Check the PATH stub and print where the dashboard is. This is
                what startup.d/43-openhack.sh runs on every container start.
  status        Pin, dashboard URL and state paths (read from the host-written
                state file). Live container health: 'gcage openhack status'.
  url           Print the dashboard URL (probed free loopback port).
  logs [N]      Tail the dashboard log.
  version       Print the pinned release.
  home          Print OpenHack's data directory.
  stop|restart|backup|restore|update
                Need Docker: run 'gcage openhack <command>' on the HOST.
EOF
}

case "${1:-ensure}" in
  ensure|start) cmd_ensure ;;
  status)       cmd_status ;;
  url)          cmd_url ;;
  logs)         shift; cmd_logs "$@" ;;
  version)      echo "OpenHack: $(pin_version)" ;;
  home)         echo "$HOME_DIR" ;;
  stop|restart|backup|restore|update) host_only "$1" ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
