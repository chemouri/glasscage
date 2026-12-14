#!/usr/bin/env bash
# Sandbox wrapper around the portable virtual-desktop module
# (virtual-desktop/bin/display-ctl.sh).
#
# Runs INSIDE the devcontainer. Called on container start by
# startup.d/10-display.sh and by hand via `devc display <cmd>`.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

export DESKTOP_APPS_DIR="${DESKTOP_APPS_DIR:-$SCRIPT_DIR/desktop-apps}"
export DESKTOP_CTL_BIN="${DESKTOP_CTL_BIN:-$SCRIPT_DIR/desktop-ctl.sh}"
export DESKTOP_BROWSER_BIN="${DESKTOP_BROWSER_BIN:-$SCRIPT_DIR/desktop-browser.sh}"
export DESKTOP_FILES_ROOT="${DESKTOP_FILES_ROOT:-/scratchpad}"

exec "$REPO_ROOT/virtual-desktop/bin/display-ctl.sh" "$@"
