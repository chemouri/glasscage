#!/bin/bash
# Shared helper, sourced by scripts/gcage, skills/sync-skills.sh and the
# startup.d/ hooks - not meant to be run directly. Reads
# .devcontainer/tools.env, the switchboard for which optional tools the image
# ships (see that file). The file is parsed, never sourced.
#
# Works on the host and inside the container: it defaults to the tools.env next
# to this script's repo checkout, and .devcontainer is mounted at
# /workspace/.devcontainer, so both see the same file. Pass a path as the
# second argument (or set TOOLS_ENV_FILE) to look at another checkout.
#
# A missing file, a missing key or an empty value all mean "enabled", so
# nothing changes for anyone who has not touched tools.env.

_TOOLS_SH_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOLS_ENV_FILE="${TOOLS_ENV_FILE:-$_TOOLS_SH_DIR/../.devcontainer/tools.env}"

# On Windows Git Bash, %LOCALAPPDATA%\Microsoft\WindowsApps\python3.exe is a
# 0-byte Microsoft Store alias that exits 49 instead of running Python. When
# python3 is missing or resolves to WindowsApps, fall back to a working
# `python` or `py -3` interpreter.
_gcage_py3_path="$(command -v python3 2>/dev/null || true)"
if [[ -z "$_gcage_py3_path" || "$_gcage_py3_path" == *WindowsApps* ]]; then
  if command -v python >/dev/null 2>&1 && python -c 'import sys; raise SystemExit(0 if sys.version_info[0] >= 3 else 1)' >/dev/null 2>&1; then
    python3() { python "$@"; }
  elif command -v py >/dev/null 2>&1 && py -3 -c 'import sys; raise SystemExit(0 if sys.version_info[0] >= 3 else 1)' >/dev/null 2>&1; then
    python3() { py -3 "$@"; }
  fi
fi
unset _gcage_py3_path

# Every tool with a switch, in Dockerfile order. Lower-case names, matching the
# INSTALL_<NAME> keys upper-cased.
# shellcheck disable=SC2034
TOOL_NAMES=(claude multica agy devin cliproxy omniroute aistudio2api gflow kimi grok kiro vibe cursor qoder-cli qoder-ide trae-ide openwork t3-code strix decepticon openhack rea sentinel)

# tool_env_key <name> - the INSTALL_<KEY> in tools.env for a tool name.
# Mostly identity (with '-' -> '_', e.g. trae-ide -> INSTALL_TRAE_IDE), but
# some keys were named before the tool (decepticon -> INSTALL_DECEPTION) -
# without this map those switches silently never matched.
# Keep Bash 3.2 compatible (macOS ships /bin/bash 3.2 without ${var^^}/${var,,}).
tool_env_key() {
  case "$1" in
    decepticon) echo "INSTALL_DECEPTION" ;;
    *) echo "INSTALL_$(printf '%s' "$1" | tr '[:lower:]-' '[:upper:]_')" ;;
  esac
}

# tool_enabled <name> [env-file]  - exit 0 if enabled, 1 if disabled.
# Also honors an optional git-ignored tools.local.env next to tools.env so
# per-machine overrides never dirty git.
tool_enabled() {
  local key file="${2:-$TOOLS_ENV_FILE}" local_file val=""
  key="$(tool_env_key "$1")"
  local_file="$(dirname "$file")/tools.local.env"
  if [ -f "$local_file" ]; then
    val="$(sed -n -E "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*([^#[:space:]]*).*/\1/p" "$local_file" | tail -1)"
  fi
  if [ -z "$val" ] && [ -f "$file" ]; then
    val="$(sed -n -E "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*([^#[:space:]]*).*/\1/p" "$file" | tail -1)"
  fi
  [ -n "$val" ] || return 0
  val="${val//[\"\']/}"
  val="$(printf '%s' "$val" | tr '[:upper:]' '[:lower:]')"
  case "$val" in
    0|false|no|off) return 1 ;;
    *) return 0 ;;
  esac
}

# tool_skip_if_disabled <name> - for startup.d hooks: say so and exit 0.
tool_skip_if_disabled() {
  if ! tool_enabled "$1"; then
    echo "[startup] $1 disabled ($(tool_env_key "$1")=0 in .devcontainer/tools.env), skipping"
    exit 0
  fi
}
