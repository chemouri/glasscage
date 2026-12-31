#!/bin/bash
# Tool-agnostic desktop browser launcher for the virtual X11 display (:99).
#
# Runs INSIDE the devcontainer. Registered as:
#   - $BROWSER in .devcontainer/devcontainer.json
#   - x-scheme-handler/http, x-scheme-handler/https, text/html via XDG .desktop
#   - `devc display browser [url]` and Openbox root menu
#
# Reuses whichever GUI browser binary is already present in the container
# (Camoufox from aistudio2api/geminiweb by default, or any system Firefox/
# Chromium if installed), isolated into its own desktop profile so interactive
# browsing and OAuth sign-in flows (e.g. Trae IDE, CLI tools) never collide
# with gateway automation profiles.
set -uo pipefail

DISPLAY_NUM="${DISPLAY_NUM:-:99}"
LOG_DIR="${DISPLAY_LOG_DIR:-/shared/logs}"
LOG_FILE="$LOG_DIR/desktop-browser.log"
PROFILE_DIR="${DEVC_BROWSER_PROFILE:-$HOME/.config/devc-browser/profile}"
FOREGROUND=0

if [ "${1:-}" = "--fg" ]; then
  FOREGROUND=1
  shift
fi
if [ "${1:-}" = "--" ]; then
  shift
fi

info() { echo "[desktop-browser] $*" >>"$LOG_FILE" 2>/dev/null || true; }
err()  { echo "[desktop-browser] ERROR: $*" >&2; }

find_browser() {
  local cand
  if [ -n "${DEVC_BROWSER_BIN:-}" ] && [ -x "$DEVC_BROWSER_BIN" ]; then
    echo "$DEVC_BROWSER_BIN"
    return 0
  fi
  for cand in \
    "$HOME/.aistudio2api/runtime/camoufox/camoufox" \
    "$HOME/.geminiweb/runtime/camoufox/camoufox"; do
    if [ -f "$cand" ]; then
      [ -x "$cand" ] || chmod u+x "$cand" 2>/dev/null || true
      if [ -x "$cand" ]; then
        echo "$cand"
        return 0
      fi
    fi
  done
  for cand in firefox firefox-esr chromium chromium-browser google-chrome; do
    if command -v "$cand" >/dev/null 2>&1; then
      command -v "$cand"
      return 0
    fi
  done
  return 1
}

