#!/bin/bash
# Expose ONE host port to the container, and nothing else. Run on the HOST.
#
# The container can't reach the host by default here - ufw blocks the docker
# bridge, which is the right default - so an app on http://localhost:8000 is
# invisible from inside. This opens a single, named path to it:
#
#   1. a socat relay bound to the bridge IP only (172.17.0.1), forwarding to
#      127.0.0.1:<port> on the host
#   2. a ufw rule allowing just that port, just from the bridge subnet
#
# Why not the obvious alternatives:
#   - Binding your app to 0.0.0.0 exposes it to the whole LAN. The relay keeps
#     the app on localhost and exposes it only to containers.
#   - `--network=host` would give the container the host's entire network
#     stack, and would also let sentinel's iptables rules rewrite HOST
#     traffic. Never do that with this sandbox.
#
# Nothing here persists across a host reboot, by design.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO_ROOT/scripts/_container.sh"

# Common dev-server ports, opened together by `host-port defaults` so the
# usual cases work without a round-trip through the user. Everything else
# stays closed and has to be asked for explicitly - that's the point.
DEFAULT_PORTS="${DEVC_DEFAULT_PORTS:-3000 4200 5000 5173 8000 8080 8081 9000}"

BRIDGE_IP="${DEVC_BRIDGE_IP:-172.17.0.1}"
BRIDGE_NET="${DEVC_BRIDGE_NET:-172.17.0.0/16}"
RUN_DIR="${XDG_RUNTIME_DIR:-/tmp}/devc-host-ports"
mkdir -p "$RUN_DIR"

usage() {
  cat <<EOF
Usage: host-port.sh <add|defaults|remove|clean|list> [port|--clean]

  add <port>     Expose host 127.0.0.1:<port> to containers at ${BRIDGE_IP}:<port>
  defaults       Open the common dev-server ports in one go:
                 ${DEFAULT_PORTS}
  defaults --clean
                 Close all of those again
  remove <port>  Tear down the relay and the firewall rule
  clean          Remove every relay and rule this script created
  list           Show what's currently exposed

From inside the container, reach it at:  http://${BRIDGE_IP}:<port>
                                    or:  http://host.docker.internal:<port>
EOF
}

pidfile_for() { echo "$RUN_DIR/$1.pid"; }

# ufw prints one "WARN: uid is 0 but <path> is owned by N" line per config file
# when /etc isn't root-owned - 30 lines of noise per invocation, which buries
# the actual result. Swallow those but remember we saw them, so the real
# problem gets reported once at the end instead of being drowned out.
UFW_OWNERSHIP_WARNING=0
ufw_run() {
  local out rc=0
  out=$(sudo ufw "$@" 2>&1) || rc=$?
  if grep -q "uid is 0 but" <<<"$out"; then
    UFW_OWNERSHIP_WARNING=1
  fi
  grep -v "^WARN: uid is 0 but" <<<"$out" | grep -v '^$' || true
  return $rc
}

report_ufw_ownership() {
  [ "$UFW_OWNERSHIP_WARNING" -eq 1 ] || return 0
  cat >&2 <<'WARNMSG'

[!] ufw warned that its config files are not owned by root.
    That is a host problem, not a sandbox one, and it is worth fixing: if
    /etc/passwd or /etc/shadow are writable by your user, any process running
    as you can grant itself root. Check with:

        ls -l /etc/passwd /etc/shadow /etc/group

    See "Host hygiene" in the README for the repair.
WARNMSG
}

