#!/bin/bash
# Traffic inspector. Run on the HOST.
#
# Inspects the sandbox's live decrypted L7 traffic via Glasstap's authenticated
# HTTP/WebSocket API and built-in decrypted L7 PCAP Session Recorder (no TLS
# keylog files or raw tcpdump hacks required).
#
# Modes:
#   (default)        live decrypted L7 Wireshark GUI (falls back to live terminal stream)
#   --web            print/open the authenticated Glasstap Web UI URL
#   --stats          per-endpoint decrypted traffic summary from Glasstap (or --pcap FILE)
#   --stdout         live decrypted L7 request/response stream in the terminal
#   --record [secs]  record decrypted L7 PCAP via Glasstap and copy it to shared/captures/
#   --file           open latest decrypted L7 PCAP in Wireshark GUI (or dissect via tshark)
#   --reconnect      bounce long-lived clients so their TLS sessions route through Glasstap
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO_ROOT/scripts/_container.sh"

PCAP_DIR="$REPO_ROOT/shared/captures"
INSPECT_PY="$REPO_ROOT/scripts/inspect-glassgate.py"

MODE="live"
VERBOSE=0
NO_FOLLOW=0
RECONNECT=0
RAW_BYTES=0
TOP_N="30"
LIMIT_N="25"
PCAP_FILE=""
RECORD_SECS=""
FILTER_NAME="all"

while [ $# -gt 0 ]; do
  case "$1" in
    --web)       MODE="web"; shift ;;
    --file)      MODE="file"; shift ;;
    --stdout)    MODE="stdout"; shift ;;
    --stats)     MODE="stats"; shift ;;
    --record)
      MODE="record"
      shift
      if [ $# -gt 0 ] && [[ "$1" =~ ^[0-9]+$ ]]; then
        RECORD_SECS="$1"
        shift
      fi
      ;;
    --verbose)   VERBOSE=1; shift ;;
    --no-follow) NO_FOLLOW=1; shift ;;
    --reconnect) RECONNECT=1; shift ;;
    --bytes)     RAW_BYTES=1; shift ;;
    --top)
      TOP_N="${2:-30}"
      shift 2
      ;;
    --limit)
      LIMIT_N="${2:-25}"
      shift 2
      ;;
    --pcap)
      PCAP_FILE="${2:-}"
      shift 2
      ;;
    --filter)
      FILTER_NAME="${2:-all}"
      shift 2
      ;;
    -h|--help)
      cat <<'EOF'
Usage: inspect-traffic.sh [MODE] [OPTIONS] [<filter>|all]

Modes:
  (default)        live decrypted L7 Wireshark GUI (or terminal stream fallback)
  --web            print/open the authenticated Glasstap Web UI URL
  --stats          per-endpoint decrypted traffic totals (live API, or --pcap FILE)
  --stdout         live decrypted L7 request/response stream in the terminal
  --record [secs]  record decrypted L7 PCAP via Glasstap (default: until Ctrl+C)
  --file           open latest decrypted L7 PCAP in Wireshark GUI (or tshark)

Options:
  --verbose        with --stdout, include headers and decoded body previews
  --no-follow      with --stdout, print recent flows and exit immediately
  --limit N        with --stdout, initial recent flow count (default: 25)
  --top N          with --stats, max endpoints to display (default: 30)
  --bytes          with --stats, display raw byte counts
  --pcap FILE      with --stats, analyze an offline PCAP file via traffic-stats.py
  --filter PAT     regex/substring filter on domain, host, or process
  --reconnect      bounce long-lived clients so their TLS can be intercepted
EOF
      exit 0
      ;;
    --)
      shift
      break
      ;;
    -*)
      echo "Error: unknown option: $1" >&2
      exit 1
      ;;
    *)
      FILTER_NAME="$1"
      shift
      ;;
  esac
done

# --- web mode: Glassgate Web UI ----------------------------------------------
if [ "$MODE" = "web" ]; then
  exec "$REPO_ROOT/scripts/gcage" sentinel url
fi

# --- offline --stats --pcap FILE (no container needed) -----------------------
if [ "$MODE" = "stats" ] && [ -n "$PCAP_FILE" ]; then
  if [ ! -f "$PCAP_FILE" ]; then
    echo "Error: PCAP file not found: $PCAP_FILE" >&2
    exit 1
  fi
  STATS_ARGS=("$PCAP_FILE" --top "$TOP_N")
  [ "$RAW_BYTES" -eq 1 ] && STATS_ARGS+=(--bytes)
  exec python3 "$REPO_ROOT/scripts/traffic-stats.py" "${STATS_ARGS[@]}"
