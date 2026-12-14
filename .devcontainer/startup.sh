#!/bin/bash
# Container startup orchestrator - wired to postStartCommand in
# devcontainer.json, so it runs every time the container starts (not just on
# create). Starts this sandbox's background services, then runs whatever you've
# dropped into startup.d/.
#
# Deliberately NOT `set -e`: one service failing to start must not stop the
# rest, and a failed startup must never block the container from coming up.
# Everything here is idempotent, so running it twice is harmless.
#
# To add your own startup commands, drop an executable *.sh into startup.d/ -
# don't edit this file (it's version-controlled and will be updated).
set -uo pipefail

STARTUP_D="${STARTUP_D:-/workspace/startup.d}"
LOG="${STARTUP_LOG:-/shared/logs/startup.log}"

log() {
  echo "[startup $(date '+%H:%M:%S')] $*" | tee -a "$LOG"
}

mkdir -p "$(dirname "$LOG")" 2>/dev/null || true
log "=== container startup ==="

# --- built-in services -------------------------------------------------------

# Load tool_enabled() helper so INSTALL_SENTINEL=0 cleanly skips startup.
if [ -f /workspace/scripts/_tools.sh ]; then
  # shellcheck source=/workspace/scripts/_tools.sh
  . /workspace/scripts/_tools.sh
fi
type tool_enabled >/dev/null 2>&1 || tool_enabled() { return 0; }

# Network monitoring (pure-Rust Glassgate). Its own `start` is a no-op
# if already running, and INSTALL_SENTINEL=0 skips it cleanly.
if ! tool_enabled sentinel; then
  log "sentinel disabled (INSTALL_SENTINEL=0 in .devcontainer/tools.env), skipping"
elif command -v sentinel >/dev/null 2>&1; then
  log "starting sentinel..."
  sentinel start 2>&1 | tee -a "$LOG"
else
  log "WARN: sentinel not installed, skipping (post_install.py should have installed it)"
fi

# multica's local agent runtime. `daemon start` exits 0 and no-ops when it's
# already up, so this is safe on every restart.
if command -v multica >/dev/null 2>&1; then
  log "starting multica daemon..."
  multica daemon start 2>&1 | tee -a "$LOG"
  # Clear runtime registrations this sandbox left behind on earlier rebuilds.
  # Scoped to our own device name - see the safety note in multica-gc.sh.
  if [ -x /workspace/.devcontainer/multica-gc.sh ]; then
    /workspace/.devcontainer/multica-gc.sh 2>&1 | tee -a "$LOG"
  fi
else
  log "WARN: multica not installed, skipping"
fi

# --- user drop-ins -----------------------------------------------------------

if [ -d "$STARTUP_D" ]; then
  # Sorted so a numeric prefix (10-, 20-, ...) controls ordering.
  for script in "$STARTUP_D"/*.sh; do
    [ -e "$script" ] || continue   # no matches - the glob stayed literal
    log "running $(basename "$script")..."
    bash "$script" 2>&1 | tee -a "$LOG"
    status=${PIPESTATUS[0]}
    if [ "$status" -ne 0 ]; then
      log "WARN: $(basename "$script") exited $status (continuing)"
    fi
  done
else
  log "no startup.d/ directory, skipping user drop-ins"
fi

log "=== startup complete ==="
exit 0
