#!/usr/bin/env bash
# Computer-Use X11 input, window, clipboard, and resize primitives for the
# virtual desktop (E2B Desktop SDK parity via xdotool + wmctrl + xrandr + xclip).
#
# Runs inside the container on DISPLAY (default :99). All numeric arguments are
# validated strictly before invoking xdotool/xrandr.
set -uo pipefail

DISPLAY_NUM="${DISPLAY_NUM:-${DISPLAY:-:99}}"
export DISPLAY="$DISPLAY_NUM"

err() { echo "[desktop-input] ERROR: $*" >&2; }

require_bin() {
  command -v "$1" >/dev/null 2>&1 || { err "$1 not found (install $1)"; return 1; }
}

is_uint() {
  [[ "${1:-}" =~ ^[0-9]+$ ]]
}

is_int() {
  [[ "${1:-}" =~ ^-?[0-9]+$ ]]
}

button_to_num() {
  case "${1,,}" in
    1|left)   echo 1 ;;
    2|middle) echo 2 ;;
    3|right)  echo 3 ;;
    *) err "invalid button '$1' (use left|middle|right|1|2|3)"; return 1 ;;
  esac
}

normalize_key_token() {
  local raw="$1" out="" part mapped
  IFS='+' read -ra parts <<< "$raw"
  for part in "${parts[@]}"; do
    case "${part,,}" in
      enter|return)       mapped="Return" ;;
      esc|escape)         mapped="Escape" ;;
      tab)                mapped="Tab" ;;
      space)              mapped="space" ;;
      backspace|bs)       mapped="BackSpace" ;;
      del|delete)         mapped="Delete" ;;
      ins|insert)         mapped="Insert" ;;
      home)               mapped="Home" ;;
      end)                mapped="End" ;;
      pageup|pgup)        mapped="Prior" ;;
      pagedown|pgdn)      mapped="Next" ;;
      up)                 mapped="Up" ;;
      down)               mapped="Down" ;;
      left)               mapped="Left" ;;
      right)              mapped="Right" ;;
      ctrl|control)       mapped="ctrl" ;;
      alt)                mapped="alt" ;;
      shift)              mapped="shift" ;;
      super|meta|cmd|win) mapped="Super_L" ;;
      *)                  mapped="$part" ;;
    esac
    out="${out:+${out}+}${mapped}"
  done
  echo "$out"
}

cmd_geometry() {
  if command -v xdpyinfo >/dev/null 2>&1; then
    local dim
    dim="$(DISPLAY="$DISPLAY_NUM" xdpyinfo 2>/dev/null | awk '/dimensions:/{print $2; exit}')"
    if [ -n "$dim" ]; then
      echo "$dim"
      return 0
    fi
  fi
  echo "${DISPLAY_RESOLUTION%x*}"
}

cmd_mouse_pos() {
  require_bin xdotool || return 1
  local out x y
  out="$(xdotool getmouselocation --shell 2>/dev/null)" || { err "cannot read mouse location"; return 1; }
  x="$(printf '%s\n' "$out" | awk -F= '$1=="X"{print $2}')"
  y="$(printf '%s\n' "$out" | awk -F= '$1=="Y"{print $2}')"
  echo "${x:-0} ${y:-0}"
}

cmd_move() {
  require_bin xdotool || return 1
  local x="${1:-}" y="${2:-}"
  is_uint "$x" && is_uint "$y" || { err "Usage: move <x> <y>"; return 1; }
  xdotool mousemove --sync "$x" "$y"
}

cmd_click() {
  require_bin xdotool || return 1
  local x="" y="" button="1" repeat="1"
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --button|-b) shift; button="$(button_to_num "${1:-}")" || return 1 ;;
      --repeat|-n) shift; repeat="${1:-1}"; is_uint "$repeat" || { err "repeat must be an integer"; return 1; } ;;
      *)
        if [ -z "$x" ]; then x="$1"
        elif [ -z "$y" ]; then y="$1"
        else err "unexpected argument: $1"; return 1
        fi
        ;;
    esac
    shift
  done
  if [ -n "$x" ] || [ -n "$y" ]; then
    is_uint "$x" && is_uint "$y" || { err "Usage: click [x y] [--button left|middle|right] [--repeat N]"; return 1; }
    xdotool mousemove --sync "$x" "$y" click --repeat "$repeat" "$button"
  else
    xdotool click --repeat "$repeat" "$button"
  fi
}

cmd_double_click() {
  cmd_click "$@" --button left --repeat 2
}

cmd_right_click() {
  cmd_click "$@" --button right --repeat 1
}

