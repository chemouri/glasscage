#!/usr/bin/env bash
# Modular Virtual X11 Desktop controller (portable across projects).
#
# Can run either:
#   - Standalone inside virtual-desktop/Dockerfile or docker-compose.yml
#   - Inside an existing devcontainer sandbox (wrapped by scripts/display-ctl.sh)
#
# Architecture:
#   - Display backend (DISPLAY_BACKEND=auto|tigervnc|xvfb):
#       * tigervnc (default when Xtigervnc is installed): native X11 + RFB VNC
#         server in one C++ process with XRandR dynamic browser-window resizing
#         (-AcceptSetDesktopSize=1), UTF-8 ExtendedClipboard, fast framebuffer
#         diffing (-CompareFB 2), 0600 Unix socket (-rfbport -1 -nolisten tcp).
#       * xvfb fallback: Xvfb + x11vnc (-noxdamage -listen 127.0.0.1).
#   - Desktop UX:
#       * Openbox WM + sleek dark wallpaper (feh + live RandR resize watcher)
#       * tint2 dock/taskbar with clickable Apps menu + Browser + Terminal +
#         Files (pcmanfm) + auto-discovered managed desktop apps
#       * xfce4-terminal (dark theme, tabs) with xterm fallback
#       * Persistent user D-Bus session + unlocked gnome-keyring-daemon
#       * Seamless Firefox/Chrome/Safari noVNC clipboard bridge + floating
#         "In control / View only" + "Dynamic / Fit" pill overlay
#   - Capture & Computer-Use:
#       * ffmpeg screenshot & MP4 recording (auto-tracks live RandR resolution)
#       * Full xdotool / wmctrl / xrandr / xclip CLI via desktop-input.sh
#   - Security (always on):
#       * VNC server on a 0600 Unix socket, never a network listener
#       * noVNC served by novnc-gate.py behind a capability token: token -> HMAC
#         session cookie, strict Host/Origin checks, per-peer rate limiting
#       * one resize owner: viewers are view-only server side, so extra browser
#         windows can no longer fight over SetDesktopSize
#       * View-only URL mode (`url --view-only`) and `token` for agent automation
set -uo pipefail

VD_BIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VD_ROOT="$(cd "$VD_BIN_DIR/.." && pwd)"
VD_WEB_DIR="${VD_WEB_DIR:-$VD_ROOT/web}"
VD_ASSETS_DIR="${VD_ASSETS_DIR:-$VD_ROOT/assets}"

# Optional host-repo hooks (when running inside a sandbox with managed desktop apps)
DESKTOP_APPS_DIR="${DESKTOP_APPS_DIR:-}"
DESKTOP_CTL_BIN="${DESKTOP_CTL_BIN:-}"
DESKTOP_BROWSER_BIN="${DESKTOP_BROWSER_BIN:-}"
DESKTOP_FILES_ROOT="${DESKTOP_FILES_ROOT:-}"

# Auto-detect sandbox layout when not explicitly configured
if [ -z "$DESKTOP_APPS_DIR" ] && [ -d "$VD_ROOT/../scripts/desktop-apps" ]; then
  DESKTOP_APPS_DIR="$(cd "$VD_ROOT/../scripts/desktop-apps" && pwd)"
fi
if [ -z "$DESKTOP_CTL_BIN" ] && [ -x "$VD_ROOT/../scripts/desktop-ctl.sh" ]; then
  DESKTOP_CTL_BIN="$(cd "$VD_ROOT/../scripts" && pwd)/desktop-ctl.sh"
fi
if [ -z "$DESKTOP_BROWSER_BIN" ] && [ -x "$VD_ROOT/../scripts/desktop-browser.sh" ]; then
  DESKTOP_BROWSER_BIN="$(cd "$VD_ROOT/../scripts" && pwd)/desktop-browser.sh"
fi
if [ -z "$DESKTOP_FILES_ROOT" ]; then
  if [ -d /scratchpad ]; then DESKTOP_FILES_ROOT="/scratchpad"; else DESKTOP_FILES_ROOT="$HOME"; fi
fi

if [ -d /shared/logs ] && [ -w /shared/logs ]; then
  DEFAULT_LOG_DIR="/shared/logs"
else
  DEFAULT_LOG_DIR="/tmp/virtual-desktop/logs"
fi
if [ -d /shared/captures ] && [ -w /shared/captures ]; then
  DEFAULT_CAPTURES_DIR="/shared/captures"
else
  DEFAULT_CAPTURES_DIR="/tmp/virtual-desktop/captures"
fi

LOG_DIR="${DISPLAY_LOG_DIR:-$DEFAULT_LOG_DIR}"
CAPTURES_DIR="${DISPLAY_CAPTURES_DIR:-$DEFAULT_CAPTURES_DIR}"

SERVER_PID_FILE="$LOG_DIR/display-server.pid"
XVFB_PID_FILE="$LOG_DIR/display-xvfb.pid"
X11VNC_PID_FILE="$LOG_DIR/display-x11vnc.pid"
NOVNC_PID_FILE="$LOG_DIR/display-novnc.pid"
WM_PID_FILE="$LOG_DIR/display-wm.pid"
PANEL_PID_FILE="$LOG_DIR/display-panel.pid"
CLIP_PID_FILE="$LOG_DIR/display-clipboard.pid"
VNCCFG_PID_FILE="$LOG_DIR/display-vncconfig.pid"
RANDR_PID_FILE="$LOG_DIR/display-randr-watch.pid"
DBUS_PID_FILE="$LOG_DIR/display-dbus.pid"
DBUS_SOCK_FILE="$LOG_DIR/dbus-session.sock"
RECORD_PID_FILE="$LOG_DIR/display-record.pid"
RECORD_META_FILE="$LOG_DIR/display-record.meta"
RECORD_LOG_FILE="$LOG_DIR/display-record.log"
BACKEND_STATE_FILE="$LOG_DIR/display-backend.state"
VNC_TOKEN_FILE="$LOG_DIR/display-vnc.token"
GATE_KEY_FILE="$LOG_DIR/display-gate.key"
VNC_SOCK_FILE="$LOG_DIR/display-vnc.sock"
GATE_BIN="$VD_BIN_DIR/novnc-gate.py"
GATE_PYTHON="${DISPLAY_GATE_PYTHON:-python3}"
LOG_FILE="$LOG_DIR/display.log"

DISPLAY_BACKEND="${DISPLAY_BACKEND:-auto}"
DISPLAY_NUM="${DISPLAY_NUM:-:99}"
RESOLUTION="${DISPLAY_RESOLUTION:-1920x1080x24}"
DISPLAY_FPS="${DISPLAY_FPS:-30}"
BG_COLOR="${DISPLAY_BG_COLOR:-#141821}"
WALLPAPER="${DISPLAY_WALLPAPER:-$VD_ASSETS_DIR/wallpaper.png}"
APPS_ICON="${DISPLAY_APPS_ICON:-$VD_ASSETS_DIR/apps-icon.png}"
WM_BIN="${DEVC_WM_BIN:-openbox}"
PANEL_BIN="${DEVC_PANEL_BIN:-tint2}"
VNC_PORT="${VNC_PORT:-5900}"
NOVNC_PORT="${NOVNC_PORT:-7900}"
NOVNC_BIND="${NOVNC_BIND:-0.0.0.0}"
NOVNC_DIR="${NOVNC_DIR:-/usr/share/novnc}"

VNC_URL_HOST="http://127.0.0.1:${NOVNC_PORT}/"

info() { echo "[display] $*"; }
warn() { echo "[display] WARN: $*" >&2; }
err()  { echo "[display] ERROR: $*" >&2; }

ensure_dirs() {
  mkdir -p "$LOG_DIR" "$CAPTURES_DIR" 2>/dev/null || true
  if [ -f "$LOG_FILE" ]; then
    chmod 600 "$LOG_FILE" 2>/dev/null || true
    rotate_log_if_large "$LOG_FILE" "${DISPLAY_LOG_MAX_BYTES:-10485760}"
  else
    ( umask 0077; touch "$LOG_FILE" ) 2>/dev/null || true
  fi
}

rotate_log_if_large() {
  local file="$1" max_bytes="${2:-10485760}" sz
  [ -f "$file" ] || return 0
  sz="$(stat -c %s "$file" 2>/dev/null || echo 0)"
  if [ "${sz:-0}" -gt "$max_bytes" ]; then
    cp -f "$file" "${file}.1" 2>/dev/null || true
    chmod 600 "${file}.1" 2>/dev/null || true
    : > "$file" 2>/dev/null || true
    chmod 600 "$file" 2>/dev/null || true
  fi
}

resolve_backend() {
  case "${DISPLAY_BACKEND,,}" in
    tigervnc)
      command -v Xtigervnc >/dev/null 2>&1 && { echo "tigervnc"; return 0; }
      warn "Xtigervnc requested but missing - falling back to xvfb"
      echo "xvfb"
      ;;
    xvfb)
      echo "xvfb"
      ;;
    auto|"")
      if command -v Xtigervnc >/dev/null 2>&1; then
        echo "tigervnc"
      else
        echo "xvfb"
      fi
      ;;
    *)
      warn "unknown DISPLAY_BACKEND '$DISPLAY_BACKEND' - using auto"
      command -v Xtigervnc >/dev/null 2>&1 && echo "tigervnc" || echo "xvfb"
      ;;
  esac
}

active_backend() {
  if [ -f "$BACKEND_STATE_FILE" ]; then
    cat "$BACKEND_STATE_FILE" 2>/dev/null
    return 0
  fi
  if pgrep -f "Xtigervnc $DISPLAY_NUM" >/dev/null 2>&1; then
    echo "tigervnc"
  elif pgrep -f "Xvfb $DISPLAY_NUM" >/dev/null 2>&1; then
    echo "xvfb"
  else
    resolve_backend
  fi
}