ensure_camoufox_runtime() {
  local bin="$1"
  local bdir
  bdir="$(dirname "$bin")"
  # Ensure companion ELF binaries (e.g. camoufox-bin) keep owner exec bits, and
  # maintain a hardlink (or copy) named `devc-browser` next to camoufox so
  # /proc/<pid>/comm is `devc-browser` rather than `camoufox` — keeping
  # interactive desktop browsing isolated from aistudio2api/gemini-web2api's
  # strict Google-only egress rules.
  local companion="$bdir/camoufox-bin"
  if [ -f "$companion" ] && [ ! -x "$companion" ]; then
    chmod u+x "$companion" 2>/dev/null || true
  fi
  local alias_bin="$bdir/devc-browser"
  ln -f "$bin" "$alias_bin" 2>/dev/null || cp -f "$bin" "$alias_bin" 2>/dev/null || true
  chmod u+x "$alias_bin" 2>/dev/null || true

  # Ensure distribution/policies.json trusts Glasstap CA(s) instead of
  # any stale legacy CA path.
  local pdir="$bdir/distribution"
  local pfile="$pdir/policies.json"
  mkdir -p "$pdir" 2>/dev/null || return 0
  python3 - "$pfile" <<'PY' 2>/dev/null || true
import json, os, sys

pfile = sys.argv[1]
ca_candidates = [
    "/usr/local/share/ca-certificates/glasstap-ca.crt",
    "/usr/local/share/ca-certificates/glasstap-host-ca.crt",
    "/usr/local/share/ca-certificates/glassgate-ca.crt",
    "/usr/local/share/ca-certificates/glassgate-host-ca.crt",
    "/usr/local/share/ca-certificates/egress-sentinel-ca.crt",
    "/usr/local/share/ca-certificates/egress-sentinel-host-ca.crt",
]
certs = [c for c in ca_candidates if os.path.isfile(c)]
if not certs:
    certs = ca_candidates

data = {}
if os.path.isfile(pfile):
    try:
        with open(pfile, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}

policies = data.setdefault("policies", {})
cur = policies.get("Certificates", {})
want = {"ImportEnterpriseRoots": True, "Install": certs}
if cur != want:
    policies["Certificates"] = want
    with open(pfile, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
PY
}

seed_firefox_profile() {
  mkdir -p "$PROFILE_DIR" 2>/dev/null || true
  local user_js="$PROFILE_DIR/user.js"
  if [ ! -f "$user_js" ] || grep -q 'devc-managed' "$user_js" 2>/dev/null; then
    local conf proto proto_prefs=""
    for conf in "$SCRIPT_DIR"/desktop-apps/*.conf; do
      [ -f "$conf" ] || continue
      proto="$(bash -c 'source "$1" >/dev/null 2>&1; printf "%s" "${DESKTOP_URL_PROTOCOL:-}"' _ "$conf" 2>/dev/null || true)"
      [ -n "$proto" ] || continue
      proto_prefs+="user_pref(\"network.protocol-handler.expose.$proto\", false);\n"
      proto_prefs+="user_pref(\"network.protocol-handler.external.$proto\", true);\n"
    done
    {
      cat <<'EOF'
// devc-managed: desktop browser profile defaults for the virtual display.
// Allow custom desktop URI schemes (e.g. trae://) to hand off to XDG handlers
// registered by display-ctl.sh for OAuth callbacks.
user_pref("network.protocol-handler.external-default", true);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.tabs.warnOnClose", false);
EOF
      [ -n "${DEVC_BROWSER_MARIONETTE_PORT:-}" ] && printf 'user_pref("marionette.port", %s);\n' "$DEVC_BROWSER_MARIONETTE_PORT"
      [ -n "$proto_prefs" ] && printf '%b' "$proto_prefs"
    } > "$user_js"
  fi
}

BIN="$(find_browser)" || {
  err "no GUI browser found in container (expected Camoufox under ~/.aistudio2api/runtime/camoufox/camoufox or Firefox/Chromium in PATH)"
  exit 1
}

mkdir -p "$LOG_DIR" 2>/dev/null || true

# Make sure the virtual display is up before opening a window.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -x "$SCRIPT_DIR/display-ctl.sh" ]; then
  "$SCRIPT_DIR/display-ctl.sh" start >/dev/null 2>&1 || true
fi

export DISPLAY="${DISPLAY:-$DISPLAY_NUM}"
# Keep XDG handlers working even when launched from a minimal environment.
export XDG_DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
export XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"

args=()
case "$(basename "$BIN")" in
  camoufox*)
    ensure_camoufox_runtime "$BIN"
    local_alias="$(dirname "$BIN")/devc-browser"
    [ -x "$local_alias" ] && BIN="$local_alias"
    seed_firefox_profile
    if ! pgrep -f "$PROFILE_DIR" >/dev/null 2>&1; then
      rm -f "$PROFILE_DIR/.parentlock" "$PROFILE_DIR/lock" "$PROFILE_DIR/.startup-incomplete" 2>/dev/null || true
    fi
    args+=(--display="$DISPLAY" --profile "$PROFILE_DIR")
    [ -n "${DEVC_BROWSER_MARIONETTE_PORT:-}" ] && args+=(--marionette)
    if [ $# -gt 0 ] || pgrep -f "$PROFILE_DIR" >/dev/null 2>&1; then
      args+=(--new-window)
    fi
    ;;
  firefox*)
    seed_firefox_profile
    if ! pgrep -f "$PROFILE_DIR" >/dev/null 2>&1; then
      rm -f "$PROFILE_DIR/.parentlock" "$PROFILE_DIR/lock" "$PROFILE_DIR/.startup-incomplete" 2>/dev/null || true
    fi
    args+=(--display="$DISPLAY" --profile "$PROFILE_DIR")
    [ -n "${DEVC_BROWSER_MARIONETTE_PORT:-}" ] && args+=(--marionette)
    if [ $# -gt 0 ] || pgrep -f "$PROFILE_DIR" >/dev/null 2>&1; then
      args+=(--new-window)
    fi
    ;;
  chromium*|google-chrome*)
    mkdir -p "$PROFILE_DIR" 2>/dev/null || true
    args+=(--no-sandbox --disable-gpu --disable-dev-shm-usage --user-data-dir="$PROFILE_DIR")
    ;;
esac

if [ $# -gt 0 ]; then
  args+=(-- "$@")
fi

info "launching $BIN ${args[*]}"
if [ "$FOREGROUND" = "1" ]; then
  exec "$BIN" "${args[@]}"
else
  # Double-fork into a detached session with stdin/stdout/stderr redirected
  # before returning so interactive `docker exec -it` PTY teardown (SIGHUP)
  # cannot kill the browser before setsid()/exec() completes.
  python3 - "$LOG_FILE" "$BIN" "${args[@]}" <<'PY'
import os, sys

log_file = sys.argv[1]
cmd = sys.argv[2:]

pid1 = os.fork()
if pid1 > 0:
    os.waitpid(pid1, 0)
    sys.exit(0)

os.setsid()
pid2 = os.fork()
if pid2 > 0:
    os._exit(0)

devnull = os.open(os.devnull, os.O_RDONLY)
logfd = os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
os.dup2(devnull, 0)
os.dup2(logfd, 1)
os.dup2(logfd, 2)
if devnull > 2:
    os.close(devnull)
if logfd > 2:
    os.close(logfd)

os.execvp(cmd[0], cmd)
PY
fi