cmd_drag() {
  require_bin xdotool || return 1
  local x1="${1:-}" y1="${2:-}" x2="${3:-}" y2="${4:-}" button="1"
  shift 4 2>/dev/null || { err "Usage: drag <x1> <y1> <x2> <y2> [--button left|middle|right]"; return 1; }
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --button|-b) shift; button="$(button_to_num "${1:-}")" || return 1 ;;
      *) err "unknown drag option: $1"; return 1 ;;
    esac
    shift
  done
  is_uint "$x1" && is_uint "$y1" && is_uint "$x2" && is_uint "$y2" || { err "drag coordinates must be non-negative integers"; return 1; }
  xdotool mousemove --sync "$x1" "$y1" mousedown "$button" sleep 0.08 mousemove --sync "$x2" "$y2" sleep 0.05 mouseup "$button"
}

cmd_scroll() {
  require_bin xdotool || return 1
  local amount="" x="" y="" horiz=0
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --x) shift; x="${1:-}" ;;
      --y) shift; y="${1:-}" ;;
      --horizontal|-H) horiz=1 ;;
      *)
        if [ -z "$amount" ]; then amount="$1"
        else err "unexpected argument: $1"; return 1
        fi
        ;;
    esac
    shift
  done
  is_int "$amount" || { err "Usage: scroll <amount> [--x X --y Y] [--horizontal] (positive=up/right, negative=down/left)"; return 1; }
  if [ -n "$x" ] || [ -n "$y" ]; then
    is_uint "$x" && is_uint "$y" || { err "scroll --x and --y must be non-negative integers"; return 1; }
    xdotool mousemove --sync "$x" "$y"
  fi
  [ "$amount" -eq 0 ] && return 0
  local btn count
  if [ "$horiz" -eq 1 ]; then
    if [ "$amount" -gt 0 ]; then btn=7; count="$amount"; else btn=6; count="$((-amount))"; fi
  else
    if [ "$amount" -gt 0 ]; then btn=4; count="$amount"; else btn=5; count="$((-amount))"; fi
  fi
  xdotool click --repeat "$count" "$btn"
}

cmd_type() {
  require_bin xdotool || return 1
  local delay="12"
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --delay|-d) shift; delay="${1:-12}"; is_uint "$delay" || { err "delay must be an integer ms"; return 1; }; shift ;;
      --) shift; break ;;
      *) break ;;
    esac
  done
  [ "$#" -gt 0 ] || { err "Usage: type [--delay ms] <text>"; return 1; }
  xdotool type --clearmodifiers --delay "$delay" -- "$*"
}

cmd_key() {
  require_bin xdotool || return 1
  [ "$#" -gt 0 ] || { err "Usage: key <combo...> (e.g. ctrl+c, Return, alt+F4)"; return 1; }
  local normalized=() tok
  for tok in "$@"; do
    normalized+=("$(normalize_key_token "$tok")")
  done
  xdotool key --clearmodifiers -- "${normalized[@]}"
}