live_resolution() {
  if command -v xdpyinfo >/dev/null 2>&1; then
    local dim
    dim="$(DISPLAY="$DISPLAY_NUM" xdpyinfo 2>/dev/null | awk '/dimensions:/{print $2; exit}')"
    if [[ "$dim" =~ ^[0-9]+x[0-9]+$ ]]; then
      echo "$dim"
      return 0
    fi
  fi
  local base="${RESOLUTION%x*}"
  if [[ "$base" =~ ^[0-9]+x[0-9]+$ ]]; then
    echo "$base"
  else
    echo "1920x1080"
  fi
}

is_tigervnc_running() {
  if [ -f "$SERVER_PID_FILE" ] && kill -0 "$(cat "$SERVER_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    grep -qa "Xtigervnc" "/proc/$(cat "$SERVER_PID_FILE" 2>/dev/null)/cmdline" 2>/dev/null && return 0
  fi
  pgrep -f "Xtigervnc $DISPLAY_NUM" >/dev/null 2>&1
}

is_xvfb_running() {
  if [ -f "$XVFB_PID_FILE" ] && kill -0 "$(cat "$XVFB_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  pgrep -f "Xvfb $DISPLAY_NUM" >/dev/null 2>&1
}

is_x11vnc_running() {
  if [ -f "$X11VNC_PID_FILE" ] && kill -0 "$(cat "$X11VNC_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  pgrep -f "x11vnc.*$DISPLAY_NUM" >/dev/null 2>&1
}

is_novnc_running() {
  if [ -f "$NOVNC_PID_FILE" ] && kill -0 "$(cat "$NOVNC_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  pgrep -f "novnc-gate\.py.*--port $NOVNC_PORT" >/dev/null 2>&1
}

is_running() {
  is_tigervnc_running || is_xvfb_running
}

# --- Capability token + gateway HMAC key (both 0600, always on) -------------

write_hex_secret() {
  local file="$1" bytes="$2"
  local tmp
  tmp="$(mktemp)"
  head -c "$bytes" /dev/urandom | od -An -tx1 | tr -d ' \n' > "$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$file"
}

ensure_gate_secrets() {
  ensure_dirs
  if [ ! -s "$VNC_TOKEN_FILE" ] || [ "$(stat -c %a "$VNC_TOKEN_FILE" 2>/dev/null)" != "600" ]; then
    write_hex_secret "$VNC_TOKEN_FILE" 16
  fi
  if [ ! -s "$GATE_KEY_FILE" ] || [ "$(stat -c %a "$GATE_KEY_FILE" 2>/dev/null)" != "600" ]; then
    write_hex_secret "$GATE_KEY_FILE" 32
  fi
}

gate_token() {
  ensure_gate_secrets
  cat "$VNC_TOKEN_FILE" 2>/dev/null
}

rotate_gate_token() {
  ensure_dirs
  write_hex_secret "$VNC_TOKEN_FILE" 16
  # stderr: `token --rotate` must stay pipeable (stdout = the new token only).
  echo "[display] token rotated; previously issued links no longer open the desktop" >&2
}

revoke_gate_sessions() {
  ensure_dirs
  write_hex_secret "$GATE_KEY_FILE" 32
  echo "[display] session HMAC key rotated; issued cookies and tab client ids revoked" >&2
}

# VNC listens on a 0600 Unix socket when the server supports it, so there is no
# TCP surface at all. Fallback keeps the old loopback-only TCP behaviour.
vnc_unix_socket_supported() {
  [ -n "$VNC_SOCK_FILE" ] || return 1
  case "${DISPLAY_VNC_UNIX:-auto}" in
    0|no|false) return 1 ;;
    1|yes|true) return 0 ;;
  esac
  # Xtigervnc prints its option list without leading dashes and exits non-zero,
  # so capture the text instead of trusting a `pipefail` pipeline status.
  local help
  help="$(Xtigervnc --help 2>&1 || true)"
  case "$help" in
    *rfbunixpath*) return 0 ;;
  esac
  return 1
}

# --- Display server backends -------------------------------------------------

do_start_tigervnc() {
  if ! command -v Xtigervnc >/dev/null 2>&1; then
    err "Xtigervnc not found (install tigervnc-standalone-server)"
    return 1
  fi
  if is_tigervnc_running; then
    echo "tigervnc" > "$BACKEND_STATE_FILE"
    return 0
  fi
  # If Xvfb was previously running on this display, stop it cleanly first.
  if is_xvfb_running; then
    do_stop >/dev/null 2>&1 || true
  fi
  ensure_dirs
  ensure_gate_secrets

  local lock_num="${DISPLAY_NUM#:}"
  rm -f "/tmp/.X${lock_num}-lock" "/tmp/.X11-unix/X${lock_num}" 2>/dev/null || true

  local geom="${RESOLUTION%x*}"
  local depth="${RESOLUTION##*x}"
  [[ "$geom" =~ ^[0-9]+x[0-9]+$ ]] || geom="1920x1080"
  [[ "$depth" =~ ^[0-9]+$ ]] || depth="24"

  # RFB exposure: a 0600 Unix socket when available (no TCP surface at all),
  # otherwise loopback-only TCP. The gateway is the only client either way.
  local listen_args=()
  rm -f "$VNC_SOCK_FILE" 2>/dev/null || true
  if vnc_unix_socket_supported; then
    # rfbunixmode is decimal: 384 == 0600.
    # -rfbport -1 disables the TCP RFB listener (otherwise Xtigervnc opens 5900+N).
    listen_args=(-rfbunixpath "$VNC_SOCK_FILE" -rfbunixmode 384 -rfbport -1 -nolisten tcp)
  else
    listen_args=(-rfbport "$VNC_PORT" -localhost yes)
  fi

  local desktop_name="${DISPLAY_DESKTOP_NAME:-$(hostname 2>/dev/null || echo virtual-desktop)}"
  ( exec setsid nohup Xtigervnc "$DISPLAY_NUM" \
      -desktop "$desktop_name" \
      -geometry "$geom" \
      -depth "$depth" \
      -dpi 96 \
      "${listen_args[@]}" \
      -SecurityTypes None \
      -AlwaysShared \
      -AcceptSetDesktopSize=1 \
      -AcceptCutText=1 \
      -SendCutText=1 \
      -FrameRate "$DISPLAY_FPS" \
      -CompareFB 2 \
      -pn \
      </dev/null >>"$LOG_FILE" 2>&1 ) &
  echo $! > "$SERVER_PID_FILE"
  echo "tigervnc" > "$BACKEND_STATE_FILE"

  local _i
  for _i in $(seq 1 20); do
    if command -v xdpyinfo >/dev/null 2>&1; then
      DISPLAY="$DISPLAY_NUM" xdpyinfo >/dev/null 2>&1 && break
    elif [ -S "/tmp/.X11-unix/X${lock_num}" ]; then
      break
    fi
    sleep 0.25
  done

  if ! is_tigervnc_running; then
    warn "Xtigervnc failed to start - see $LOG_FILE"
    return 1
  fi

  # vncconfig keeps Xtigervnc's ExtendedClipboard (UTF-8) synced with X11 CLIPBOARD.
  if command -v vncconfig >/dev/null 2>&1; then
    if ! pgrep -f "vncconfig.*$DISPLAY_NUM" >/dev/null 2>&1; then
      ( DISPLAY="$DISPLAY_NUM" exec setsid nohup vncconfig -display "$DISPLAY_NUM" -nowin </dev/null >>"$LOG_FILE" 2>&1 ) &
      echo $! > "$VNCCFG_PID_FILE"
    fi
  fi
  return 0
}

do_start_xvfb() {
  if ! command -v Xvfb >/dev/null 2>&1; then
    err "Xvfb not found - please install xvfb package"
    return 1
  fi
  if is_xvfb_running; then
    echo "xvfb" > "$BACKEND_STATE_FILE"
    return 0
  fi
  ensure_dirs
  local lock_num="${DISPLAY_NUM#:}"
  rm -f "/tmp/.X${lock_num}-lock" "/tmp/.X11-unix/X${lock_num}" 2>/dev/null || true

  ( exec setsid nohup Xvfb "$DISPLAY_NUM" -screen 0 "$RESOLUTION" -nolisten tcp -ac </dev/null >>"$LOG_FILE" 2>&1 ) &
  echo $! > "$XVFB_PID_FILE"
  echo "xvfb" > "$BACKEND_STATE_FILE"
  local _i
  for _i in $(seq 1 10); do
    if command -v xdpyinfo >/dev/null 2>&1; then
      DISPLAY="$DISPLAY_NUM" xdpyinfo >/dev/null 2>&1 && break
    elif [ -S "/tmp/.X11-unix/X${lock_num}" ]; then
      break
    fi
    sleep 0.5
  done
  if ! is_xvfb_running; then
    warn "Xvfb failed to start - see $LOG_FILE"
    return 1
  fi
}

do_start_x11vnc() {
  if ! command -v x11vnc >/dev/null 2>&1; then
    warn "x11vnc not found - VNC server skipped"
    return 0
  fi
  if is_x11vnc_running; then
    return 0
  fi
  ensure_dirs
  ensure_gate_secrets
  local listen_args=(-rfbport "$VNC_PORT" -listen 127.0.0.1)
  rm -f "$VNC_SOCK_FILE" 2>/dev/null || true
  local vnc_help
  vnc_help="$(x11vnc -help 2>&1 || true)"
  if [ "${vnc_help#*-unixsock}" != "$vnc_help" ]; then
    # x11vnc -unixsock still opens TCP 5900+ unless -rfbport 0 is passed.
    listen_args=(-unixsock "$VNC_SOCK_FILE" -rfbport 0)
  fi
  ( umask 0077
    exec setsid nohup x11vnc -display "$DISPLAY_NUM" -forever -shared -nopw -noxdamage \
      "${listen_args[@]}" </dev/null >>"$LOG_FILE" 2>&1 ) &
  echo $! > "$X11VNC_PID_FILE"
  sleep 1
}