fi

# --- make sure Glasstap is running inside the container ---------------------
ensure_capture_running() {
  local container="$1"
  if docker exec "$container" sh -c 'pgrep -x glasstap >/dev/null 2>&1 || pgrep -x glassgate >/dev/null 2>&1'; then
    return 0
  fi
  if docker exec "$container" bash -c '. /workspace/scripts/_tools.sh 2>/dev/null && ! tool_enabled sentinel' 2>/dev/null; then
    echo "[*] In-container Glasstap is disabled (INSTALL_SENTINEL=0 in .devcontainer/tools.env)." >&2
    return 1
  fi
  echo "[*] Glasstap isn't running - starting sentinel..." >&2
  docker exec "$container" /workspace/.devcontainer/sentinel/sentinel.sh start 2>&1 | sed "s/^/    /" >&2
  local _i
  for _i in $(seq 1 15); do
    if docker exec "$container" sh -c 'pgrep -x glasstap >/dev/null 2>&1 || pgrep -x glassgate >/dev/null 2>&1'; then
      echo "[+] Glasstap is up." >&2
      return 0
    fi
    sleep 1
  done
  echo "Warning: glasstap still isn't running. Check: ./scripts/gcage sentinel status" >&2
  return 1
}

find_local_pcap() {
  ls -t "$PCAP_DIR"/*.pcap* "$PCAP_DIR"/recordings/*.pcap* 2>/dev/null | head -1 || true
}

CONTAINER="$(find_container "$REPO_ROOT" || true)"

# --- --file mode: open latest decrypted L7 PCAP ------------------------------
if [ "$MODE" = "file" ]; then
  WORKDIR="$(mktemp -d)"
  trap 'rm -rf "$WORKDIR"' EXIT
  OPENFILE=""
  SRC_LABEL=""

  if [ -n "$CONTAINER" ] && docker exec "$CONTAINER" sh -c 'pgrep -x glasstap >/dev/null 2>&1 || pgrep -x glassgate >/dev/null 2>&1'; then
    LATEST_JSON="$(python3 "$INSPECT_PY" --container "$CONTAINER" pcap-latest 2>/dev/null || true)"
    CONTAINER_PCAP="$(python3 -c '
import json, sys
try:
    d = json.loads(sys.argv[1])
except Exception:
    sys.exit(0)
rec = d.get("recording") or {}
latest = d.get("latest") or {}
path = ""
if isinstance(rec, dict) and rec.get("active") and rec.get("full_path"):
    path = rec["full_path"]
elif isinstance(latest, dict):
    path = latest.get("full_path") or ""
    if not path and latest.get("name"):
        base = d.get("recordings_dir") or d.get("captures_dir") or "/shared/captures/recordings"
        path = base.rstrip("/") + "/" + latest["name"]
elif isinstance(latest, str):
    path = latest
print(path)
' "$LATEST_JSON" 2>/dev/null || true)"
    if [ -n "$CONTAINER_PCAP" ]; then
      if docker exec -u 0 "$CONTAINER" test -s "$CONTAINER_PCAP" 2>/dev/null; then
        docker exec -u 0 "$CONTAINER" cat "$CONTAINER_PCAP" > "$WORKDIR/snapshot.pcap"
        chmod 0600 "$WORKDIR/snapshot.pcap"
        OPENFILE="$WORKDIR/snapshot.pcap"
        SRC_LABEL="$CONTAINER:$CONTAINER_PCAP"
      fi
    fi
  fi

  if [ -z "$OPENFILE" ]; then
    LOCAL_PCAP="$(find_local_pcap)"
    if [ -n "$LOCAL_PCAP" ] && [ -r "$LOCAL_PCAP" ]; then
      cp "$LOCAL_PCAP" "$WORKDIR/snapshot.pcap"
      OPENFILE="$WORKDIR/snapshot.pcap"
      SRC_LABEL="$LOCAL_PCAP"
    fi
  fi

  if [ -z "$OPENFILE" ]; then
    echo "No saved PCAP recording found yet. Record decrypted L7 traffic with: gcage inspect --record 15" >&2
    exit 1
  fi

  if command -v editcap >/dev/null 2>&1; then
    if editcap "$OPENFILE" "$WORKDIR/clean.pcap" >/dev/null 2>&1 && [ -s "$WORKDIR/clean.pcap" ]; then
      OPENFILE="$WORKDIR/clean.pcap"
    fi
  fi

  if command -v wireshark >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    echo "[*] Opening decrypted L7 PCAP snapshot ($SRC_LABEL) in Wireshark..."
    exec wireshark -r "$OPENFILE"
  elif command -v tshark >/dev/null 2>&1; then
    echo "[*] Dissecting decrypted L7 PCAP snapshot ($SRC_LABEL) via tshark:"
    exec tshark -r "$OPENFILE"
  else
    echo "Saved PCAP snapshot copied to: $OPENFILE (install wireshark or tshark to inspect)"
    exit 0
  fi
fi

# --- Remaining modes require a running devcontainer --------------------------
if [ -z "$CONTAINER" ]; then
  echo "Error: no running devcontainer found for $REPO_ROOT" >&2
  exit 1
fi

ensure_capture_running "$CONTAINER" || true

# --- --stats mode (live decrypted Glassgate API) -----------------------------
if [ "$MODE" = "stats" ]; then
  if [ "$RECONNECT" -eq 1 ]; then
    docker exec "$CONTAINER" /workspace/.devcontainer/sentinel/sentinel.sh reconnect 2>&1 | sed "s/^/    /" >&2 || true
  fi
  STATS_ARGS=(--container "$CONTAINER" stats --top "$TOP_N")
  [ "$RAW_BYTES" -eq 1 ] && STATS_ARGS+=(--bytes)
  [ "$FILTER_NAME" != "all" ] && STATS_ARGS+=(--filter "$FILTER_NAME")
  exec python3 "$INSPECT_PY" "${STATS_ARGS[@]}"
fi

# --- --stdout mode (live decrypted L7 terminal stream) -----------------------
if [ "$MODE" = "stdout" ]; then
  if [ "$RECONNECT" -eq 1 ]; then
    (
      sleep 2
      docker exec "$CONTAINER" /workspace/.devcontainer/sentinel/sentinel.sh reconnect 2>&1 | sed "s/^/    /" >&2 || true
    ) &
    RECONNECT_PID=$!
    trap 'kill "$RECONNECT_PID" 2>/dev/null || true' EXIT INT TERM
  fi
  STREAM_ARGS=(--container "$CONTAINER" stream --limit "$LIMIT_N")
  [ "$VERBOSE" -eq 1 ] && STREAM_ARGS+=(--verbose)
  [ "$NO_FOLLOW" -eq 1 ] && STREAM_ARGS+=(--no-follow)
  [ "$FILTER_NAME" != "all" ] && STREAM_ARGS+=(--filter "$FILTER_NAME")
  exec python3 "$INSPECT_PY" "${STREAM_ARGS[@]}"
fi

# --- --record [seconds] mode (Glassgate decrypted L7 PCAP recorder) ----------
if [ "$MODE" = "record" ]; then
  mkdir -p "$PCAP_DIR"
  START_JSON="$(python3 "$INSPECT_PY" --container "$CONTAINER" pcap-start --label inspect)"
  FULL_PATH="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print(d.get("full_path") or "")' "$START_JSON")"
  FILE_NAME="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print(d.get("file") or "")' "$START_JSON")"
  if [ -z "$FULL_PATH" ]; then
    echo "Error: failed to start Glassgate PCAP recording: $START_JSON" >&2
    exit 1
  fi
  [ -z "$FILE_NAME" ] && FILE_NAME="$(basename "$FULL_PATH")"

  RECORD_STOPPED=0
  finish_record() {
    [ "$RECORD_STOPPED" -eq 1 ] && return 0
    RECORD_STOPPED=1
    local stop_json pkt_count byte_count stop_path host_out
    stop_json="$(python3 "$INSPECT_PY" --container "$CONTAINER" pcap-stop 2>/dev/null || echo '{}')"
    stop_path="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print(d.get("full_path") or "")' "$stop_json" 2>/dev/null || true)"
    [ -n "$stop_path" ] && FULL_PATH="$stop_path"
    pkt_count="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print(d.get("packet_count", 0))' "$stop_json" 2>/dev/null || echo 0)"
    byte_count="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print(d.get("bytes_written", 0))' "$stop_json" 2>/dev/null || echo 0)"
    host_out="$PCAP_DIR/$FILE_NAME"
    if docker exec -u 0 "$CONTAINER" test -f "$FULL_PATH" 2>/dev/null; then
      docker exec -u 0 "$CONTAINER" cat "$FULL_PATH" > "$host_out"
      chmod 0600 "$host_out"
      echo "[+] Saved decrypted L7 PCAP: $host_out ($pkt_count packet(s), $byte_count byte(s))"
    else
      echo "Warning: recording stopped ($pkt_count packet(s), $byte_count byte(s)) but file not found at $FULL_PATH" >&2
    fi
  }
  trap finish_record EXIT INT TERM

  if [ "$RECONNECT" -eq 1 ]; then
    docker exec "$CONTAINER" /workspace/.devcontainer/sentinel/sentinel.sh reconnect 2>&1 | sed "s/^/    /" >&2 || true
  fi

  if [ -n "$RECORD_SECS" ]; then
    echo "[*] Recording decrypted L7 traffic via Glassgate for ${RECORD_SECS}s..." >&2
    sleep "$RECORD_SECS"
  else
    echo "[*] Recording decrypted L7 traffic via Glassgate ($FILE_NAME). Press Ctrl+C to stop..." >&2
    while true; do sleep 1; done
  fi
  finish_record
  trap - EXIT INT TERM
  exit 0
fi

# --- Default live mode: GUI Wireshark over decrypted L7 PCAP, or terminal ----
DUMPCAP_BIN="$(command -v dumpcap 2>/dev/null || echo /usr/bin/dumpcap)"
if command -v wireshark >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && [ -x "$DUMPCAP_BIN" ]; then
  START_JSON="$(python3 "$INSPECT_PY" --container "$CONTAINER" pcap-start --label live)"
  FULL_PATH="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print(d.get("full_path") or "")' "$START_JSON")"
  ALREADY_ACTIVE="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print("1" if d.get("already_active") else "0")' "$START_JSON")"
  if [ -n "$FULL_PATH" ]; then
    cleanup_live() {
      [ -n "${RECONNECT_PID:-}" ] && kill "$RECONNECT_PID" 2>/dev/null || true
      if [ "$ALREADY_ACTIVE" = "0" ]; then
        python3 "$INSPECT_PY" --container "$CONTAINER" pcap-stop >/dev/null 2>&1 || true
      fi
    }
    trap cleanup_live EXIT INT TERM
    if [ "$RECONNECT" -eq 1 ]; then
      (
        sleep 2
        docker exec "$CONTAINER" /workspace/.devcontainer/sentinel/sentinel.sh reconnect 2>&1 | sed "s/^/    /" >&2 || true
      ) &
      RECONNECT_PID=$!
    fi
    echo "[*] Streaming decrypted L7 PCAP from $CONTAINER into Wireshark (Ctrl+C to stop)..." >&2
    docker exec -u 0 "$CONTAINER" tail -c +1 -f "$FULL_PATH" 2>/dev/null | wireshark -k -i -
    exit $?
  fi
fi

# Fallback to live decrypted L7 terminal stream when GUI Wireshark isn't usable
REASON=""
if ! command -v wireshark >/dev/null 2>&1; then
  REASON="wireshark GUI is not installed"
elif [ -z "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
  REASON="no DISPLAY/WAYLAND_DISPLAY set"
elif [ ! -x "$DUMPCAP_BIN" ]; then
  REASON="dumpcap is not executable by $USER"
else
  REASON="decrypted PCAP stream unavailable"
fi
echo "[*] GUI Wireshark skipped ($REASON) — streaming live decrypted L7 flows in terminal:" >&2

if [ "$RECONNECT" -eq 1 ]; then
  (
    sleep 2
    docker exec "$CONTAINER" /workspace/.devcontainer/sentinel/sentinel.sh reconnect 2>&1 | sed "s/^/    /" >&2 || true
  ) &
  RECONNECT_PID=$!
  trap 'kill "$RECONNECT_PID" 2>/dev/null || true' EXIT INT TERM
fi

STREAM_ARGS=(--container "$CONTAINER" stream --limit "$LIMIT_N")
[ "$VERBOSE" -eq 1 ] && STREAM_ARGS+=(--verbose)
[ "$NO_FOLLOW" -eq 1 ] && STREAM_ARGS+=(--no-follow)
[ "$FILTER_NAME" != "all" ] && STREAM_ARGS+=(--filter "$FILTER_NAME")
exec python3 "$INSPECT_PY" "${STREAM_ARGS[@]}"