cmd_windows() {
  local as_json=0
  [ "${1:-}" = "--json" ] && as_json=1
  python3 - "$as_json" <<'PY'
import json, re, shutil, subprocess, sys

as_json = sys.argv[1] == "1"

def _run(cmd):
    try:
        res = subprocess.run(cmd, text=True, capture_output=True, timeout=3, check=False)
        return res.returncode, res.stdout
    except Exception:
        return 1, ""

def _parse_wmctrl(out):
    wins = []
    for line in out.splitlines():
        parts = line.split(None, 9)
        if len(parts) < 9:
            continue
        try:
            wins.append({
                "id": parts[0],
                "desktop": int(parts[1]),
                "pid": int(parts[2]),
                "x": int(parts[3]),
                "y": int(parts[4]),
                "width": int(parts[5]),
                "height": int(parts[6]),
                "wm_class": parts[7],
                "host": parts[8],
                "title": parts[9] if len(parts) > 9 else "",
            })
        except ValueError:
            continue
    return wins

def _fallback_windows():
    wids = []
    if shutil.which("xprop"):
        rc, out = _run(["xprop", "-root", "_NET_CLIENT_LIST"])
        if rc == 0:
            wids = re.findall(r"0x[0-9a-fA-F]+", out)
    if not wids and shutil.which("xdotool"):
        rc, out = _run(["xdotool", "search", "--onlyvisible", "--name", ""])
        if rc == 0:
            for ln in out.splitlines():
                ln = ln.strip()
                if ln.isdigit():
                    wids.append(f"0x{int(ln):08x}")
    wins = []
    for raw_wid in wids:
        wid_int = int(raw_wid, 16) if raw_wid.startswith("0x") else int(raw_wid)
        wid_hex = f"0x{wid_int:08x}"
        desktop = 0
        pid = 0
        x = y = width = height = 0
        wm_class = "N/A"
        host = "N/A"
        title = ""
        if shutil.which("xdotool"):
            rc, gout = _run(["xdotool", "getwindowgeometry", "--shell", str(wid_int)])
            if rc == 0:
                kv = dict(re.findall(r"^([A-Z]+)=(-?\d+)$", gout, re.M))
                x = int(kv.get("X", 0))
                y = int(kv.get("Y", 0))
                width = int(kv.get("WIDTH", 0))
                height = int(kv.get("HEIGHT", 0))
        if shutil.which("xprop"):
            rc, pout = _run([
                "xprop", "-id", wid_hex,
                "_NET_WM_DESKTOP", "_NET_WM_PID", "WM_CLASS",
                "WM_CLIENT_MACHINE", "_NET_WM_NAME", "WM_NAME",
            ])
            if rc == 0:
                m = re.search(r"_NET_WM_DESKTOP\([^)]+\)\s*=\s*(-?\d+)", pout)
                if m:
                    desktop = int(m.group(1))
                m = re.search(r"_NET_WM_PID\([^)]+\)\s*=\s*(\d+)", pout)
                if m:
                    pid = int(m.group(1))
                m = re.search(r'WM_CLASS\([^)]+\)\s*=\s*"([^"]*)"(?:\s*,\s*"([^"]*)")?', pout)
                if m:
                    wm_class = f"{m.group(1)}.{m.group(2)}" if m.group(2) else m.group(1)
                m = re.search(r'WM_CLIENT_MACHINE\([^)]+\)\s*=\s*"([^"]*)"', pout)
                if m:
                    host = m.group(1)
                m = re.search(r'_NET_WM_NAME\([^)]+\)\s*=\s*"(.*)"', pout)
                if not m:
                    m = re.search(r'WM_NAME\([^)]+\)\s*=\s*"(.*)"', pout)
                if m:
                    title = m.group(1)
        wins.append({
            "id": wid_hex,
            "desktop": desktop,
            "pid": pid,
            "x": x,
            "y": y,
            "width": width,
            "height": height,
            "wm_class": wm_class,
            "host": host,
            "title": title,
        })
    return wins

wins = None
raw_wmctrl = ""
if shutil.which("wmctrl"):
    rc, out = _run(["wmctrl", "-lpGx"])
    if rc == 0:
        raw_wmctrl = out
        wins = _parse_wmctrl(out)

if wins is None:
    wins = _fallback_windows()

if as_json:
    print(json.dumps(wins, indent=2))
elif raw_wmctrl:
    sys.stdout.write(raw_wmctrl)
else:
    for w in wins:
        print(
            f"{w['id']}  {w['desktop']:>2} {w['pid']:<6} {w['x']:<4} {w['y']:<4} "
            f"{w['width']:<4} {w['height']:<4} {w['wm_class']:<24} {w['host']} {w['title']}"
        )
PY
}

cmd_focus() {
  local target="${1:-}"
  [ -n "$target" ] || { err "Usage: focus <window_id|title_substring>"; return 1; }
  if command -v wmctrl >/dev/null 2>&1; then
    if [[ "$target" =~ ^0x[0-9a-fA-F]+$ ]]; then
      ( wmctrl -i -a "$target" ) 2>/dev/null && return 0
    else
      ( wmctrl -a "$target" ) 2>/dev/null && return 0
    fi
  fi
  require_bin xdotool || return 1
  if [[ "$target" =~ ^0x[0-9a-fA-F]+$ ]]; then
    xdotool windowactivate --sync "$((target))"
  else
    local wid
    wid="$(xdotool search --onlyvisible --name "$target" 2>/dev/null | head -1)"
    [ -n "$wid" ] || wid="$(xdotool search --name "$target" 2>/dev/null | head -1)"
    [ -n "$wid" ] || { err "no window matched '$target'"; return 1; }
    xdotool windowactivate --sync "$wid"
  fi
}