# --- Wallpaper & dynamic RandR resize watcher --------------------------------

apply_root_background() {
  if command -v xsetroot >/dev/null 2>&1; then
    xsetroot -display "$DISPLAY_NUM" -solid "$BG_COLOR" -cursor_name left_ptr >/dev/null 2>&1 || true
  fi
  if [ -f "$WALLPAPER" ] && command -v feh >/dev/null 2>&1; then
    DISPLAY="$DISPLAY_NUM" feh --no-fehbg --bg-fill "$WALLPAPER" >/dev/null 2>&1 || true
  fi
}

is_randr_watcher_running() {
  if [ -f "$RANDR_PID_FILE" ] && kill -0 "$(cat "$RANDR_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  return 1
}

# Re-applies the wallpaper automatically whenever Xtigervnc dynamically resizes
# the screen via XRandR (driven by browser window resizing in noVNC).
do_start_resize_watcher() {
  [ -f "$WALLPAPER" ] && command -v feh >/dev/null 2>&1 || return 0
  is_randr_watcher_running && return 0
  ensure_dirs
  python3 - "$RANDR_PID_FILE" "$DISPLAY_NUM" "$WALLPAPER" <<'PY' >/dev/null 2>&1
import os, subprocess, sys, time

pid_file, disp, wp = sys.argv[1:]
pid1 = os.fork()
if pid1 > 0:
    os.waitpid(pid1, 0)
    sys.exit(0)
os.setsid()
pid2 = os.fork()
if pid2 > 0:
    os._exit(0)

devnull = os.open(os.devnull, os.O_RDWR)
for fd in (0, 1, 2):
    os.dup2(devnull, fd)
if devnull > 2:
    os.close(devnull)

with open(pid_file, "w", encoding="utf-8") as f:
    f.write(f"{os.getpid()}\n")

env = os.environ.copy()
env["DISPLAY"] = disp
last_dim = ""
while True:
    try:
        out = subprocess.check_output(["xdpyinfo"], env=env, text=True, stderr=subprocess.DEVNULL, timeout=3)
        dim = ""
        for line in out.splitlines():
            if "dimensions:" in line:
                dim = line.split()[1]
                break
        if dim and dim != last_dim:
            last_dim = dim
            subprocess.run(["feh", "--no-fehbg", "--bg-fill", wp], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
    except Exception:
        pass
    time.sleep(1.5)
PY
}

# --- Terminal & File Manager UX configs --------------------------------------

terminal_command() {
  if command -v xfce4-terminal >/dev/null 2>&1; then
    echo "xfce4-terminal --working-directory=$DESKTOP_FILES_ROOT"
  else
    echo 'xterm -fa "DejaVu Sans Mono" -fs 11 -bg "#141821" -fg "#e6edf3" -sb -rightbar -sl 5000'
  fi
}

ensure_terminal_config() {
  local tdir="$HOME/.config/xfce4/terminal"
  local tfile="$tdir/terminalrc"
  if command -v xfce4-terminal >/dev/null 2>&1; then
    mkdir -p "$tdir" 2>/dev/null || true
    if [ ! -f "$tfile" ] || grep -q 'devc-managed' "$tfile" 2>/dev/null; then
      cat > "$tfile" <<'EOF'
# devc-managed: dark theme & usability defaults for virtual desktop terminal
[Configuration]
ColorForeground=#e6edf3
ColorBackground=#141821
ColorCursor=#58a6ff
ColorSelection=#264f78
ColorSelectionUseDefault=FALSE
ColorBoldIsBright=TRUE
ColorPalette=#161b22;#f85149;#3fb950;#d29922;#58a6ff;#bc8cff;#39c5cf;#b1bac4;#6e7681;#ff7b72;#56d364;#e3b341;#79c0ff;#d2a8ff;#56d4dd;#f0f6fc
FontName=DejaVu Sans Mono 11
MiscMenubarDefault=FALSE
MiscBordersDefault=TRUE
MiscCursorBlinks=TRUE
MiscDefaultGeometry=110x32
MiscAlwaysShowTabs=FALSE
ScrollingLines=10000
ScrollingOnOutput=FALSE
EOF
    fi
  fi
}

ensure_xresources() {
  local xres="$HOME/.Xresources"
  if [ ! -f "$xres" ] || grep -q 'devc-managed' "$xres" 2>/dev/null; then
    cat > "$xres" <<'EOF'
! devc-managed: XTerm usability + clipboard sync for the virtual desktop
XTerm*selectToClipboard: true
XTerm*scrollBar: true
XTerm*rightScrollBar: true
XTerm*saveLines: 5000
XTerm*cursorBlink: true
XTerm*metaSendsEscape: true
XTerm*eightBitInput: false
XTerm*bellIsUrgent: false
XTerm*visualBell: false
XTerm*vt100.translations: #override \n\
  Ctrl Shift <Key>C: copy-selection(CLIPBOARD) \n\
  Ctrl Shift <Key>V: insert-selection(CLIPBOARD)
EOF
  fi
  if command -v xrdb >/dev/null 2>&1; then
    DISPLAY="$DISPLAY_NUM" xrdb -merge "$xres" >/dev/null 2>&1 || true
  fi
}

# --- Desktop integration, XDG handlers, dock launchers -----------------------

browser_launch_cmd() {
  if [ -n "$DESKTOP_BROWSER_BIN" ] && [ -x "$DESKTOP_BROWSER_BIN" ]; then
    echo "$DESKTOP_BROWSER_BIN"
    return 0
  fi
  local cand
  for cand in firefox firefox-esr chromium chromium-browser google-chrome; do
    if command -v "$cand" >/dev/null 2>&1; then
      command -v "$cand"
      return 0
    fi
  done
  return 1
}

ensure_desktop_integration() {
  local apps_dir="$HOME/.local/share/applications"
  local mime_file="$HOME/.config/mimeapps.list"
  mkdir -p "$apps_dir" "$HOME/.config" 2>/dev/null || return 0

  local browser_cmd=""
  browser_cmd="$(browser_launch_cmd 2>/dev/null || true)"

  if [ -n "$browser_cmd" ]; then
    cat > "$apps_dir/devc-browser.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Web Browser
Comment=Virtual Desktop Web Browser
Exec=$browser_cmd %u
Icon=web-browser
Terminal=false
Categories=Network;WebBrowser;
MimeType=x-scheme-handler/http;x-scheme-handler/https;text/html;application/xhtml+xml;
EOF
    if command -v xdg-mime >/dev/null 2>&1; then
      xdg-mime default devc-browser.desktop x-scheme-handler/http x-scheme-handler/https text/html 2>/dev/null || true
    fi
  fi

  # Dock launcher: Applications menu button (triggers Openbox root-menu via Alt+F1)
  local apps_icon_ref="view-app-grid-symbolic"
  [ -f "$APPS_ICON" ] && apps_icon_ref="$APPS_ICON"
  cat > "$apps_dir/devc-dock-apps.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Applications
Comment=Open Applications Menu
Exec=xdotool key --clearmodifiers alt+F1
Icon=$apps_icon_ref
Terminal=false
NoDisplay=true
EOF

  # Dock launcher: Terminal
  cat > "$apps_dir/devc-dock-terminal.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Terminal
Comment=Open Terminal
Exec=$(terminal_command)
Icon=utilities-terminal
Terminal=false
NoDisplay=true
EOF

  # Dock launcher: File Manager (pcmanfm)
  if command -v pcmanfm >/dev/null 2>&1; then
    cat > "$apps_dir/devc-dock-files.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Files
Comment=Open File Manager
Exec=pcmanfm $DESKTOP_FILES_ROOT
Icon=system-file-manager
Terminal=false
NoDisplay=true
EOF
  fi

  # Register custom URI protocols + dock icons for managed desktop apps
  if [ -n "$DESKTOP_APPS_DIR" ] && [ -d "$DESKTOP_APPS_DIR" ] && [ -n "$DESKTOP_CTL_BIN" ]; then
    local conf app name proto icon
    for conf in "$DESKTOP_APPS_DIR"/*.conf; do
      [ -f "$conf" ] || continue
      app="$(basename "$conf" .conf)"
      proto="$(bash -c 'source "$1" >/dev/null 2>&1; printf "%s" "${DESKTOP_URL_PROTOCOL:-}"' _ "$conf" 2>/dev/null || true)"
      name="$(bash -c 'source "$1" >/dev/null 2>&1; printf "%s" "${DESKTOP_DISPLAY_NAME:-$2}"' _ "$conf" "$app" 2>/dev/null || echo "$app")"
      icon="$(bash -c 'source "$1" >/dev/null 2>&1; printf "%s" "${DESKTOP_ICON:-}"' _ "$conf" 2>/dev/null || true)"
      [ -n "$icon" ] && [ -f "$icon" ] || icon="applications-development"

      cat > "$apps_dir/devc-dock-app-$app.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$name
Exec=$DESKTOP_CTL_BIN $app start
Icon=$icon
Terminal=false
NoDisplay=true
EOF

      if [ -n "$proto" ]; then
        cat > "$apps_dir/devc-app-$app.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$name
Exec=$DESKTOP_CTL_BIN $app open-url %u
Icon=$icon
Terminal=false
NoDisplay=true
MimeType=x-scheme-handler/$proto;
EOF
        if command -v xdg-mime >/dev/null 2>&1; then
          xdg-mime default "devc-app-$app.desktop" "x-scheme-handler/$proto" 2>/dev/null || true
        fi
      fi
    done
  fi

  if [ ! -f "$mime_file" ] && [ -n "$browser_cmd" ]; then
    cat > "$mime_file" <<'EOF'
[Default Applications]
x-scheme-handler/http=devc-browser.desktop
x-scheme-handler/https=devc-browser.desktop
text/html=devc-browser.desktop
EOF
  fi
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$apps_dir" >/dev/null 2>&1 || true
  fi
}

# --- noVNC web assets (auto-connect index, clipboard bridge, control pill) ---

ensure_novnc_web() {
  local vnc_html="$NOVNC_DIR/vnc.html"
  [ -f "$vnc_html" ] || return 0

  # Auto-connecting index.html (?autoconnect=true&resize=remote|scale)
  local index_src="$VD_WEB_DIR/index.html"
  local index_dst="$NOVNC_DIR/index.html"
  local resize_mode="remote"
  [ "$(resolve_backend)" = "xvfb" ] && resize_mode="scale"
  if [ -f "$index_src" ]; then
    local tmp
    tmp="$(mktemp)"
    sed "s/'remote'/'$resize_mode'/g; s/resize=remote/resize=$resize_mode/g" "$index_src" > "$tmp"
    sudo -n rm -f "$index_dst" 2>/dev/null || rm -f "$index_dst" 2>/dev/null || true
    sudo -n cp "$tmp" "$index_dst" 2>/dev/null || cp "$tmp" "$index_dst" 2>/dev/null || true
    sudo -n chmod 0644 "$index_dst" 2>/dev/null || chmod 0644 "$index_dst" 2>/dev/null || true
    rm -f "$tmp"
  elif [ ! -e "$index_dst" ]; then
    sudo -n ln -sfn "$vnc_html" "$index_dst" 2>/dev/null || ln -sfn "$vnc_html" "$index_dst" 2>/dev/null || true
  fi

  # Symlink clipboard bridge + control pill overlay into noVNC app/
  local clip_src="$VD_WEB_DIR/clipboard-bridge.js"
  local clip_dst="$NOVNC_DIR/app/devc-clipboard.js"
  if [ -f "$clip_src" ]; then
    sudo -n ln -sfn "$clip_src" "$clip_dst" 2>/dev/null || ln -sfn "$clip_src" "$clip_dst" 2>/dev/null || true
  fi

  local ovl_src="$VD_WEB_DIR/desktop-overlay.js"
  local ovl_dst="$NOVNC_DIR/app/devc-overlay.js"
  if [ -f "$ovl_src" ]; then
    sudo -n ln -sfn "$ovl_src" "$ovl_dst" 2>/dev/null || ln -sfn "$ovl_src" "$ovl_dst" 2>/dev/null || true
  fi

  # Inject both module scripts cleanly after the UI loader (idempotent).
  # novnc-inject.py knows both page generations (script-tag < 1.5, inline
  # import module >= 1.5) and exits non-zero when nothing is to be done.
  local tmp
  tmp="$(mktemp)"
  if python3 "$VD_BIN_DIR/novnc-inject.py" "$vnc_html" "$tmp" 2>/dev/null; then
    sudo -n cp "$tmp" "$vnc_html" 2>/dev/null || cp "$tmp" "$vnc_html" 2>/dev/null || true
    sudo -n chmod 0644 "$vnc_html" 2>/dev/null || chmod 0644 "$vnc_html" 2>/dev/null || true
  fi
  rm -f "$tmp"
}

# --- Openbox WM & tint2 dock -------------------------------------------------

ensure_openbox_config() {
  [ "$(basename "$WM_BIN")" = "openbox" ] || return 0
  local ob_dir="$HOME/.config/openbox"
  mkdir -p "$ob_dir" 2>/dev/null || return 0
  if [ ! -f "$ob_dir/rc.xml" ] && [ -f /etc/xdg/openbox/rc.xml ]; then
    grep -v '/var/lib/openbox/debian-menu.xml' /etc/xdg/openbox/rc.xml > "$ob_dir/rc.xml" 2>/dev/null || true
  fi
  # Ensure Alt+F1 & Super_L open root-menu so the dock's Apps button works.
  if [ -f "$ob_dir/rc.xml" ] && ! grep -q 'key="A-F1"' "$ob_dir/rc.xml" 2>/dev/null; then
    python3 - "$ob_dir/rc.xml" <<'PY' 2>/dev/null || true
import sys
p = sys.argv[1]
txt = open(p, "r", encoding="utf-8").read()
bind = '''  <keybind key="A-F1">
      <action name="ShowMenu"><menu>root-menu</menu></action>
    </keybind>
    <keybind key="Super_L">
      <action name="ShowMenu"><menu>root-menu</menu></action>
    </keybind>
'''
if "<keyboard>" in txt and 'key="A-F1"' not in txt:
    txt = txt.replace("<keyboard>", "<keyboard>\n" + bind, 1)
    open(p, "w", encoding="utf-8").write(txt)
PY
  fi

  # Refresh menu.xml if missing or managed by us (leaves hand-edited menus alone).
  if [ ! -f "$ob_dir/menu.xml" ] || grep -q 'devc-managed' "$ob_dir/menu.xml" 2>/dev/null || grep -q 'trae-ide-ctl.sh start' "$ob_dir/menu.xml" 2>/dev/null; then
    local app_items="" custom_items="" conf app name xmlf browser_cmd=""
    browser_cmd="$(browser_launch_cmd 2>/dev/null || true)"
    if [ -n "$DESKTOP_APPS_DIR" ] && [ -d "$DESKTOP_APPS_DIR" ] && [ -n "$DESKTOP_CTL_BIN" ]; then
      for conf in "$DESKTOP_APPS_DIR"/*.conf; do
        [ -f "$conf" ] || continue
        app="$(basename "$conf" .conf)"
        name="$(bash -c 'source "$1" >/dev/null 2>&1; printf "%s" "${DESKTOP_DISPLAY_NAME:-$2}"' _ "$conf" "$app" 2>/dev/null || echo "$app")"
        app_items+="    <item label=\"$name\">\n      <action name=\"Execute\"><execute>$DESKTOP_CTL_BIN $app start</execute></action>\n    </item>\n"
      done
      for xmlf in "$DESKTOP_APPS_DIR"/openbox-menu.d/*.xml; do
        [ -f "$xmlf" ] || continue
        custom_items+="$(cat "$xmlf" 2>/dev/null || true)"$'\n'
      done
    fi
    if [ -f "$ob_dir/menu-custom.xml" ]; then
      custom_items+="$(cat "$ob_dir/menu-custom.xml" 2>/dev/null || true)"$'\n'
    fi
    { printf '<?xml version="1.0" encoding="UTF-8"?>\n<!-- devc-managed -->\n<openbox_menu xmlns="http://openbox.org/">\n  <menu id="root-menu" label="Virtual Desktop">\n'
      if [ -n "$browser_cmd" ]; then
        printf '    <item label="Web Browser">\n      <action name="Execute"><execute>%s</execute></action>\n    </item>\n' "$browser_cmd"
      fi
      [ -n "$app_items" ] && printf '%b' "$app_items"
      if command -v pcmanfm >/dev/null 2>&1; then
        printf '    <item label="Files (%s)">\n      <action name="Execute"><execute>pcmanfm %s</execute></action>\n    </item>\n' "$DESKTOP_FILES_ROOT" "$DESKTOP_FILES_ROOT"
      fi
      printf '    <item label="Terminal">\n      <action name="Execute"><execute>%s</execute></action>\n    </item>\n' "$(terminal_command)"
      if [ -n "$custom_items" ]; then
        printf '    <separator />\n%s\n' "$custom_items"
      fi
      cat <<'EOF'
    <separator />
    <item label="Reconfigure Openbox">
      <action name="Reconfigure" />
    </item>
    <item label="Restart Openbox">
      <action name="Restart" />
    </item>
  </menu>
</openbox_menu>
EOF
    } > "$ob_dir/menu.xml"
    if is_wm_running; then
      DISPLAY="$DISPLAY_NUM" openbox --reconfigure >/dev/null 2>&1 || true
    fi
  fi
}

ensure_tint2_config() {
  local tdir="$HOME/.config/tint2"
  local tfile="$tdir/tint2rc"
  local apps_dir="$HOME/.local/share/applications"
  # Rewrite if missing, managed by us, or using our older minimal template
  if [ -f "$tfile" ] && ! grep -qE 'devc-managed|Minimal dark taskbar for the devcontainer' "$tfile" 2>/dev/null; then
    return 0
  fi
  mkdir -p "$tdir" 2>/dev/null || return 0

  local launcher_lines=""
  launcher_lines+="launcher_item_app = $apps_dir/devc-dock-apps.desktop"$'\n'
  [ -f "$apps_dir/devc-browser.desktop" ] && launcher_lines+="launcher_item_app = $apps_dir/devc-browser.desktop"$'\n'
  [ -f "$apps_dir/devc-dock-files.desktop" ] && launcher_lines+="launcher_item_app = $apps_dir/devc-dock-files.desktop"$'\n'
  launcher_lines+="launcher_item_app = $apps_dir/devc-dock-terminal.desktop"$'\n'
  local f
  for f in "$apps_dir"/devc-dock-app-*.desktop; do
    [ -f "$f" ] && launcher_lines+="launcher_item_app = $f"$'\n'
  done

  cat > "$tfile" <<EOF
# devc-managed: Modern dark dock & taskbar for the virtual desktop
# Background 1: Panel bar
rounded = 0
border_width = 1
border_sides = T
background_color = #0f131c 94
border_color = #253046 100

# Background 2: Inactive task pill
rounded = 6
border_width = 1
background_color = #1b2232 100
border_color = #2a354d 100

# Background 3: Active task pill
rounded = 6
border_width = 1
background_color = #24324d 100
border_color = #3b82f6 100

# Background 4: Launcher tooltip
rounded = 4
border_width = 1
background_color = #0f131c 96
border_color = #334155 100

panel_items = LTC
panel_size = 100% 38
panel_margin = 0 0
panel_padding = 8 4 8
panel_background_id = 1
panel_position = bottom center horizontal
panel_layer = top
panel_dock = 0
strut_policy = follow_size

# Dock launchers (left)
launcher_padding = 4 2 8
launcher_background_id = 0
launcher_icon_background_id = 0
launcher_icon_size = 24
launcher_icon_theme_override = 0
launcher_tooltip = 1
${launcher_lines}
# Open windows taskbar (center)
taskbar_mode = single_desktop
taskbar_padding = 8 2 6
taskbar_background_id = 0
task_text = 1
task_icon = 1
task_centered = 0
task_maximum_size = 240 28
task_padding = 8 2 6
task_font = DejaVu Sans 9
task_font_color = #cbd5e1 100
task_active_font_color = #ffffff 100
task_background_id = 2
task_active_background_id = 3
mouse_left = toggle_iconify
mouse_middle = close
mouse_right = none

# Clock (right)
time1_format = %a %b %d  %H:%M
time1_font = DejaVu Sans 9
clock_font_color = #cbd5e1 100
clock_padding = 10 0
clock_background_id = 0

tooltip_show_timeout = 0.3
tooltip_hide_timeout = 0.1
tooltip_padding = 6 4
tooltip_background_id = 4
tooltip_font_color = #f1f5f9 100
tooltip_font = DejaVu Sans 9
EOF
}

is_panel_running() {
  if [ -f "$PANEL_PID_FILE" ] && kill -0 "$(cat "$PANEL_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  pgrep -x "$(basename "$PANEL_BIN")" >/dev/null 2>&1
}

do_start_panel() {
  command -v "$PANEL_BIN" >/dev/null 2>&1 || return 0
  [ "$(basename "$PANEL_BIN")" = "tint2" ] && ensure_tint2_config
  if is_panel_running; then
    # Reload tint2 so updated dock icons/config appear live
    pkill -USR1 -x tint2 2>/dev/null || true
    return 0
  fi
  ensure_dirs
  ( DISPLAY="$DISPLAY_NUM" exec setsid nohup "$PANEL_BIN" </dev/null >>"$LOG_FILE" 2>&1 ) &
  echo $! > "$PANEL_PID_FILE"
}

is_clipboard_running() {
  if [ -f "$CLIP_PID_FILE" ] && kill -0 "$(cat "$CLIP_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  pgrep -x autocutsel >/dev/null 2>&1
}

do_start_clipboard() {
  command -v autocutsel >/dev/null 2>&1 || return 0
  is_clipboard_running && return 0
  ensure_dirs
  ( DISPLAY="$DISPLAY_NUM" exec setsid nohup autocutsel -selection CLIPBOARD </dev/null >>"$LOG_FILE" 2>&1 ) &
  echo $! > "$CLIP_PID_FILE"
}

is_dbus_running() {
  if [ -S "$DBUS_SOCK_FILE" ] && [ -f "$DBUS_PID_FILE" ] && kill -0 "$(cat "$DBUS_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  return 1
}

# Start a persistent user D-Bus session bus + unlocked gnome-keyring-daemon
# (`org.freedesktop.secrets`) so headless Electron apps get a real
# `gnome_libsecret` safeStorage backend instead of falling back to `basic_text`.
do_start_dbus_keyring() {
  command -v dbus-daemon >/dev/null 2>&1 || return 0
  ensure_dirs
  local xdg_rt
  xdg_rt="/tmp/xdg-runtime-$(id -un 2>/dev/null || echo vscode)"
  mkdir -p "$xdg_rt" "$HOME/.local/share/keyrings" 2>/dev/null || true
  chmod 700 "$xdg_rt" "$HOME/.local/share/keyrings" 2>/dev/null || true
  if ! is_dbus_running; then
    rm -f "$DBUS_SOCK_FILE" "$DBUS_PID_FILE" 2>/dev/null || true
    dbus-daemon --session --fork --address="unix:path=$DBUS_SOCK_FILE" --print-pid >"$DBUS_PID_FILE" 2>>"$LOG_FILE" || return 0
  fi
  export DBUS_SESSION_BUS_ADDRESS="unix:path=$DBUS_SOCK_FILE"
  export XDG_RUNTIME_DIR="$xdg_rt"
  export GTK_MODULES="${GTK_MODULES:-gail:atk-bridge}"
  export GTK_A11Y="${GTK_A11Y:-atk}"
  export QT_ACCESSIBILITY="${QT_ACCESSIBILITY:-1}"
  export ACCESSIBILITY_ENABLED="${ACCESSIBILITY_ENABLED:-1}"
  if [ -x /usr/libexec/at-spi-bus-launcher ] && ! pgrep -u "$(id -u)" -x at-spi-bus-launcher >/dev/null 2>&1; then
    DISPLAY="$DISPLAY_NUM" DBUS_SESSION_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS" XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" \
      /usr/libexec/at-spi-bus-launcher --launch-immediately >>"$LOG_FILE" 2>&1 &
  fi
  if command -v gnome-keyring-daemon >/dev/null 2>&1; then
    if ! pgrep -u "$(id -u)" -x gnome-keyring-d >/dev/null 2>&1 && ! pgrep -u "$(id -u)" -f "gnome-keyring-daemon" >/dev/null 2>&1; then
      printf '\n' | DISPLAY="$DISPLAY_NUM" DBUS_SESSION_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS" XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" \
        gnome-keyring-daemon --unlock --components=secrets >>"$LOG_FILE" 2>&1 || true
    fi
  fi
}

is_wm_running() {
  if [ -f "$WM_PID_FILE" ] && kill -0 "$(cat "$WM_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  pgrep -x "$(basename "$WM_BIN")" >/dev/null 2>&1
}

do_start_wm() {
  if ! command -v "$WM_BIN" >/dev/null 2>&1; then
    warn "$WM_BIN not found - windows will be unmanaged (install openbox)"
    return 0
  fi
  ensure_openbox_config
  if is_wm_running; then
    return 0
  fi
  ensure_dirs
  ( DISPLAY="$DISPLAY_NUM" exec setsid nohup "$WM_BIN" </dev/null >>"$LOG_FILE" 2>&1 ) &
  echo $! > "$WM_PID_FILE"
  sleep 1
  is_wm_running || warn "window manager did not start - see $LOG_FILE"
}

do_start_novnc() {
  if [ ! -d "$NOVNC_DIR" ] || [ ! -f "$GATE_BIN" ]; then
    warn "noVNC web files or novnc-gate.py not found - web desktop skipped"
    return 0
  fi
  if is_novnc_running; then
    return 0
  fi
  ensure_dirs
  ensure_gate_secrets
  # The gateway serves the noVNC assets itself (no-cache) and is the only
  # listener: the token -> HMAC session cookie, Host/Origin checks and the
  # single-resize-owner filter all live there.
  local upstream
  if [ -S "$VNC_SOCK_FILE" ]; then
    upstream="unix:$VNC_SOCK_FILE"
  else
    upstream="tcp:127.0.0.1:$VNC_PORT"
  fi
  ( exec setsid nohup env \
      VD_GATE_BIND="$NOVNC_BIND" \
      VD_GATE_PORT="$NOVNC_PORT" \
      VD_GATE_WEB_ROOT="$NOVNC_DIR" \
      VD_GATE_ASSET_DIRS="$VD_WEB_DIR:$VD_ASSETS_DIR" \
      VD_GATE_UPSTREAM="$upstream" \
      VD_GATE_TOKEN_FILE="$VNC_TOKEN_FILE" \
      VD_GATE_KEY_FILE="$GATE_KEY_FILE" \
      VD_GATE_RESIZE_INTERVAL="${DISPLAY_RESIZE_INTERVAL:-0.35}" \
      VD_DISPLAY_CTL="$VD_BIN_DIR/display-ctl.sh" \
      VD_DESKTOP_INPUT="$VD_BIN_DIR/desktop-input.sh" \
      VD_DESKTOP_CTL="$DESKTOP_CTL_BIN" \
      VD_DESKTOP_APPS_DIR="$DESKTOP_APPS_DIR" \
      VD_DESKTOP_BROWSER="$DESKTOP_BROWSER_BIN" \
      VD_DBUS_SOCK="$DBUS_SOCK_FILE" \
      VD_CAPTURES_DIR="$CAPTURES_DIR" \
      "$GATE_PYTHON" "$GATE_BIN" --bind "$NOVNC_BIND" --port "$NOVNC_PORT" </dev/null >>"$LOG_FILE" 2>&1 ) &
  echo $! > "$NOVNC_PID_FILE"
  sleep 1
  if ! is_novnc_running; then
    warn "noVNC gateway did not come up - retrying once"
    ( exec setsid nohup env \
        VD_GATE_BIND="$NOVNC_BIND" \
        VD_GATE_PORT="$NOVNC_PORT" \
        VD_GATE_WEB_ROOT="$NOVNC_DIR" \
        VD_GATE_ASSET_DIRS="$VD_WEB_DIR:$VD_ASSETS_DIR" \
        VD_GATE_UPSTREAM="$upstream" \
        VD_GATE_TOKEN_FILE="$VNC_TOKEN_FILE" \
        VD_GATE_KEY_FILE="$GATE_KEY_FILE" \
        VD_GATE_RESIZE_INTERVAL="${DISPLAY_RESIZE_INTERVAL:-0.35}" \
        VD_DISPLAY_CTL="$VD_BIN_DIR/display-ctl.sh" \
        VD_DESKTOP_INPUT="$VD_BIN_DIR/desktop-input.sh" \
        VD_DESKTOP_CTL="$DESKTOP_CTL_BIN" \
        VD_DESKTOP_APPS_DIR="$DESKTOP_APPS_DIR" \
        VD_DESKTOP_BROWSER="$DESKTOP_BROWSER_BIN" \
        VD_DBUS_SOCK="$DBUS_SOCK_FILE" \
        VD_CAPTURES_DIR="$CAPTURES_DIR" \
        "$GATE_PYTHON" "$GATE_BIN" --bind "$NOVNC_BIND" --port "$NOVNC_PORT" </dev/null >>"$LOG_FILE" 2>&1 ) &
    echo $! > "$NOVNC_PID_FILE"
    sleep 2
  fi
  is_novnc_running || warn "noVNC gateway still not running - see $LOG_FILE"
}

do_start() {
  ensure_terminal_config
  ensure_desktop_integration
  ensure_novnc_web
  do_start_dbus_keyring || true

  local backend
  backend="$(resolve_backend)"
  if [ "$backend" = "tigervnc" ]; then
    do_start_tigervnc || {
      warn "Xtigervnc failed - falling back to Xvfb + x11vnc"
      backend="xvfb"
      do_start_xvfb || return 1
    }
  else
    do_start_xvfb || return 1
  fi

  apply_root_background
  ensure_xresources
  # Start X11 with NumLock ON (matching standard desktop keyboards) so native
  # VNC clients do not suffer inverted numpad state.
  if command -v xset >/dev/null 2>&1 && command -v xdotool >/dev/null 2>&1; then
    if grep -q "Num Lock:[[:space:]]*off" < <(DISPLAY="$DISPLAY_NUM" xset q 2>/dev/null); then
      DISPLAY="$DISPLAY_NUM" xdotool key Num_Lock >/dev/null 2>&1 || true
    fi
  fi
  do_start_wm || true
  do_start_panel || true
  do_start_clipboard || true
  do_start_resize_watcher || true
  if [ "$backend" = "xvfb" ]; then
    do_start_x11vnc || true
  fi
  do_start_novnc || true
}

do_stop() {
  local p
  for p in "$NOVNC_PID_FILE" "$RANDR_PID_FILE" "$PANEL_PID_FILE" "$CLIP_PID_FILE" "$VNCCFG_PID_FILE" "$WM_PID_FILE" "$X11VNC_PID_FILE" "$SERVER_PID_FILE" "$XVFB_PID_FILE"; do
    if [ -f "$p" ]; then
      local pid
      pid="$(cat "$p" 2>/dev/null)"
      [ -n "$pid" ] && kill "$pid" 2>/dev/null || true
      rm -f "$p"
    fi
  done
  pkill -f "novnc-gate\.py.*--port $NOVNC_PORT" 2>/dev/null || true
  # Older stacks ran websockify on the same port; make sure nothing survives.
  pkill -f "websockify.*$NOVNC_PORT" 2>/dev/null || true
  rm -f "$VNC_SOCK_FILE" 2>/dev/null || true
  pkill -x "$(basename "$PANEL_BIN")" 2>/dev/null || true
  pkill -x autocutsel 2>/dev/null || true
  pkill -f "vncconfig.*$DISPLAY_NUM" 2>/dev/null || true
  pkill -x "$(basename "$WM_BIN")" 2>/dev/null || true
  pkill -f "x11vnc.*$DISPLAY_NUM" 2>/dev/null || true
  pkill -f "Xtigervnc $DISPLAY_NUM" 2>/dev/null || true
  pkill -f "Xvfb $DISPLAY_NUM" 2>/dev/null || true
  rm -f "$BACKEND_STATE_FILE" 2>/dev/null || true
  local lock_num="${DISPLAY_NUM#:}"
  rm -f "/tmp/.X${lock_num}-lock" "/tmp/.X11-unix/X${lock_num}" 2>/dev/null || true
}

cmd_start() {
  if is_running; then
    info "virtual display already running on $DISPLAY_NUM ($(active_backend)) - checking components..."
  else
    info "starting virtual display on $DISPLAY_NUM ($(resolve_backend), $RESOLUTION)..."
  fi
  do_start || return 1
  local vnc_where="127.0.0.1:$VNC_PORT"
  [ -S "$VNC_SOCK_FILE" ] && vnc_where="unix:$VNC_SOCK_FILE"
  info "display stack up ($(active_backend) $DISPLAY_NUM, VNC $vnc_where, noVNC :$NOVNC_PORT token-auth)"
  cmd_status
}

cmd_stop() {
  if is_running; then
    info "stopping virtual display and VNC..."
    do_stop
    info "stopped"
  else
    info "not running"
    do_stop
  fi
}

cmd_restart() {
  info "restarting virtual display..."
  do_stop
  sleep 1
  do_start || return 1
  cmd_status
}

cmd_status() {
  if is_running; then
    local backend
    backend="$(active_backend)"
    if [ "$backend" = "tigervnc" ]; then
      local spid
      spid="$(cat "$SERVER_PID_FILE" 2>/dev/null || pgrep -f "Xtigervnc $DISPLAY_NUM" | head -1 || echo '?')"
      info "running (Xtigervnc pid $spid) on DISPLAY=$DISPLAY_NUM [dynamic resize + UTF-8 clipboard]"
      if [ -S "$VNC_SOCK_FILE" ]; then
        info "VNC server   : unix:$VNC_SOCK_FILE (integrated, mode $(stat -c %a "$VNC_SOCK_FILE" 2>/dev/null || echo '?'), no TCP listener)"
      else
        info "VNC server   : 127.0.0.1:$VNC_PORT (integrated, loopback only)"
      fi
    else
      local xpid vpid
      xpid="$(cat "$XVFB_PID_FILE" 2>/dev/null || echo '?')"
      info "running (Xvfb pid $xpid) on DISPLAY=$DISPLAY_NUM"
      if is_x11vnc_running; then
        vpid="$(cat "$X11VNC_PID_FILE" 2>/dev/null || echo '?')"
        if [ -S "$VNC_SOCK_FILE" ]; then
          info "VNC server   : unix:$VNC_SOCK_FILE (x11vnc pid $vpid)"
        else
          info "VNC server   : 127.0.0.1:$VNC_PORT (x11vnc pid $vpid)"
        fi
      else
        info "VNC server   : stopped"
      fi
    fi
    if is_wm_running; then
      info "window mgr   : $(basename "$WM_BIN") (pid $(cat "$WM_PID_FILE" 2>/dev/null || echo '?'))"
    else
      info "window mgr   : stopped (windows unmanaged)"
    fi
    if is_panel_running; then
      info "dock/taskbar : $(basename "$PANEL_BIN") (pid $(cat "$PANEL_PID_FILE" 2>/dev/null || echo '?'))"
    elif command -v "$PANEL_BIN" >/dev/null 2>&1; then
      info "dock/taskbar : stopped"
    fi
    if is_clipboard_running; then
      info "clipboard    : autocutsel + noVNC Firefox/Chrome bridge (pid $(cat "$CLIP_PID_FILE" 2>/dev/null || echo '?'))"
    fi
    if is_dbus_running; then
      info "keyring/dbus : unix:path=$DBUS_SOCK_FILE (gnome-keyring)"
    fi
    if is_novnc_running; then
      local npid
      npid="$(cat "$NOVNC_PID_FILE" 2>/dev/null || echo '?')"
      info "noVNC Web UI : $VNC_URL_HOST (gateway pid $npid, token auth required)"
      info "desktop link : gcage display url    (token side channel)"
    else
      info "noVNC Web UI : stopped"
    fi
    info "resolution   : $(live_resolution) (configured: $RESOLUTION)"
    if is_recording; then
      info "recording    : active (pid $(cat "$RECORD_PID_FILE" 2>/dev/null || echo '?')) -> $(cat "$RECORD_META_FILE" 2>/dev/null || echo '?')"
    fi
  else
    info "stopped"
  fi
}

# Authenticated entry point: /open?token=... exchanges the token for a session
# cookie and redirects into vnc.html. Bare vnc.html links no longer work.
cmd_url() {
  local view_only=0 host="127.0.0.1"
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --view-only) view_only=1 ;;
      --auth) : ;;  # accepted for compatibility: auth is always on now
      --host) shift; host="${1:-127.0.0.1}" ;;
      *) err "unknown url option: $1 (use --view-only | --host <addr>)"; return 1 ;;
    esac
    shift
  done
  local token
  token="$(gate_token)"
  if [ -z "$token" ]; then
    err "no capability token available"; return 1
  fi
  local suffix=""
  [ "$view_only" -eq 1 ] && suffix="&role=view"
  echo "http://${host}:${NOVNC_PORT}/open?token=${token}${suffix}"
}

cmd_token() {
  local rotate=0 revoke=0
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --rotate)          rotate=1 ;;
      --revoke-sessions) revoke=1 ;;
      *) err "unknown token option: $1 (use --rotate [--revoke-sessions])"; return 1 ;;
    esac
    shift
  done
  [ "$rotate" -eq 1 ] && rotate_gate_token
  [ "$revoke" -eq 1 ] && revoke_gate_sessions
  gate_token
}

cmd_mcp() {
  local host="127.0.0.1" cdp_app="" as_json=0
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --host) shift; host="${1:-127.0.0.1}" ;;
      --cdp)  shift; cdp_app="${1:-}" ;;
      --json) as_json=1 ;;
      -h|--help)
        cat <<'EOF'
Usage: display-ctl.sh mcp [--host ADDR] [--cdp <app>] [--json]

Print a ready-to-paste `.mcp.json` snippet for the Streamable HTTP MCP server
on `/mcp` (same pattern as Glassgate's `ggate token mcp`), or with `--cdp <app>`
print the authenticated host CDP endpoint (`/cdp/<app>`).
EOF
        return 0
        ;;
      *) err "unknown mcp option: $1"; return 1 ;;
    esac
    shift
  done
  local token
  token="$(gate_token)"
  if [ -z "$token" ]; then
    err "no capability token available"; return 1
  fi
  python3 - "$host" "$NOVNC_PORT" "$token" "$cdp_app" "$as_json" <<'PY'
import json, sys

host, port, token, cdp_app, as_json = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4], int(sys.argv[5])
mcp_url = f"http://{host}:{port}/mcp"
cfg = {
    "mcpServers": {
        "glasscage-desktop": {
            "type": "http",
            "url": mcp_url,
            "headers": {"Authorization": f"Bearer {token}"},
        }
    }
}
if cdp_app:
    cdp_url = f"http://{host}:{port}/cdp/{cdp_app}"
    if as_json:
        print(json.dumps({
            "app": cdp_app,
            "cdp_url": cdp_url,
            "headers": {"Authorization": f"Bearer {token}"},
            "mcp_url": mcp_url,
            "mcp_config": cfg,
        }, indent=2))
    else:
        print(f"CDP URL : {cdp_url}")
        print(f"Header  : Authorization: Bearer {token}")
        print(f"Playwright example:")
        print(f"  browser = p.chromium.connect_over_cdp({cdp_url!r}, headers={{'Authorization': f'Bearer {token}'}})")
else:
    print(json.dumps(cfg, indent=2))
PY
}

cmd_logs() {
  [ -f "$LOG_FILE" ] || { info "no log file at $LOG_FILE yet"; return 0; }
  tail -f -n 50 "$LOG_FILE"
}

cmd_browser() {
  local cmd
  cmd="$(browser_launch_cmd)" || { err "no GUI browser found"; return 1; }
  exec "$cmd" "$@"
}

# --- Screenshot & MP4 recording (live RandR resolution aware) ----------------

cmd_screenshot() {
  local output=""
  local size=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --output|-o) shift; output="${1:?missing output path}" ;;
      --size|-s)   shift; size="${1:?missing screenshot size (WxH)}" ;;
      --help|-h)
        echo "Usage: display-ctl.sh screenshot [output.png] [--output PATH] [--size WxH]"
        return 0
        ;;
      --*) err "unknown screenshot option: $1"; return 1 ;;
      *)
        if [ -z "$output" ]; then output="$1"
        else err "unexpected argument: $1"; return 1
        fi
        ;;
    esac
    shift
  done

  if ! command -v ffmpeg >/dev/null 2>&1; then
    err "ffmpeg is required for display screenshots (install ffmpeg)"
    return 1
  fi
  is_running || do_start >/dev/null 2>&1 || true
  [ -n "$size" ] || size="$(live_resolution)"
  if [[ ! "$size" =~ ^[0-9]+x[0-9]+$ ]]; then
    err "screenshot size must use WxH format (e.g. 1920x1080)"
    return 1
  fi

  mkdir -p "$CAPTURES_DIR" 2>/dev/null || true
  [ -n "$output" ] || output="$CAPTURES_DIR/display-screenshot-$(date +%Y%m%d-%H%M%S).png"
  local stage_out
  stage_out="/tmp/display-screenshot-$$-$(basename "$output")"
  mkdir -p "$(dirname "$output")" 2>/dev/null || true
  if ! ffmpeg -y -f x11grab -video_size "$size" -i "$DISPLAY_NUM" -frames:v 1 "$stage_out" >"$LOG_DIR/display-screenshot.log" 2>&1; then
    rm -f "$stage_out" 2>/dev/null || true
    err "screenshot capture failed - see $LOG_DIR/display-screenshot.log"
    return 1
  fi
  if [ "$stage_out" != "$output" ]; then
    cp -f "$stage_out" "$output" && rm -f "$stage_out"
  fi
  info "screenshot saved: $output ($size)"
  echo "$output"
}

is_recording() {
  if [ -f "$RECORD_PID_FILE" ]; then
    local pid
    pid="$(cat "$RECORD_PID_FILE" 2>/dev/null)"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      return 0
    fi
  fi
  pgrep -f "ffmpeg.*x11grab.*$DISPLAY_NUM" >/dev/null 2>&1
}

cmd_record() {
  local sub="${1:-status}"
  case "$sub" in
    start|stop|status|--help|-h) shift 2>/dev/null || true ;;
    --*) sub="start" ;;
    *) err "unknown record subcommand: $sub (use start|stop|status)"; return 1 ;;
  esac

  case "$sub" in
    --help|-h)
      cat <<'EOF'
Usage: display-ctl.sh record <start|stop|status> [options]

  start [--output PATH] [--size WxH] [--fps N]
        Start recording DISPLAY (:99) to an MP4 file in the background.
        Stages to /tmp while recording and copies to PATH on stop.
  stop [wait_seconds]
        Send SIGINT to ffmpeg so the MP4 finalizes cleanly, then verify
        non-empty output and report duration with ffprobe.
  status
        Show active recording state or latest saved recording.
EOF
      return 0
      ;;
    status)
      if is_recording; then
        info "recording active (pid $(cat "$RECORD_PID_FILE" 2>/dev/null || pgrep -f "ffmpeg.*x11grab.*$DISPLAY_NUM" | head -1)) -> $(cat "$RECORD_META_FILE" 2>/dev/null || echo unknown)"
        info "log: $RECORD_LOG_FILE"
      else
        info "no active recording"
        local latest=""
        if [ -d "$CAPTURES_DIR" ]; then
          latest="$(ls -1t "$CAPTURES_DIR"/*.mp4 2>/dev/null | head -1 || true)"
        fi
        [ -n "$latest" ] && info "latest recording: $latest ($(du -h "$latest" 2>/dev/null | awk '{print $1}'))"
      fi
      return 0
      ;;
    start)
      if ! command -v ffmpeg >/dev/null 2>&1; then
        err "ffmpeg is required for display recording (install ffmpeg)"
        return 1
      fi
      if is_recording; then
        info "recording already active -> $(cat "$RECORD_META_FILE" 2>/dev/null || echo unknown)"
        return 0
      fi
      local output="" size="" fps="15"
      while [ "$#" -gt 0 ]; do
        case "$1" in
          --output|-o) shift; output="${1:?missing output path}" ;;
          --size|-s)   shift; size="${1:?missing recording size (WxH)}" ;;
          --fps|-r)    shift; fps="${1:?missing recording fps}" ;;
          *)
            if [ -z "$output" ] && [[ "$1" != --* ]]; then output="$1"
            else err "unknown record start option: $1"; return 1
            fi
            ;;
        esac
        shift
      done
      is_running || do_start >/dev/null 2>&1 || true
      [ -n "$size" ] || size="$(live_resolution)"
      if [[ ! "$size" =~ ^[0-9]+x[0-9]+$ ]]; then
        err "recording size must use WxH format (e.g. 1920x1080)"
        return 1
      fi
      if [[ ! "$fps" =~ ^[0-9]+$ ]] || [ "$fps" -le 0 ]; then
        err "recording fps must be a positive integer"
        return 1
      fi
      mkdir -p "$LOG_DIR" "$CAPTURES_DIR" 2>/dev/null || true
      [ -n "$output" ] || output="$CAPTURES_DIR/display-recording-$(date +%Y%m%d-%H%M%S).mp4"
      mkdir -p "$(dirname "$output")" 2>/dev/null || true
      local stage_out
      stage_out="/tmp/display-recording-$(basename "$output")"
      echo "$output" > "$RECORD_META_FILE"

      python3 - "$RECORD_PID_FILE" "$RECORD_LOG_FILE" "$DISPLAY_NUM" "$size" "$fps" "$stage_out" "$output" <<'PY'
import os, shutil, subprocess, sys

pid_file, log_file, disp, size, fps, stage_out, final_out = sys.argv[1:]
pid1 = os.fork()
if pid1 > 0:
    os.waitpid(pid1, 0)
    sys.exit(0)
os.setsid()
pid2 = os.fork()
if pid2 > 0:
    os._exit(0)

devnull = os.open(os.devnull, os.O_RDONLY)
logfd = os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
os.dup2(devnull, 0)
os.dup2(logfd, 1)
os.dup2(logfd, 2)
if devnull > 2:
    os.close(devnull)
if logfd > 2:
    os.close(logfd)

proc = subprocess.Popen([
    "ffmpeg", "-y",
    "-f", "x11grab",
    "-video_size", size,
    "-framerate", fps,
    "-i", disp,
    "-codec:v", "libx264",
    "-preset", "veryfast",
    "-pix_fmt", "yuv420p",
    stage_out,
])
with open(pid_file, "w", encoding="utf-8") as f:
    f.write(f"{proc.pid}\n")
proc.wait()
try:
    if os.path.isfile(stage_out) and os.path.abspath(stage_out) != os.path.abspath(final_out):
        os.makedirs(os.path.dirname(os.path.abspath(final_out)), exist_ok=True)
        shutil.copy2(stage_out, final_out)
        os.unlink(stage_out)
finally:
    try:
        os.unlink(pid_file)
    except OSError:
        pass
PY
      sleep 1
      if is_recording; then
        info "recording started (pid $(cat "$RECORD_PID_FILE" 2>/dev/null)) -> $output (${size}@${fps}fps)"
        info "stop cleanly with: devc display record stop"
      else
        err "recording failed to start - see $RECORD_LOG_FILE"
        return 1
      fi
      ;;
    stop)
      local wait_s="${1:-5}"
      local pids=()
      if [ -f "$RECORD_PID_FILE" ]; then
        local rpid
        rpid="$(cat "$RECORD_PID_FILE" 2>/dev/null || true)"
        [ -n "$rpid" ] && kill -0 "$rpid" 2>/dev/null && pids+=("$rpid")
      fi
      if [ "${#pids[@]}" -eq 0 ]; then
        mapfile -t pids < <(pgrep -f "ffmpeg.*x11grab.*$DISPLAY_NUM" 2>/dev/null || true)
      fi
      if [ "${#pids[@]}" -eq 0 ]; then
        info "no active recording found"
        return 0
      fi
      local pid
      for pid in "${pids[@]}"; do
        kill -INT "$pid" 2>/dev/null || true
      done
      info "sent SIGINT to ffmpeg (pids: ${pids[*]}), waiting up to ${wait_s}s for MP4 finalization..."
      local _i
      for _i in $(seq 1 "$((wait_s * 2))"); do
        local alive=0
        for pid in "${pids[@]}"; do
          kill -0 "$pid" 2>/dev/null && alive=1
        done
        [ "$alive" -eq 0 ] && break
        sleep 0.5
      done
      for pid in "${pids[@]}"; do
        if kill -0 "$pid" 2>/dev/null; then
          warn "ffmpeg pid $pid still running after ${wait_s}s; sending SIGTERM"
          kill "$pid" 2>/dev/null || true
        fi
      done
      sleep 0.5
      rm -f "$RECORD_PID_FILE" 2>/dev/null || true
      local out_file=""
      [ -f "$RECORD_META_FILE" ] && out_file="$(cat "$RECORD_META_FILE" 2>/dev/null || true)"
      if [ -n "$out_file" ] && [ -s "$out_file" ]; then
        info "recording finalized: $out_file ($(du -h "$out_file" 2>/dev/null | awk '{print $1}'))"
        if command -v ffprobe >/dev/null 2>&1; then
          local duration
          duration="$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "$out_file" 2>/dev/null || true)"
          [ -n "$duration" ] && info "duration: ${duration}s"
        fi
      elif [ -n "$out_file" ]; then
        err "recording output missing or empty: $out_file (see $RECORD_LOG_FILE)"
        return 1
      fi
      ;;
  esac
}

cmd_list() {
  # Read-only inventory of X11 displays (/tmp/.X11-unix/X* + running Xvfb/Xtigervnc).
  # Never modifies any display; highlights orphan non-:99 Xvfb servers (PPID 1, 0 clients).
  local managed=":${DISPLAY_NUM#:}"
  printf '%-8s %-8s %-8s %-8s %-10s %-10s %s\n' "DISPLAY" "PID" "PPID" "RSS_MB" "CLIENTS" "STATE" "SERVER"
  local seen=" "
  local pid ppid rss_kb rss_mb cmd disp clients state
  while read -r pid ppid rss_kb cmd; do
    [ -n "${pid:-}" ] || continue
    disp="$(printf '%s' "$cmd" | awk '{for(i=2;i<=NF;i++) if($i ~ /^:[0-9]+$/){print $i; exit}}')"
    [ -n "${disp:-}" ] || continue
    seen="${seen}${disp} "
    rss_mb="$(( (rss_kb + 512) / 1024 ))"
    clients="n/a"
    if command -v xlsclients >/dev/null 2>&1; then
      clients="$(DISPLAY="$disp" timeout 2 xlsclients 2>/dev/null | grep -c . || true)"
    fi
    if [ "$disp" = "$managed" ]; then
      state="managed"
    elif [ "$ppid" = "1" ] && [ "$clients" = "0" ]; then
      state="orphan"
    else
      state="active"
    fi
    printf '%-8s %-8s %-8s %-8s %-10s %-10s %s\n' "$disp" "$pid" "$ppid" "${rss_mb}" "$clients" "$state" "$(printf '%s' "$cmd" | cut -c1-60)"
  done < <(ps -eo pid=,ppid=,rss=,args= | awk '$4 ~ /(^|\/)(Xvfb|Xtigervnc)$/ {print}')

  local sock num
  for sock in /tmp/.X11-unix/X*; do
    [ -e "$sock" ] || continue
    num="${sock##*/X}"
    disp=":${num}"
    case "$seen" in
      *" ${disp} "*) continue ;;
    esac
    printf '%-8s %-8s %-8s %-8s %-10s %-10s %s\n' "$disp" "-" "-" "-" "-" "stale-sock" "$sock"
  done
}

