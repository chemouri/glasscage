#!/bin/bash
# Forward ONE container port out to this host, and nothing else. Run on the HOST.
#
# The exact mirror image of host-port.sh:
#
#   host-port.sh  host app      -> reachable from the container  (bridge + ufw)
#   forward-port.sh  container app -> reachable from this host    (loopback relay)
#
# devcontainer.json's "appPort" already does this for the ports the sandbox
# owns (8317+, 20128, 58628), but Docker fixes port maps at CREATE time, so
# publishing anything new costs a rebuild. This does it on a running container,
# now, with no rebuild - and `persist` writes the same port into appPort so the
# next rebuild publishes it properly.
#
# How it works: the host can already reach the container directly on the docker
# bridge (the ufw rule that blocks the bridge is for the container -> host
# direction, not this one), so all that's needed is a local relay:
#
#   socat TCP-LISTEN:<host-port>,bind=127.0.0.1 -> <container-ip>:<port>
#
# Why bind 127.0.0.1 and not 0.0.0.0: same reason appPort publishes
# host-loopback-only. A container port is often something with no auth in front
# of it (a noVNC screen, a dev server, a debugger); 0.0.0.0 would hand it to the
# whole LAN. Reaching the container's bridge IP directly works too, but that IP
# changes every time the container is recreated - which is the other half of
# what this script exists to paper over.
#
# Nothing here persists across a host reboot, by design - except `persist`,
# which edits devcontainer.json rather than running anything.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO_ROOT/scripts/_container.sh"
if [ -f "$REPO_ROOT/scripts/_tools.sh" ]; then
  # shellcheck source=scripts/_tools.sh
  source "$REPO_ROOT/scripts/_tools.sh"
fi

DEVCONTAINER_JSON="$REPO_ROOT/.devcontainer/devcontainer.json"
BIND_ADDR="${DEVC_FORWARD_BIND:-127.0.0.1}"
RUN_DIR="${XDG_RUNTIME_DIR:-/tmp}/devc-forward-ports"
mkdir -p "$RUN_DIR"

usage() {
  cat <<EOF
Usage: forward-port.sh <add|remove|list|clean|persist|unpersist> [args]

  add <port> [host-port]   Forward container:<port> to ${BIND_ADDR}:<host-port>
                           (host-port defaults to the same number)
  remove <host-port>       Stop that relay
  list [--json]            Show active relays, and flag any whose container
                           IP has moved since they were started
  clean                    Stop every relay this script started
  prestart                 Release every relay so a (re)created container can
                           bind its own ports. Run for you by devc up/rebuild
  persist <port> [host-port]
                           Also add it to "appPort" in devcontainer.json, so a
                           rebuild publishes it natively and no relay is needed
  unpersist <port>         Remove it from "appPort" again

Opposite direction (a host app the container should reach): host-port.sh
EOF
}

# The host ports devcontainer.json publishes at create time. An "appPort" entry
# is either "port" or "addr:hostPort:containerPort", and may contain
# ${localEnv:VAR:default} placeholders.
appport_host_ports() {
  python3 - "$DEVCONTAINER_JSON" <<'APPPORT_PY' 2>/dev/null || true
import json, os, re, sys
def expand_env(s):
    return re.sub(r'\$\{localEnv:([^:}]+)(?::([^}]*))?\}', lambda m: os.environ.get(m.group(1), m.group(2) or ''), s)
t = re.sub(r'^\s*//.*$', '', open(sys.argv[1]).read(), flags=re.M)
for e in json.loads(t).get("appPort", []):
    parts = expand_env(str(e)).split(":")
    print(parts[1] if len(parts) == 3 else parts[0])
APPPORT_PY
}

pidfile_for()    { echo "$RUN_DIR/$1.pid"; }
targetfile_for() { echo "$RUN_DIR/$1.target"; }

container_ip() {
  local c
  c="$(find_container "$REPO_ROOT")"
  if [ -z "$c" ]; then
    echo "Error: no running devcontainer found for $REPO_ROOT" >&2
    echo "(start it with 'devc up' - a relay needs a live container to point at)" >&2
    return 1
  fi
  local ip
  ip="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$c" 2>/dev/null)"
  if [ -z "$ip" ]; then
    echo "Error: could not determine the container's IP address" >&2
    return 1
  fi
  echo "$ip"
}