cmd_add() {
  local port="$1"
  local quiet="${2:-}"
  local pidfile; pidfile=$(pidfile_for "$port")

  if [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
    echo "[*] Port $port is already exposed (relay pid $(cat "$pidfile"))."
  else
    if [ -z "$quiet" ] && ! grep -q . < <(ss -tlnH "sport = :$port" 2>/dev/null); then
      echo "Note: nothing is listening on host port $port yet - the relay will"
      echo "      wait, and start working when your app comes up."
    fi
    # bind= restricts the listener to the docker bridge: not 0.0.0.0, so this
    # never becomes reachable from the LAN.
    nohup socat "TCP-LISTEN:$port,bind=$BRIDGE_IP,fork,reuseaddr" \
                "TCP:127.0.0.1:$port" >/dev/null 2>&1 &
    echo $! > "$pidfile"
    sleep 1
    if ! kill -0 "$(cat "$pidfile")" 2>/dev/null; then
      rm -f "$pidfile"
      echo "Error: relay failed to start (is $BRIDGE_IP:$port already bound?)" >&2
      exit 1
    fi
    echo "[+] Relay listening on $BRIDGE_IP:$port -> 127.0.0.1:$port (pid $(cat "$pidfile"))"
  fi

  # Scoped to this port, this protocol, and the bridge subnet only.
  ufw_run allow in on docker0 proto tcp from "$BRIDGE_NET" to "$BRIDGE_IP" port "$port" \
    comment "devc host-port $port" >/dev/null
  echo "[+] Firewall allows ${BRIDGE_NET} -> ${BRIDGE_IP}:${port}/tcp"

  local container
  container="$(find_container "$REPO_ROOT")"
  [ -n "$container" ] || return 0

  # curl exits non-zero on timeout AND prints http_code 000, so the old code
  # managed to claim "reachable, HTTP 000". Judge on the code itself.
  local code
  code=$(docker exec "$container" curl -sS -m 5 -o /dev/null \
           -w '%{http_code}' "http://$BRIDGE_IP:$port/" 2>/dev/null || true)
  if [ -n "$code" ] && [ "$code" != "000" ]; then
    echo "[+] Reachable from the container - HTTP $code at http://$BRIDGE_IP:$port/"
  elif [ -z "$quiet" ]; then
    echo "[*] Open, but nothing answered yet. Expected if the app isn't running;"
    echo "    otherwise confirm it listens on 127.0.0.1:$port (ss -tlnp \"sport = :$port\")."
  fi
}

cmd_remove() {
  local port="$1"
  local quiet="${2:-}"
  local pidfile; pidfile=$(pidfile_for "$port")
  if [ -f "$pidfile" ]; then
    kill "$(cat "$pidfile")" 2>/dev/null || true
    rm -f "$pidfile"
    [ -z "$quiet" ] && echo "[+] Relay for port $port stopped"
  elif [ -z "$quiet" ]; then
    echo "[*] No relay recorded for port $port"
  fi
  ufw_run delete allow in on docker0 proto tcp from "$BRIDGE_NET" to "$BRIDGE_IP" port "$port" \
    >/dev/null 2>&1 || true
  echo "[+] Port $port closed"
}

cmd_list() {
  shopt -s nullglob
  local found=0
  for f in "$RUN_DIR"/*.pid; do
    local port; port=$(basename "$f" .pid)
    if kill -0 "$(cat "$f")" 2>/dev/null; then
      echo "  $BRIDGE_IP:$port -> 127.0.0.1:$port  (relay pid $(cat "$f"))"
      found=1
    else
      rm -f "$f"
    fi
  done
  [ "$found" -eq 0 ] && echo "No host ports exposed."
  return 0
}

cmd_defaults() {
  local clean="${1:-}"
  local p
  if [ "$clean" = "--clean" ]; then
    echo "[*] Closing default dev ports: $DEFAULT_PORTS"
    for p in $DEFAULT_PORTS; do
      cmd_remove "$p" quiet
    done
    echo "[+] Defaults closed."
    report_ufw_ownership
    return 0
  fi
  echo "[*] Opening default dev ports: $DEFAULT_PORTS"
  echo "    Quiet unless something is wrong; ports with no app yet are normal."
  for p in $DEFAULT_PORTS; do
    cmd_add "$p" quiet || echo "[!] skipped $p"
  done
  echo "[+] Defaults open. Anything else: $0 add <port>"
  report_ufw_ownership
}

# Tear down everything this script has set up, defaults or not - the relays it
# recorded plus any ufw rule it tagged with its own comment.
cmd_clean() {
  local p found=0
  shopt -s nullglob
  for f in "$RUN_DIR"/*.pid; do
    p=$(basename "$f" .pid)
    cmd_remove "$p" quiet
    found=1
  done
  # Rules can outlive the relays (e.g. after a reboot killed the socat
  # processes), so sweep ufw for anything this script tagged.
  local tagged
  tagged=$(sudo ufw status numbered 2>/dev/null | grep -oE "devc host-port [0-9]+" \
           | grep -oE "[0-9]+$" | sort -u || true)
  for p in $tagged; do
    cmd_remove "$p" quiet
    found=1
  done
  [ "$found" -eq 0 ] && echo "Nothing to clean." || echo "[+] All devc host-port relays and rules removed."
  report_ufw_ownership
}

case "${1:-}" in
  add)      [ -n "${2:-}" ] || { usage; exit 1; }; cmd_add "$2"; report_ufw_ownership ;;
  defaults) cmd_defaults "${2:-}" ;;
  clean)    cmd_clean ;;
  remove) [ -n "${2:-}" ] || { usage; exit 1; }; cmd_remove "$2"; report_ufw_ownership ;;
  list)   cmd_list ;;
  *)      usage; exit 1 ;;
esac