cmd_clean_orphans() {
  # Safely reap only orphaned non-:99 Xvfb servers (PPID 1 + 0 active X clients)
  # plus stale non-:99 sockets with no live server. Never touches the managed display (:99).
  local dry_run=0 min_age="${DISPLAY_ORPHAN_MIN_AGE_S:-60}"
  if [ "${1:-}" = "--dry-run" ]; then
    dry_run=1
  fi
  local managed=":${DISPLAY_NUM#:}"
  local reaped=0 skipped=0 stale_socks=0
  local live_disps=" "
  local pid ppid etimes cmd disp clients
  while read -r pid ppid etimes cmd; do
    [ -n "${pid:-}" ] || continue
    disp="$(printf '%s' "$cmd" | awk '{for(i=2;i<=NF;i++) if($i ~ /^:[0-9]+$/){print $i; exit}}')"
    [ -n "${disp:-}" ] || continue
    live_disps="${live_disps}${disp} "
    [ "$disp" = "$managed" ] && continue
    case "$cmd" in
      Xvfb\ *|*/Xvfb\ *) ;;
      *) continue ;;
    esac
    [ "$ppid" = "1" ] || { skipped=$((skipped + 1)); continue; }
    [ "${etimes:-0}" -ge "$min_age" ] || { skipped=$((skipped + 1)); continue; }
    if command -v xlsclients >/dev/null 2>&1; then
      clients="$(DISPLAY="$disp" timeout 2 xlsclients 2>/dev/null | grep -c . || true)"
      if [ "${clients:-1}" != "0" ]; then
        skipped=$((skipped + 1))
        continue
      fi
    else
      warn "xlsclients not installed; refusing to reap live Xvfb $disp (pid=$pid)"
      skipped=$((skipped + 1))
      continue
    fi
    if [ "$dry_run" -eq 1 ]; then
      info "[dry-run] would reap orphan Xvfb $disp (pid=$pid, age=${etimes}s, clients=0)"
    else
      kill "$pid" 2>/dev/null || true
      rm -f "/tmp/.X${disp#:}-lock" "/tmp/.X11-unix/X${disp#:}" 2>/dev/null || true
      info "reaped orphan Xvfb $disp (pid=$pid, age=${etimes}s, clients=0)"
    fi
    reaped=$((reaped + 1))
  done < <(ps -eo pid=,ppid=,etimes=,args= | awk '$4 ~ /(^|\/)(Xvfb|Xtigervnc)$/ {print}')

  local sock num
  for sock in /tmp/.X11-unix/X*; do
    [ -e "$sock" ] || continue
    num="${sock##*/X}"
    disp=":${num}"
    [ "$disp" = "$managed" ] && continue
    case "$live_disps" in
      *" ${disp} "*) continue ;;
    esac
    if [ "$dry_run" -eq 1 ]; then
      info "[dry-run] would remove stale socket $sock"
    else
      rm -f "$sock" "/tmp/.X${num}-lock" 2>/dev/null || true
      info "removed stale socket $sock"
    fi
    stale_socks=$((stale_socks + 1))
  done

  info "clean-orphans done: reaped=$reaped stale_socks=$stale_socks skipped=$skipped (managed $managed untouched)"
}