cmd_add() {
  local port="$1"
  local host_port="${2:-$1}"
  local ip; ip="$(container_ip)" || exit 1
  local pidfile; pidfile="$(pidfile_for "$host_port")"

  if [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
    echo "[*] Host port $host_port is already forwarded (relay pid $(cat "$pidfile"))."
    echo "    Re-point it with: $0 remove $host_port && $0 add $port $host_port"
    return 0
  fi

  # Refuse rather than fail obscurely: socat would just exit and leave a stale
  # pidfile, and "address already in use" buried in /dev/null is no help.
  if grep -q . < <(ss -tlnH "sport = :$host_port" 2>/dev/null); then
    echo "Error: host port $host_port is already in use." >&2
    echo "       Pick another: $0 add $port <other-host-port>" >&2
    exit 1
  fi

  # Already in appPort but not published means appPort was edited after the
  # container was created, so a rebuild is pending. The relay is the right
  # stopgap - but say so, because the relay is also what gets released when
  # that rebuild finally happens.
  if grep -qx "$host_port" < <(appport_host_ports); then
    echo "[*] Host port $host_port is already in appPort, so a rebuild is pending."
    echo "    This relay covers the gap until then, and 'devc rebuild' releases it."
  fi

  local container
  container="$(find_container "$REPO_ROOT")"
  if ! grep -qE "[:.]$port( |$)" < <(docker exec "$container" ss -lnt 2>/dev/null); then
    echo "Note: nothing is listening on container port $port yet - the relay will"
    echo "      wait, and start working when your app comes up."
  fi

  nohup socat "TCP-LISTEN:$host_port,bind=$BIND_ADDR,fork,reuseaddr" \
              "TCP:$ip:$port" >/dev/null 2>&1 &
  echo $! > "$pidfile"
  printf '%s:%s\n' "$ip" "$port" > "$(targetfile_for "$host_port")"
  sleep 1
  if ! kill -0 "$(cat "$pidfile")" 2>/dev/null; then
    rm -f "$pidfile" "$(targetfile_for "$host_port")"
    echo "Error: relay failed to start." >&2
    exit 1
  fi
  echo "[+] Forwarding ${BIND_ADDR}:${host_port} -> ${ip}:${port} (relay pid $(cat "$pidfile"))"

  local code
  code=$(curl -sS -m 5 -o /dev/null -w '%{http_code}' "http://${BIND_ADDR}:${host_port}/" 2>/dev/null || true)
  if [ -n "$code" ] && [ "$code" != "000" ]; then
    echo "[+] Answering now - HTTP $code at http://${BIND_ADDR}:${host_port}/"
  else
    echo "[*] Open, but nothing answered yet. Expected if the app isn't up, or if"
    echo "    it doesn't speak HTTP (a raw TCP service forwards fine either way)."
  fi
  echo "[*] Relays die with a host reboot. To survive a REBUILD instead:"
  echo "      $0 persist $port $host_port"
}

cmd_remove() {
  local host_port="$1"
  local quiet="${2:-}"
  local pidfile; pidfile="$(pidfile_for "$host_port")"
  if [ -f "$pidfile" ]; then
    kill "$(cat "$pidfile")" 2>/dev/null || true
    rm -f "$pidfile" "$(targetfile_for "$host_port")"
    [ -z "$quiet" ] && echo "[+] Forward on host port $host_port stopped"
  elif [ -z "$quiet" ]; then
    echo "[*] No relay recorded for host port $host_port"
  fi
  return 0
}

cmd_list() {
  local as_json=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --json) as_json=1; shift ;;
      *)
        echo "Error: unknown option for list: $1" >&2
        usage >&2
        exit 1
        ;;
    esac
  done

  shopt -s nullglob
  local found=0 live_ip=""
  local -a records=()
  live_ip="$(container_ip 2>/dev/null || true)"
  for f in "$RUN_DIR"/*.pid; do
    local host_port; host_port="$(basename "$f" .pid)"
    local pid; pid="$(cat "$f" 2>/dev/null || true)"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      local target; target="$(cat "$(targetfile_for "$host_port")" 2>/dev/null || echo '?')"
      local stale=0
      # A relay points at a fixed IP. Recreate the container and that IP can
      # move, leaving a relay that listens happily and connects to nothing.
      if [ -n "$live_ip" ] && [ "${target%%:*}" != "$live_ip" ]; then
        stale=1
      fi
      if [ "$as_json" -eq 1 ]; then
        records+=("${host_port}|${target}|${pid}|${stale}")
      else
        local note=""
        [ "$stale" -eq 1 ] && note="   [STALE: container is now $live_ip - re-add this one]"
        echo "  ${BIND_ADDR}:${host_port} -> ${target}  (relay pid ${pid})${note}"
      fi
      found=1
    else
      rm -f "$f" "$(targetfile_for "$host_port")"
    fi
  done

  if [ "$as_json" -eq 1 ]; then
    python3 -B - "$BIND_ADDR" "$live_ip" "$DEVCONTAINER_JSON" ${records[@]+"${records[@]}"} <<'PY'
import json, re, sys

bind_addr = sys.argv[1]
live_ip = sys.argv[2] or None
dc_path = sys.argv[3]
raw_records = sys.argv[4:]

forwards = []
for rec in raw_records:
    host_port_s, target, pid_s, stale_s = rec.split("|", 3)
    host_port = int(host_port_s) if host_port_s.isdigit() else host_port_s
    cont_port = None
    if ":" in target:
        tail = target.rsplit(":", 1)[1]
        if tail.isdigit():
            cont_port = int(tail)
    forwards.append({
        "host_port": host_port,
        "container_port": cont_port,
        "bind_address": bind_addr,
        "target": target,
        "pid": int(pid_s) if pid_s.isdigit() else pid_s,
        "stale": stale_s == "1",
    })

app_ports = []
try:
    with open(dc_path, encoding="utf-8") as fh:
        stripped = re.sub(r"^\s*//.*$", "", fh.read(), flags=re.M)
    app_ports = list(json.loads(stripped).get("appPort", []))