cmd_resize() {
  require_bin xrandr || return 1
  local target="${1:-}"
  [[ "$target" =~ ^([0-9]+)x([0-9]+)$ ]] || { err "Usage: resize <WxH> (e.g. 1600x900)"; return 1; }
  local w="${BASH_REMATCH[1]}" h="${BASH_REMATCH[2]}"
  if [ "$w" -lt 640 ] || [ "$h" -lt 480 ] || [ "$w" -gt 7680 ] || [ "$h" -gt 4320 ]; then
    err "resolution out of safe bounds (640x480 .. 7680x4320)"
    return 1
  fi
  local output
  output="$(xrandr --query 2>/dev/null | awk '/ connected/{print $1; exit}')"
  [ -n "$output" ] || { err "no connected RandR output found"; return 1; }
  if ! xrandr --output "$output" --mode "${w}x${h}" 2>/dev/null; then
    local mode_name="${w}x${h}_60"
    local modeline
    if command -v cvt >/dev/null 2>&1; then
      modeline="$(cvt "$w" "$h" 60 | awk '/Modeline/{$1=$2=""; sub(/^ +/, ""); print}')"
    else
      modeline="173.00 $w $((w+128)) $((w+328)) $((w+656)) $h $((h+3)) $((h+8)) $((h+40)) -hsync +vsync"
    fi
    # shellcheck disable=SC2086
    xrandr --newmode "$mode_name" $modeline 2>/dev/null || true
    xrandr --addmode "$output" "$mode_name" 2>/dev/null || true
    xrandr --output "$output" --mode "$mode_name" || { err "xrandr could not switch to ${w}x${h}"; return 1; }
  fi
  # Re-apply wallpaper so it fills the new resolution cleanly.
  if command -v feh >/dev/null 2>&1 && [ -f "${DISPLAY_WALLPAPER:-/workspace/virtual-desktop/assets/wallpaper.png}" ]; then
    feh --no-fehbg --bg-fill "${DISPLAY_WALLPAPER:-/workspace/virtual-desktop/assets/wallpaper.png}" >/dev/null 2>&1 || true
  fi
  echo "$(cmd_geometry)"
}

cmd_clipboard() {
  require_bin xclip || return 1
  local sub="${1:-get}"
  shift 2>/dev/null || true
  case "$sub" in
    get|"")
      xclip -o -selection clipboard 2>/dev/null || xclip -o -selection primary 2>/dev/null || true
      ;;
    set)
      local text="$*"
      printf '%s' "$text" | xclip -i -selection clipboard
      printf '%s' "$text" | xclip -i -selection primary
      ;;
    *)
      err "Usage: clipboard [get | set <text>]"
      return 1
      ;;
  esac
}

cmd_open() {
  require_bin xdg-open || return 1
  local target="${1:-}"
  [ -n "$target" ] || { err "Usage: open <path_or_url>"; return 1; }
  nohup xdg-open "$target" </dev/null >/dev/null 2>&1 &
}

case "${1:-}" in
  geometry)     shift; cmd_geometry "$@" ;;
  mouse-pos)    shift; cmd_mouse_pos "$@" ;;
  move)         shift; cmd_move "$@" ;;
  click)        shift; cmd_click "$@" ;;
  double-click) shift; cmd_double_click "$@" ;;
  right-click)  shift; cmd_right_click "$@" ;;
  drag)         shift; cmd_drag "$@" ;;
  scroll)       shift; cmd_scroll "$@" ;;
  type)         shift; cmd_type "$@" ;;
  key)          shift; cmd_key "$@" ;;
  windows)      shift; cmd_windows "$@" ;;
  focus)        shift; cmd_focus "$@" ;;
  resize)       shift; cmd_resize "$@" ;;
  clipboard)    shift; cmd_clipboard "$@" ;;
  open)         shift; cmd_open "$@" ;;
  -h|--help|help|"")
    cat <<'EOF'
Usage: desktop-input.sh <command> [args...]

  geometry                          Print live X11 display dimensions (WxH)
  mouse-pos                         Print current pointer position (X Y)
  move <x> <y>                      Move pointer to (x, y)
  click [x y] [--button B] [--repeat N]
  double-click [x y]
  right-click [x y]
  drag <x1> <y1> <x2> <y2> [--button B]
  scroll <amount> [--x X --y Y] [--horizontal]
  type [--delay ms] <text>          Type UTF-8 text into focused window
  key <combo...>                    Press key combos (e.g. ctrl+c Return alt+F4)
  windows [--json]                  List open X11 windows
  focus <window_id|title>           Focus/raise a window
  resize <WxH>                      Resize the virtual desktop via XRandR
  clipboard [get|set <text>]        Read or write X11 CLIPBOARD
  open <path_or_url>                Open a file or URL with xdg-open on :99
EOF
    ;;
  *)
    err "unknown command: $1"
    exit 1
    ;;
esac
