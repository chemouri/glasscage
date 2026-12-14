#!/bin/bash
# Traffic inspector. Run on the HOST.
#
# Views the sandbox's decrypted traffic, with the TLS keylog already wired up
# so nothing has to be configured by hand (the manual Wireshark route needs the
# preference set AND a reload before already-loaded packets decrypt, which is
# easy to miss).
#
# Bootstraps what it needs: if capture isn't running it starts sentinel, and it
# reports any client whose TLS session predates glassgate - those can
# never be decrypted, which is the single most common reason traffic looks
# opaque.
#
# Modes:
#   (default)   live GUI  - streams packets out of the container into Wireshark
#   --file      saved GUI - opens the ring-buffer pcap sentinel already wrote
#   --stdout    live text - decrypted request/response lines in the terminal
#   --verbose   with --stdout, also print headers and decoded JSON bodies
#   --stats     per-endpoint upload/download totals from the saved capture
#   --reconnect bounce long-lived clients first so their TLS is interceptable
#
# An optional filter name (from config.yaml `filters:`) applies that regex as a
# display filter; omit it, or pass "all", for everything.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO_ROOT/scripts/_container.sh"

PCAP_DIR="$REPO_ROOT/shared/captures"
KEYLOG="$PCAP_DIR/sslkeylog.log"
CONFIG="$REPO_ROOT/shared/config.yaml"

MODE="live"
VERBOSE=0
RECONNECT=0
FILTER_NAME="all"
for arg in "$@"; do
  case "$arg" in
    --web)     MODE="web" ;;
    --file)    MODE="file" ;;
    --stdout)  MODE="stdout" ;;
    --stats)   MODE="stats" ;;
    --verbose)   VERBOSE=1 ;;
    --reconnect) RECONNECT=1 ;;
    -h|--help)
      echo "Usage: inspect-traffic.sh [--web|--file|--stdout|--stats] [--verbose] [--reconnect] [<filter-name>|all]"
      echo "  (no mode)  live GUI, TLS keys preloaded"
      echo "  --web      print/open the authenticated Sentinel Web UI URL"
      echo "  --file     open the saved capture in the GUI"
      echo "  --stdout   live decrypted request/response lines in the terminal"
      echo "  --verbose    ...with full headers and decoded JSON bodies"
      echo "  --stats    per-endpoint upload/download totals"
      echo "  --reconnect  bounce long-lived clients so their TLS can be intercepted"
      echo "  Filter names come from shared/config.yaml (filters:)."
      exit 0
      ;;
    *) FILTER_NAME="$arg" ;;
  esac
done