case "${1:-}" in
  start)      cmd_start ;;
  stop)       cmd_stop ;;
  restart)    cmd_restart ;;
  status)     cmd_status ;;
  list)       cmd_list ;;
  clean-orphans) shift; cmd_clean_orphans "$@" ;;
  url)        shift; cmd_url "$@" ;;
  token)      shift; cmd_token "$@" ;;
  mcp)        shift; cmd_mcp "$@" ;;
  logs)       cmd_logs ;;
  browser)    shift; cmd_browser "$@" ;;
  screenshot) shift; cmd_screenshot "$@" ;;
  record)     shift; cmd_record "$@" ;;
  geometry|mouse-pos|move|click|double-click|right-click|drag|scroll|type|key|windows|focus|resize|clipboard|open)
    DISPLAY_NUM="$DISPLAY_NUM" DISPLAY_WALLPAPER="$WALLPAPER" exec "$VD_BIN_DIR/desktop-input.sh" "$@"
    ;;
  "")         cmd_start ;;
  -h|--help|help)
    cat <<'EOF'
Usage: display-ctl.sh <command> [args...]

Lifecycle & streaming:
  start | stop | restart | status
  list                              List X11 displays, RSS, clients, orphan state
  clean-orphans [--dry-run]         Reap idle orphan non-:99 Xvfb servers (PPID 1, 0 clients)
  url [--view-only] [--host ADDR]   Print tokenized desktop link (/open?token=...)
  token [--rotate] [--revoke-sessions]
                                    Print (or rotate/revoke) the capability token
  mcp [--cdp <app>] [--json]        Print ready-to-paste .mcp.json (or CDP URL)
  logs                              Follow display stack log
  browser [url]                     Launch default desktop browser on :99

Capture & QA checkpoints:
  screenshot [output.png] [--size WxH]
  record <start|stop|status> [--output PATH] [--fps N] [--size WxH]

Computer-use primitives (xdotool + wmctrl + xrandr + xclip):
  geometry | mouse-pos | resize <WxH>
  move <x> <y> | click [x y] [--button left|middle|right] [--repeat N]
  double-click [x y] | right-click [x y]
  drag <x1> <y1> <x2> <y2> | scroll <amount> [--x X --y Y] [--horizontal]
  type [--delay ms] <text> | key <combo...>
  windows [--json] | focus <window_id|title>
  clipboard [get|set <text>] | open <path_or_url>
EOF
    ;;
  *)
    err "unknown command: $1"
    exit 1
    ;;
esac