except Exception:
    app_ports = []

print(json.dumps({
    "bind_address": bind_addr,
    "live_container_ip": live_ip,
    "forwards": forwards,
    "app_ports": app_ports,
}, indent=2))
PY
    return 0
  fi

  [ "$found" -eq 0 ] && echo "No container ports forwarded."

  local persisted
  persisted="$(python3 - "$DEVCONTAINER_JSON" <<'PY' 2>/dev/null || true
import json, re, sys
t = re.sub(r'^\s*//.*$', '', open(sys.argv[1]).read(), flags=re.M)
print(" ".join(json.loads(t).get("appPort", [])))
PY
)"
  [ -n "$persisted" ] && echo "Published at create time (appPort): $persisted"
  return 0
}

cmd_clean() {
  shopt -s nullglob
  local found=0 f
  for f in "$RUN_DIR"/*.pid; do
    cmd_remove "$(basename "$f" .pid)" quiet
    found=1
  done
  [ "$found" -eq 0 ] && echo "Nothing to clean." || echo "[+] All devc forward relays removed."
}

# Called by `devc up` and `devc rebuild` before the container is (re)created.
#
# A relay is a HOST process pointing at one container IP, so it outlives the
# container it was made for. Normally that is just untidy - `list` flags it as
# STALE - but it turns fatal once the same port is also in appPort: Docker
# cannot bind a port socat is still holding, so `docker run` fails with
#
#   failed to bind host port 127.0.0.1:7900/tcp: address already in use
#
# and leaves the container in Created state, unable to start. Every later
# rebuild hits the same wall, which is exactly how `persist` + a live relay
# bricked this sandbox once. Releasing the ports here is safe: whatever the
# relays pointed at is about to stop existing.
cmd_prestart() {
  shopt -s nullglob
  local f host_port
  local -a stopped=()
  for f in "$RUN_DIR"/*.pid; do
    host_port="$(basename "$f" .pid)"
    if kill -0 "$(cat "$f")" 2>/dev/null; then
      cmd_remove "$host_port" quiet
      stopped+=("$host_port")
    else
      rm -f "$f" "$(targetfile_for "$host_port")"
    fi
  done
  [ "${#stopped[@]}" -eq 0 ] && return 0
  echo "[*] Released ${#stopped[@]} forward relay(s) before (re)creating the container:"
  printf '      host port %s\n' "${stopped[@]}"
  echo "    They pointed at the container being replaced, and a relay still"
  echo "    holding a port stops the new container from binding it."
  echo "    Re-add any you still need once it is up:  devc forward add <port>"
  return 0
}

# Edit the "appPort" array in place. Deliberately text-surgery on the array
# only, like link-folder.py does for "mounts": devcontainer.json is JSONC and a
# json.dump round-trip would strip every comment in the file.
edit_appport() {
  local action="$1" entry="$2"
  python3 - "$DEVCONTAINER_JSON" "$action" "$entry" <<'PY'
import re, sys
path, action, entry = sys.argv[1], sys.argv[2], sys.argv[3]
text = open(path).read()

start = text.index('"appPort"')
open_br = text.index("[", start)
close_br = text.index("]", open_br)
body = text[open_br + 1:close_br]
entries = re.findall(r'"([^"]+)"', body)

if action == "add":
    want_host = entry.split(":")[1]
    for e in entries:
        if e.split(":")[1] == want_host:
            print(f"unchanged|host port {want_host} is already in appPort as {e}")
            raise SystemExit(0)
    entries.append(entry)
    msg = f"added|{entry}"
else:
    keep = [e for e in entries if e.split(":")[2] != entry]
    if len(keep) == len(entries):
        print(f"unchanged|container port {entry} is not in appPort")
        raise SystemExit(0)
    entries, msg = keep, f"removed|container port {entry}"

new = "[\n" + ",\n".join(f'    "{e}"' for e in entries) + "\n  ]"
open(path, "w").write(text[:open_br] + new + text[close_br + 1:])
print(msg)
PY
}

cmd_persist() {
  local port="$1" host_port="${2:-$1}"
  local result
  result="$(edit_appport add "${BIND_ADDR}:${host_port}:${port}")" || exit 1
  case "${result%%|*}" in
    added)     echo "[+] appPort now includes ${result#*|}" ;;
    unchanged) echo "[*] ${result#*|}"; return 0 ;;
  esac
  echo "[*] Docker fixes port maps at create time, so this applies from the NEXT"
  echo "    rebuild onward:  devc rebuild"
  echo "    Until then, the live relay covers it:  $0 add $port $host_port"
  echo "[*] That relay is released automatically by the rebuild. It has to be:"
  echo "    appPort and a relay both want ${BIND_ADDR}:${host_port}, and the relay"
  echo "    holding it is what makes the new container fail to start."
}

cmd_unpersist() {
  local port="$1"
  local result
  result="$(edit_appport remove "$port")" || exit 1
  echo "[*] ${result#*|}"
  [ "${result%%|*}" = "removed" ] && echo "    Applies from the next rebuild."
  return 0
}

# Ensure every port declared in devcontainer.json's appPort is reachable from the host.
# If Docker natively publishes the port (via container create time bindings), no relay is needed.
# If appPort was edited after the container was created, or before a rebuild, automatically
# start a relay so the port is immediately reachable without requiring a rebuild or manual commands.
cmd_sync_appport() {
  local c
  c="$(find_container "$REPO_ROOT" 2>/dev/null)" || return 0
  [ -n "$c" ] || return 0

  local missing
  missing="$(python3 - "$DEVCONTAINER_JSON" "$c" <<'PY' 2>/dev/null || true
import json, os, re, subprocess, sys

c_json = sys.argv[1]
c_id = sys.argv[2]

def expand_env(s):
    return re.sub(r'\$\{localEnv:([^:}]+)(?::([^}]*))?\}', lambda m: os.environ.get(m.group(1), m.group(2) or ''), s)

try:
    raw = subprocess.check_output(["docker", "inspect", "-f", "{{json .HostConfig.PortBindings}}", c_id]).decode().strip()
    bindings = json.loads(raw) or {}
except Exception:
    bindings = {}

with open(c_json) as f:
    text = re.sub(r'^\s*//.*$', '', f.read(), flags=re.M)
app_ports = json.loads(text).get("appPort", [])

for entry in app_ports:
    parts = expand_env(str(entry)).split(":")
    if len(parts) == 3:
        host_port = parts[1]
        cont_port = parts[2]
    elif len(parts) == 2:
        host_port = parts[0]
        cont_port = parts[1]
    else:
        host_port = parts[0]
        cont_port = parts[0]

    tcp_key = f"{cont_port}/tcp"
    # If this container port is already natively published on any host port
    # (e.g. dynamically selected at container creation), do not add a relay.
    if tcp_key in bindings and bindings[tcp_key]:
        continue

    print(f"{cont_port}:{host_port}")
PY
)"

  if [ -n "$missing" ]; then
    while IFS=: read -r cont_port host_port; do
      [ -n "$cont_port" ] || continue
      cmd_add "$cont_port" "$host_port" >/dev/null 2>&1 || true
    done <<< "$missing"
  fi
}

case "${1:-}" in
  add)          [ -n "${2:-}" ] || { usage; exit 1; }; cmd_add "$2" "${3:-}" ;;
  remove)       [ -n "${2:-}" ] || { usage; exit 1; }; cmd_remove "$2" ;;
  list)         shift; cmd_list "$@" ;;
  clean)        cmd_clean ;;
  prestart)     cmd_prestart ;;
  sync-appport) cmd_sync_appport ;;
  persist)      [ -n "${2:-}" ] || { usage; exit 1; }; cmd_persist "$2" "${3:-}" ;;
  unpersist)    [ -n "${2:-}" ] || { usage; exit 1; }; cmd_unpersist "$2" ;;
  *)            usage; exit 1 ;;
esac