# Resolve a named regex from config.yaml into a tshark/Wireshark display filter.
DISPLAY_FILTER=""
if [ "$FILTER_NAME" != "all" ]; then
  REGEX=$(python3 -c "
import yaml, sys
cfg = yaml.safe_load(open('$CONFIG'))
for f in cfg.get('filters', []):
    if f['name'] == '$FILTER_NAME':
        print(f['regex']); break
" 2>/dev/null)
  if [ -z "$REGEX" ]; then
    KNOWN=$(python3 -c "
import yaml
cfg = yaml.safe_load(open('$CONFIG'))
for f in cfg.get('filters', []):
    print(' -', f['name'])
" 2>/dev/null)
    {
      echo "Unknown filter '$FILTER_NAME'. Known filters:"
      echo "$KNOWN"
      echo " - all  (no filter, everything)"
    } >&2
    exit 1
  fi
  # r"..." raw-string literals: config regexes contain \. and Wireshark 4.x
  # rejects backslash escapes it doesn't recognise inside a normal "..." string
  # ("\. is not a valid character escape sequence"). Raw strings pass the regex
  # through to the matcher untouched.
  DISPLAY_FILTER="(http.request.full_uri matches r\"$REGEX\") or (http2.header.value matches r\"$REGEX\")"
fi

# Array, not a bare string: the filter contains spaces and quotes, so an
# unquoted expansion would word-split it into garbage arguments.
FILTER_ARGS=()
[ -n "$DISPLAY_FILTER" ] && FILTER_ARGS=(-Y "$DISPLAY_FILTER")

if [ ! -s "$KEYLOG" ]; then
  echo "Warning: $KEYLOG is empty or missing - nothing will decrypt." >&2
  echo "         Start capture first: ./scripts/gcage sentinel start" >&2
fi

# --- snapshot helper: both --file and --stats read the pcap sentinel is still
# --- writing, so work from a repaired copy rather than the live file.
snapshot_pcap() {
  local src="$1" workdir="$2"
  cp "$src" "$workdir/snapshot.pcap"
  if command -v editcap >/dev/null 2>&1 \
     && editcap "$workdir/snapshot.pcap" "$workdir/clean.pcap" >/dev/null 2>&1 \
     || [ -s "$workdir/clean.pcap" ]; then
    echo "$workdir/clean.pcap"
  else
    echo "$workdir/snapshot.pcap"
  fi
}

find_pcap() {
  ls -t "$PCAP_DIR"/raw_traffic.pcap* 2>/dev/null | head -1
}

# --- web mode: Sentinel Web UI -----------------------------------------------
if [ "$MODE" = "web" ]; then
  exec "$REPO_ROOT/scripts/gcage" sentinel url
fi

# --- stats mode: per-endpoint byte totals ------------------------------------
if [ "$MODE" = "stats" ]; then
  PCAP=$(find_pcap)
  if [ -z "$PCAP" ]; then
    echo "Error: no raw_traffic.pcap* found in $PCAP_DIR" >&2
    exit 1
  fi
  WORKDIR=$(mktemp -d)
  trap 'rm -rf "$WORKDIR"' EXIT
  OPENFILE=$(snapshot_pcap "$PCAP" "$WORKDIR")
  exec python3 "$REPO_ROOT/scripts/traffic-stats.py" "$OPENFILE" --keylog "$KEYLOG"
fi

# --- saved-file mode: no container needed, the pcap is already bind-mounted ---
if [ "$MODE" = "file" ]; then
  PCAP=$(ls -t "$PCAP_DIR"/raw_traffic.pcap* 2>/dev/null | head -1)
  if [ -z "$PCAP" ]; then
    echo "Error: no raw_traffic.pcap* found in $PCAP_DIR" >&2
    echo "(has sentinel captured anything yet? './scripts/gcage sentinel status')" >&2
    exit 1
  fi

  # sentinel's tcpdump is probably still appending to this file, so opening it
  # directly means Wireshark hits a half-written packet at the end and pops
  # "The capture file appears to have been cut short in the middle of a
  # packet." Snapshot it, then let editcap rewrite whole packets only, which
  # drops the partial tail.
  WORKDIR=$(mktemp -d)
  trap 'rm -rf "$WORKDIR"' EXIT
  SNAPSHOT="$WORKDIR/snapshot.pcap"
  cp "$PCAP" "$SNAPSHOT"
  OPENFILE="$SNAPSHOT"
  if command -v editcap >/dev/null 2>&1; then
    if editcap "$SNAPSHOT" "$WORKDIR/clean.pcap" >/dev/null 2>&1 \
       || [ -s "$WORKDIR/clean.pcap" ]; then
      OPENFILE="$WORKDIR/clean.pcap"
    fi
  fi

  echo "[*] Opening a snapshot of $PCAP with keylog $KEYLOG"
  echo "    (a copy - sentinel keeps writing to the original)"
  wireshark -r "$OPENFILE" -o "tls.keylog_file:$KEYLOG" "${FILTER_ARGS[@]}"
  exit $?
fi

# --- make sure there is actually something to inspect ------------------------
# Decryption depends on glassgate being in the path when a TLS session
# is negotiated, so a stopped capture means opaque traffic rather than an
# obvious error. Start it rather than making the user discover that themselves.
ensure_capture_running() {
  local container="$1"
  if docker exec "$container" pgrep -x glassgate >/dev/null 2>&1; then
    return 0
  fi
  if docker exec "$container" bash -c '. /workspace/scripts/_tools.sh 2>/dev/null && ! tool_enabled sentinel' 2>/dev/null; then
    echo "[*] In-container Glassgate is disabled (INSTALL_SENTINEL=0 in .devcontainer/tools.env); TLS keylog requires enabling Glassgate or host-side Transparent+Containers mode." >&2
    return 1
  fi
  echo "[*] Capture isn't running - starting glassgate..." >&2
  docker exec "$container" /workspace/.devcontainer/sentinel/sentinel.sh start 2>&1 | sed "s/^/    /" >&2
  local i
  for i in $(seq 1 15); do
    if docker exec "$container" pgrep -x glassgate >/dev/null 2>&1; then
      echo "[+] Capture is up." >&2
      return 0
    fi
    sleep 1
  done
  echo "Warning: glassgate still isn't running - TLS won't decrypt." >&2
  echo "         Check: ./scripts/glasscage sentinel status" >&2
  return 1
}

# --- live GUI needs dumpcap; sort that out before doing any work ------------
# Wireshark shells out to dumpcap for ANY live capture, even reading a pipe.
# On Debian/Ubuntu dumpcap is root:wireshark mode 0754, so it's unusable
# outside the wireshark group and the GUI dies with a bare "Permission denied".
if [ "$MODE" = "live" ] && ! [ -x "$(command -v dumpcap || echo /usr/bin/dumpcap)" ]; then
  if id -nG 2>/dev/null | tr ' ' '\n' | grep -qx wireshark; then
    # In the group for this session and still can't exec it - not a group problem.
    echo "Error: dumpcap exists but isn't executable even though you're in the" >&2
    echo "       'wireshark' group. Check its permissions:" >&2
    echo "         ls -l \$(command -v dumpcap)" >&2
    echo "         sudo dpkg-reconfigure wireshark-common   # Debian/Ubuntu" >&2
    exit 1
  elif getent group wireshark 2>/dev/null | grep -qE "(:|,)$USER(,|$)"; then
    # Member on disk, but this shell was started before usermod ran, so its
    # process credentials predate the change. Re-exec under the group rather
    # than making the user log out - the guard var stops an infinite loop if
    # sg somehow still doesn't grant it.
    if [ -z "${SENTINEL_SG_RETRY:-}" ] && command -v sg >/dev/null 2>&1; then
      echo "[*] You're in the 'wireshark' group but this shell predates that" >&2
      echo "    change - re-running under 'sg wireshark'." >&2
      export SENTINEL_SG_RETRY=1
      exec sg wireshark -c "$(printf '%q ' "$0" "$@")"
    fi
    echo "Error: still can't execute dumpcap after re-running under 'sg wireshark'." >&2
    echo "       Log out and back in for the group change to take full effect." >&2
    exit 1
  else
    echo "Error: can't execute dumpcap, which Wireshark needs for live capture." >&2
    echo "       You're not in the 'wireshark' group. One-time fix:" >&2
    echo >&2
    echo "         sudo usermod -aG wireshark $USER" >&2
    echo >&2
    echo "       Meanwhile these need no dumpcap and work right now:" >&2
    echo "         ./scripts/gcage wireshark --stdout   # live, in the terminal" >&2
    echo "         ./scripts/gcage wireshark --file     # the captured pcap in the GUI" >&2
    exit 1
  fi
fi

# --- live modes: stream a fresh capture out of the container over stdout ---
CONTAINER="$(find_container "$REPO_ROOT")"
if [ -z "$CONTAINER" ]; then
  echo "Error: no running devcontainer found for $REPO_ROOT" >&2
  exit 1
fi

ensure_capture_running "$CONTAINER" || true

if [ "$RECONNECT" -eq 1 ]; then
  # Deliberately NOT here: bouncing clients before the capture is listening
  # means the new TLS handshake happens off-camera, and tshark needs to see
  # ClientHello/ServerHello to bind a keylog entry to a session - so the
  # traffic would stay opaque despite having the keys. Scheduled just after
  # the pipeline starts instead (see below).
  :
else
  # Sessions negotiated before glassgate started keep keys we never saw, so
  # they stay opaque no matter what. Name the culprits instead of letting it
  # look like decryption is broken.
  STALE=$(docker exec "$CONTAINER" bash -lc "sentinel status 2>/dev/null" \
          | grep -A5 "cannot be decrypted" | grep "^  - " || true)
  if [ -n "$STALE" ]; then
    echo "[!] These hold TLS sessions older than the capture, so their traffic" >&2
    echo "    cannot be decrypted:" >&2
    echo "$STALE" >&2
    echo "    Re-run with --reconnect to bounce them." >&2
  fi
fi

echo "[*] Live capture from $CONTAINER, keylog $KEYLOG. Ctrl+C to stop."

# Killing the host side of a `docker exec` pipeline does NOT stop the process
# inside the container - it keeps capturing as root forever, and every run
# would leak another one. So the container-side shell records its own PID
# (exec preserves it, so the pidfile ends up holding tcpdump's real PID) and
# we kill that explicitly on the way out, however we exit.
PIDFILE="/tmp/sentinel-wireshark-$$-$(date +%s).pid"
cleanup() {
  [ -n "${RECONNECT_PID:-}" ] && kill "$RECONNECT_PID" 2>/dev/null
  docker exec "$CONTAINER" sh -c \
    "[ -f $PIDFILE ] && sudo kill \$(cat $PIDFILE) 2>/dev/null; sudo rm -f $PIDFILE" \
    >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

# Bounce stale clients a moment AFTER the capture is live, so their fresh
# handshakes land inside the capture window and can be decrypted.
if [ "$RECONNECT" -eq 1 ]; then
  (
    sleep 3
    docker exec "$CONTAINER" sentinel reconnect 2>&1 | sed "s/^/    /" >&2
  ) &
  RECONNECT_PID=$!
fi

# -U = pack-per-packet flush, so packets reach the pipe immediately rather than
# sitting in a block buffer. tcpdump's own chatter goes to stderr; stdout must
# stay pure pcap for the reader on the other side of the pipe.
CAPTURE="echo \$\$ > $PIDFILE; exec tcpdump -i any -U -s 0 -w -"

if [ "$MODE" = "stdout" ]; then
  # Include DNS queries/responses, HTTP/HTTP2, and TLS SNI handshakes so destination
  # domain names and resolved IPv4/IPv6 addresses are clearly visible in the terminal.
  if [ ${#FILTER_ARGS[@]} -eq 0 ]; then
    FILTER_ARGS=(-Y "dns or http or http2 or tls.handshake.type == 1")
  fi
  VERBOSE_ARGS=()
  # -O expands only these protocols in full (headers + decoded JSON body) and
  # leaves everything else as a one-line summary, so you get bodies without a
  # wall of TCP/IP detail.
  [ "$VERBOSE" -eq 1 ] && VERBOSE_ARGS=(-O http,http2,json,data-text-lines)

  COLUMN_FORMAT='gui.column.format:"Time","%t","Source","%s","Destination","%d","Host / Domain","%Cus:http.host || http2.headers.authority || tls.handshake.extensions_server_name || dns.qry.name","Info","%i"'

  docker exec "$CONTAINER" sudo sh -c "$CAPTURE" 2>/dev/null \
    | tshark -r - -o "tls.keylog_file:$KEYLOG" -o "$COLUMN_FORMAT" -t a "${FILTER_ARGS[@]}" "${VERBOSE_ARGS[@]}" -l
else
  # Check if wireshark GUI binary is present; fall back to terminal tshark if not installed.
  if ! command -v wireshark >/dev/null 2>&1; then
    echo "[*] Wireshark GUI not installed on host - streaming live traffic in terminal via tshark:" >&2
    echo "    (Install 'wireshark' for GUI, or pass '--stdout' / '--stats' explicitly)" >&2
    if [ ${#FILTER_ARGS[@]} -eq 0 ]; then
      FILTER_ARGS=(-Y "dns or http or http2 or tls.handshake.type == 1")
    fi
    COLUMN_FORMAT='gui.column.format:"Time","%t","Source","%s","Destination","%d","Host / Domain","%Cus:http.host || http2.headers.authority || tls.handshake.extensions_server_name || dns.qry.name","Info","%i"'
    docker exec "$CONTAINER" sudo sh -c "$CAPTURE" 2>/dev/null \
      | tshark -r - -o "tls.keylog_file:$KEYLOG" -o "$COLUMN_FORMAT" -t a "${FILTER_ARGS[@]}" -l
  else
    docker exec "$CONTAINER" sudo sh -c "$CAPTURE" 2>/dev/null \
      | wireshark -k -i - -o "tls.keylog_file:$KEYLOG" "${FILTER_ARGS[@]}"
  fi
fi
