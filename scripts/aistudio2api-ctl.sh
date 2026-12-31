#!/bin/bash
# Control script for the AIStudio2API "AI Gateway" + WebUI, which converts
# Google AI Studio Playground and Build sessions into OpenAI, Anthropic, and
# Gemini compatible API endpoints.
#
# Runs INSIDE the devcontainer (it's on the writable /workspace bind mount).
# Called on every container start by startup.d/28-aistudio2api.sh, and by hand
# via `devc aistudio2api <cmd>`. Everything here is idempotent - safe to re-run.
#
# Same shape as cliproxy-ctl.sh and omniroute-ctl.sh:
#   - One state dir on a named volume (~/.aistudio2api)
#   - One scratchpad folder for logs + backups (/scratchpad/aistudio2api)
#   - A 60s background sync loop that doubles as an auto-healing watchdog
#   - WAL-safe SQLite backups for runtime databases (prompts, requests, states)
#   - Published host-loopback-only on :2048
set -uo pipefail

STATE_DIR="${AISTUDIO2API_STATE_DIR:-$HOME/.aistudio2api}"
ENV_FILE="$STATE_DIR/.env"
AUTH_DIR="$STATE_DIR/auth"
RUNTIME_DIR="$STATE_DIR/runtime"

LOG_DIR="${AISTUDIO2API_LOG_DIR:-/shared/logs}"
PID_FILE="$LOG_DIR/aistudio2api.pid"
LOG_FILE="$LOG_DIR/aistudio2api.log"
SYNC_PID_FILE="$LOG_DIR/aistudio2api-sync.pid"
HEAL_LOG="$LOG_DIR/aistudio2api-heal.log"

SCRATCH_DIR="${AISTUDIO2API_SCRATCH_DIR:-/scratchpad/aistudio2api}"
BACKUP_DIR="$SCRATCH_DIR/backup"
GW_LOG_DIR="$SCRATCH_DIR/logs"

PORT="${AISTUDIO2API_PORT:-2048}"
HOST_PORT="${AISTUDIO2API_HOST_PORT:-$PORT}"
PREVIEW_PORT="${AISTUDIO2API_PREVIEW_PORT:-2050}"

UI_URL_HOST="http://127.0.0.1:${HOST_PORT}"
PREVIEW_URL_HOST="http://127.0.0.1:${PREVIEW_PORT}"
API_BASE_HOST="http://127.0.0.1:${HOST_PORT}"
API_BASE_LOCAL="http://127.0.0.1:${PORT}"

SYNC_INTERVAL="${AISTUDIO2API_SYNC_INTERVAL:-60}"
HEAL="${AISTUDIO2API_HEAL:-1}"
HEAL_MAX="${AISTUDIO2API_HEAL_MAX:-5}"
HEAL_STABLE="${AISTUDIO2API_HEAL_STABLE:-10}"

BIN_INSTALL="$HOME/.local/bin/aistudio2api"
BIN="$(command -v aistudio2api 2>/dev/null || true)"
[ -n "$BIN" ] || BIN="$BIN_INSTALL"

REPO="Mag1cFall/AIStudio2API"
NEW_KEY=0

info()  { echo "[aistudio2api] $*"; }
warn()  { echo "[aistudio2api] WARN: $*" >&2; }
err()   { echo "[aistudio2api] ERROR: $*" >&2; }

gen_key() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32
  else
    tr -dc 'a-f0-9' </dev/urandom | head -c 64
  fi
}

gen_password() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -base64 24 | tr -dc 'A-Za-z0-9' | head -c 24
  else
    tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24
  fi
}

ensure_dirs() {
  mkdir -p "$STATE_DIR" "$AUTH_DIR" "$RUNTIME_DIR" "$LOG_DIR" "$SCRATCH_DIR" "$BACKUP_DIR" "$GW_LOG_DIR"
  rotate_log_if_large "$LOG_FILE" "${AISTUDIO2API_LOG_MAX_BYTES:-20971520}"
}

rotate_log_if_large() {
  local file="$1" max_bytes="${2:-20971520}" sz
  [ -f "$file" ] || return 0
  sz="$(stat -c %s "$file" 2>/dev/null || echo 0)"
  if [ "${sz:-0}" -gt "$max_bytes" ]; then
    cp -f "$file" "${file}.1" 2>/dev/null || true
    chmod 600 "${file}.1" 2>/dev/null || true
    : > "$file" 2>/dev/null || true
    chmod 600 "$file" 2>/dev/null || true
  fi
}

latest_tag() {
  curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null \
    | jq -r '.tag_name' 2>/dev/null
}

bin_version() {
  local v=""
  if [ -x "$BIN" ]; then
    v="$(strings "$BIN" 2>/dev/null | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+' | head -1)"
  fi
  echo "${v:-unknown}"
}

install_version() {
  local target_tag="${1:-}" arch tag ver tmp found url
  case "$(dpkg --print-architecture)" in
    amd64) arch="linux-amd64" ;;
    arm64) arch="linux-arm64" ;;
    *) err "unsupported architecture: $(dpkg --print-architecture)"; return 1 ;;
  esac

  local api meta sha
  tag="$target_tag"
  if [ -z "$tag" ]; then
    api="https://api.github.com/repos/$REPO/releases/latest"
  else
    [[ "$tag" == v* ]] || tag="v$tag"
    api="https://api.github.com/repos/$REPO/releases/tags/${tag}"
  fi
  meta="$(curl -fsSL -H 'Accept: application/vnd.github+json' "$api" 2>/dev/null)" || {
    err "could not fetch release metadata from GitHub ($api)"
    return 1
  }
  read -r tag url sha < <(python3 -c '
import json, sys
d = json.load(sys.stdin)
arch = sys.argv[1]
tag = d.get("tag_name") or ""
if tag and not tag.startswith("v"):
    tag = "v" + tag
name = f"aistudio2api-{tag}-{arch}.tar.gz"
for a in d.get("assets", []):
    if a.get("name") == name:
        dig = (a.get("digest") or "").removeprefix("sha256:")
        print(tag, a.get("browser_download_url") or "", dig)
        sys.exit(0)
sys.exit(1)
' "$arch" <<<"$meta") || {
    err "could not locate release asset for $arch in GitHub metadata"
    return 1
  }
  if [[ -z "$url" || ! "$sha" =~ ^[0-9a-f]{64}$ ]]; then
    err "release $tag asset lacks a valid sha256 digest (refusing unverified download)"
    return 1
  fi
  ver="${tag#v}"

  tmp="$(mktemp -d)"
  info "downloading $url ..."
  if ! curl -fsSL "$url" -o "$tmp/release.tar.gz"; then
    err "download failed: $url"
    rm -rf "$tmp"
    return 1
  fi
  if ! echo "${sha}  $tmp/release.tar.gz" | sha256sum -c -; then
    err "SHA-256 verification failed for $url"
    rm -rf "$tmp"
    return 1
  fi
  if ! tar -xzf "$tmp/release.tar.gz" -C "$tmp"; then
    err "extract failed: $url"
    rm -rf "$tmp"
    return 1
  fi

  found="$(find "$tmp" -maxdepth 2 -type f -name aistudio2api | head -1)"
  if [ -z "$found" ]; then
    err "no aistudio2api binary found inside release archive"
    rm -rf "$tmp"
    return 1
  fi

  mkdir -p "$(dirname "$BIN_INSTALL")"
  install -m 0755 "$found" "$BIN_INSTALL"
  rm -rf "$tmp"
  BIN="$BIN_INSTALL"
  echo "$tag"
}

ensure_binary() {
  if [ -x "$BIN" ]; then
    return 0
  fi
  info "binary not found at $BIN - installing latest release..."
  install_version >/dev/null || return 1
}

do_backup() {
  ensure_dirs
  # 1. Back up .env
  if [ -f "$ENV_FILE" ]; then
    cp -f "$ENV_FILE" "$BACKUP_DIR/.env"
    chmod 600 "$BACKUP_DIR/.env" 2>/dev/null || true
  fi
  # 2. Back up auth directory (account status, tokens, leases)
  if [ -d "$AUTH_DIR" ]; then
    mkdir -p "$BACKUP_DIR/auth"
    cp -a "$AUTH_DIR/." "$BACKUP_DIR/auth/" 2>/dev/null || true
  fi
  # 3. Back up admin-sessions.json
  if [ -f "$RUNTIME_DIR/admin-sessions.json" ]; then
    mkdir -p "$BACKUP_DIR/runtime"
    cp -f "$RUNTIME_DIR/admin-sessions.json" "$BACKUP_DIR/runtime/admin-sessions.json" 2>/dev/null || true
  fi
  # 4. Back up SQLite databases safely (WAL-safe backup via sqlite3 if available)
  if [ -d "$RUNTIME_DIR" ]; then
    mkdir -p "$BACKUP_DIR/runtime"
    for db in "$RUNTIME_DIR"/*.db; do
      [ -f "$db" ] || continue
      local db_name
      db_name="$(basename "$db")"
      if command -v sqlite3 >/dev/null 2>&1; then
        sqlite3 "$db" ".backup '$BACKUP_DIR/runtime/$db_name'" 2>/dev/null || cp -f "$db" "$BACKUP_DIR/runtime/$db_name"
      else
        cp -f "$db" "$BACKUP_DIR/runtime/$db_name"
      fi
    done
  fi
}

do_restore() {
  # Restore from the container scratchpad auto-backup. Host-side seeding
  # from secrets/ is handled by scripts/restore-secrets.sh --seed.
  local env_src="" auth_src=""
  if [ -f "$BACKUP_DIR/.env" ]; then
    env_src="$BACKUP_DIR/.env"
  fi
  if [ -d "$BACKUP_DIR/auth" ] && [ -n "$(ls -A "$BACKUP_DIR/auth" 2>/dev/null)" ]; then
    auth_src="$BACKUP_DIR/auth"
  fi
  if [ -z "$env_src" ] && [ -z "$auth_src" ]; then
    return 1
  fi
  ensure_dirs
  if [ -n "$env_src" ]; then
    cp -f "$env_src" "$ENV_FILE"
    chmod 600 "$ENV_FILE" 2>/dev/null || true
  fi
  if [ -n "$auth_src" ]; then
    mkdir -p "$AUTH_DIR"
    cp -a "$auth_src/." "$AUTH_DIR/" 2>/dev/null || true
  fi
  if [ -d "$BACKUP_DIR/runtime" ]; then
    mkdir -p "$RUNTIME_DIR"
    cp -a "$BACKUP_DIR/runtime/." "$RUNTIME_DIR/" 2>/dev/null || true
  fi
  return 0
}

ensure_config() {
  ensure_dirs
  if [ ! -f "$ENV_FILE" ]; then
    do_restore >/dev/null 2>&1 || true
  fi

  if [ ! -f "$ENV_FILE" ]; then
    local pkey akey
    pkey="$(gen_key)"
    akey="$(gen_password)"
    NEW_KEY=1
    cat << EOF > "$ENV_FILE"
PROXY_API_KEY=$pkey
ADMIN_AUTH_ENABLED=true
ADMIN_PASSWORD=$akey
WAA_BACKEND=spidermonkey
LISTEN_ADDR=0.0.0.0:$PORT
PREVIEW_LISTEN_ADDR=[::]:2050
EOF
    chmod 600 "$ENV_FILE"
    info "seeded fresh config at $ENV_FILE"
  fi

  # Ensure LISTEN_ADDR and PREVIEW_LISTEN_ADDR are bound to 0.0.0.0
  if ! grep -q "^LISTEN_ADDR=" "$ENV_FILE"; then
    echo "LISTEN_ADDR=0.0.0.0:$PORT" >> "$ENV_FILE"
  else
    sed -i "s|^LISTEN_ADDR=.*|LISTEN_ADDR=0.0.0.0:$PORT|" "$ENV_FILE"
  fi
  if ! grep -q "^PREVIEW_LISTEN_ADDR=" "$ENV_FILE"; then
    echo "PREVIEW_LISTEN_ADDR=[::]:2050" >> "$ENV_FILE"
  else
    sed -i "s|^PREVIEW_LISTEN_ADDR=.*|PREVIEW_LISTEN_ADDR=[::]:2050|" "$ENV_FILE"
  fi

  do_backup >/dev/null 2>&1 || true
}

sync_running() {
  local pid
  [ -f "$SYNC_PID_FILE" ] || return 1
  pid="$(cat "$SYNC_PID_FILE" 2>/dev/null)"
  [ -n "$pid" ] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  grep -qa -- "__sync-loop" "/proc/$pid/cmdline" 2>/dev/null
}

start_sync() {
  case "$SYNC_INTERVAL" in ''|*[!0-9]*) return 0 ;; esac
  [ "$SYNC_INTERVAL" -gt 0 ] || return 0
  sync_running && return 0
  ensure_dirs
  if command -v setsid >/dev/null 2>&1; then
    setsid "$0" __sync-loop >/dev/null 2>&1 &
  else
    nohup "$0" __sync-loop >/dev/null 2>&1 &
  fi
}

stop_sync() {
  if sync_running; then
    kill "$(cat "$SYNC_PID_FILE" 2>/dev/null)" 2>/dev/null || true
  fi
  rm -f "$SYNC_PID_FILE"
}

heal_log() {
  printf '[%s] %s\n' "$(date -Is 2>/dev/null || date)" "$*" >> "$HEAL_LOG" 2>/dev/null || true
}

# Wait up to SYNC_INTERVAL seconds while watching $RUNTIME_DIR for newly
# downloaded/updated Camoufox runtimes so distribution/policies.json is written
# immediately (preventing SEC_ERROR_UNKNOWN_ISSUER against Glassgate's CA when
# Camoufox is downloaded at runtime and launched right away).
wait_runtime_or_sleep() {
  local secs="${1:-60}"
  if ! command -v python3 >/dev/null 2>&1; then
    sleep "$secs"
    return 0
  fi
  exec python3 - "$RUNTIME_DIR" "$secs" <<'PY' 2>/dev/null || exec sleep "$secs"
import ctypes, json, os, select, sys, time

runtime_dir = sys.argv[1]
timeout_s = max(1, int(sys.argv[2]))
camoufox_dir = os.path.join(runtime_dir, "camoufox")
pdir = os.path.join(camoufox_dir, "distribution")
pfile = os.path.join(pdir, "policies.json")

ca_candidates = [
    "/usr/local/share/ca-certificates/glasstap-ca.crt",
    "/usr/local/share/ca-certificates/glasstap-host-ca.crt",
    "/usr/local/share/ca-certificates/glassgate-ca.crt",
    "/usr/local/share/ca-certificates/glassgate-host-ca.crt",
    "/usr/local/share/ca-certificates/egress-sentinel-ca.crt",
    "/usr/local/share/ca-certificates/egress-sentinel-host-ca.crt",
]

def sync_policies():
    if not os.path.isdir(camoufox_dir):
        return
    certs = [c for c in ca_candidates if os.path.isfile(c)] or ca_candidates
    data = {}
    if os.path.isfile(pfile):
        try:
            with open(pfile, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
    policies = data.setdefault("policies", {})
    want = {"ImportEnterpriseRoots": True, "Install": certs}
    if policies.get("Certificates") != want:
        os.makedirs(pdir, exist_ok=True)
        policies["Certificates"] = want
        with open(pfile, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")

sync_policies()

fd = -1
try:
    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    fd = libc.inotify_init1(0o0004000 | 0o2000000)  # IN_NONBLOCK | IN_CLOEXEC
    if fd >= 0:
        # IN_CREATE (0x100) | IN_MOVED_TO (0x80) | IN_DELETE (0x200)
        wd = libc.inotify_add_watch(fd, os.fsencode(runtime_dir), 0x380)
        if wd < 0:
            os.close(fd)
            fd = -1
except Exception:
    if fd >= 0:
        os.close(fd)
    fd = -1

deadline = time.monotonic() + timeout_s
if fd >= 0:
    try:
        poll = select.poll()
        poll.register(fd, select.POLLIN)
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            events = poll.poll(int(rem * 1000))
            if not events:
                break
            try:
                os.read(fd, 4096)
            except BlockingIOError:
                pass
            sync_policies()
    finally:
        os.close(fd)
else:
    while time.monotonic() < deadline:
        time.sleep(min(1.0, max(0.1, deadline - time.monotonic())))
        sync_policies()
PY
}

cmd_sync_loop() {
  local restarts=0 stable=0 wait_pid=""
  ensure_dirs
  ensure_camoufox_policies
  echo $$ > "$SYNC_PID_FILE"
  trap '[ -n "${wait_pid:-}" ] && kill "$wait_pid" 2>/dev/null || true; rm -f "$SYNC_PID_FILE"' EXIT
  trap 'exit 0' TERM INT
  while true; do
    wait_runtime_or_sleep "$SYNC_INTERVAL" &
    wait_pid=$!
    wait "$wait_pid" 2>/dev/null || true
    wait_pid=""
    ensure_camoufox_policies
    fix_runtime_exec_bits
    rotate_log_if_large "$LOG_FILE" "${AISTUDIO2API_LOG_MAX_BYTES:-20971520}"
    do_backup >/dev/null 2>&1 || true
    [ "$HEAL" = "1" ] || continue
    if is_running; then
      stable=$((stable + 1))
      if [ "$stable" -ge "$HEAL_STABLE" ] && [ "$restarts" -gt 0 ]; then
        heal_log "stable for $stable checks - restart budget reset"
        restarts=0
      fi
      continue
    fi
    stable=0
    if [ "$restarts" -ge "$HEAL_MAX" ]; then
      continue
    fi
    restarts=$((restarts + 1))
    heal_log "gateway is down - restarting (attempt $restarts/$HEAL_MAX)"
    if do_launch >>"$HEAL_LOG" 2>&1; then
      heal_log "restarted, pid $(cat "$PID_FILE" 2>/dev/null)"
    elif [ "$restarts" -ge "$HEAL_MAX" ]; then
      heal_log "gave up after $HEAL_MAX attempts - see $LOG_FILE, then run 'devc aistudio2api start'"
    fi
  done
}

is_running() {
  if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  pgrep -f "aistudio2api.*-listen" >/dev/null 2>&1
}

ensure_camoufox_policies() {
  local pdir="$RUNTIME_DIR/camoufox/distribution"
  local pfile="$pdir/policies.json"
  [ -d "$RUNTIME_DIR/camoufox" ] || return 0
  mkdir -p "$pdir"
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
certs = [c for c in ca_candidates if os.path.isfile(c)] or ca_candidates

data = {}
if os.path.isfile(pfile):
    try:
        with open(pfile, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}

policies = data.setdefault("policies", {})
want = {"ImportEnterpriseRoots": True, "Install": certs}
if policies.get("Certificates") != want:
    policies["Certificates"] = want
    with open(pfile, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
PY
}

# Self-heal for the camoufox "fork/exec ... permission denied" regression:
# any ELF binary under the runtime dir must be owner-executable, regardless
# of size (the main camoufox/camoufox-bin binaries are only ~580 KB, below
# a 1M cutoff). Older secrets restores stripped the x bit (see _secret_paths.sh
# - runtime/ is no longer carried in secrets/), so re-assert it on every launch.
fix_runtime_exec_bits() {
  [ -d "$RUNTIME_DIR" ] || return 0
  local f fixed=0 magic
  while IFS= read -r -d '' f; do
    magic="$(head -c 4 "$f" 2>/dev/null | od -An -tx1 | tr -d ' \n')"
    if [ "$magic" = "7f454c46" ] && [ ! -x "$f" ]; then
      chmod u+x "$f" 2>/dev/null && fixed=$((fixed + 1))
    fi
  done < <(find "$RUNTIME_DIR" -type f -size +8k -print0 2>/dev/null)
  [ "$fixed" -gt 0 ] && info "restored exec bit on $fixed runtime binar(y/ies) under $RUNTIME_DIR"
  return 0
}

do_launch() {
  ensure_binary || return 1
  ensure_dirs
  ensure_camoufox_policies
  fix_runtime_exec_bits
  export DISPLAY="${DISPLAY:-:99}"
  ( cd "$STATE_DIR" && exec nohup "$BIN" -open-ui=false -listen "0.0.0.0:$PORT" >>"$LOG_FILE" 2>&1 ) &
  echo $! > "$PID_FILE"
  sleep 1
  if is_running; then
    info "started (pid $(cat "$PID_FILE" 2>/dev/null)) on :$PORT"
    # Auto-start generation service so /v1/chat/completions is immediately ready
    sleep 1
    local session_file="$RUNTIME_DIR/admin-sessions.json"
    local token=""
    [ -f "$session_file" ] && token="$(grep -o '"token":"[^"]*"' "$session_file" | head -1 | cut -d'"' -f4)"
    if [ -n "$token" ]; then
      curl -s -X POST -H "Cookie: aistudio_admin=$token" "http://127.0.0.1:$PORT/api/control/start" >/dev/null 2>&1 || true
    else
      curl -s -X POST "http://127.0.0.1:$PORT/api/control/start" >/dev/null 2>&1 || true
    fi
    start_sync
  else
    warn "gateway exited immediately - see $LOG_FILE"
    return 1
  fi
}

do_stop() {
  do_backup >/dev/null 2>&1 || true
  stop_sync
  local pid=""
  [ -f "$PID_FILE" ] && pid="$(cat "$PID_FILE" 2>/dev/null)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
  fi
  pkill -f "aistudio2api.*-listen" 2>/dev/null || true
  rm -f "$PID_FILE"
}

print_banner() {
  local pkey="?" apass="?"
  if [ -f "$ENV_FILE" ]; then
    pkey="$(grep -E '^PROXY_API_KEY=' "$ENV_FILE" | cut -d= -f2-)"
    apass="$(grep -E '^ADMIN_PASSWORD=' "$ENV_FILE" | cut -d= -f2-)"
  fi
  local accounts=0
  if [ -d "$AUTH_DIR" ]; then
    accounts=$(find "$AUTH_DIR" -mindepth 1 -maxdepth 1 -type d ! -name '.*' 2>/dev/null | wc -l)
  fi
  info "AIStudio2API Gateway on :$PORT (host :$HOST_PORT) - Google AI Studio to OpenAI/Anthropic/Gemini API."
  info "Management UI (host browser): $UI_URL_HOST"
  info "Preview UI (artifacts)      : $PREVIEW_URL_HOST"
  info "API base - from host        : $API_BASE_HOST/v1"
  info "API base - in the container : $API_BASE_LOCAL/v1   (from host: $API_BASE_HOST/v1, point agents here)"
  info "Admin password (WebUI)      : $apass"
  info "Client API key (LLM calls)  : $pkey"
  info "Accounts configured         : $accounts"
  info "Config backup               : $BACKUP_DIR   (survives rebuild)"
  info "  In the WebUI login with the Admin password. LLM clients send the client API"
  info "  key as their bearer token (e.g. OpenAI base_url=$API_BASE_HOST/v1)."
}

cmd_start() {
  ensure_config || return 1
  if is_running; then
    if [ "$NEW_KEY" = "1" ]; then
      info "new credentials - restarting to adopt them"
      do_stop
      do_launch || return 1
    else
      ensure_camoufox_policies
      fix_runtime_exec_bits
      info "already running (pid $(cat "$PID_FILE" 2>/dev/null))"
      start_sync
    fi
  else
    do_launch || return 1
  fi
  print_banner
}

cmd_stop() {
  if is_running; then
    info "stopping gateway..."
    do_stop
    info "stopped"
  else
    info "not running"
    stop_sync
  fi
}

cmd_restart() {
  info "restarting gateway..."
  do_stop
  ensure_config || return 1
  do_launch || return 1
  print_banner
}

cmd_status() {
  local pid=""
  if is_running; then
    [ -f "$PID_FILE" ] && pid="$(cat "$PID_FILE" 2>/dev/null)"
    info "running (pid ${pid:-?}) on :$PORT"
  else
    info "stopped"
  fi
  local ver
  ver="$(bin_version)"
  info "version  : $ver"
  info "state dir: $STATE_DIR"
  info "config   : $ENV_FILE"
  info "log      : $LOG_FILE"
  local accounts=0
  if [ -d "$AUTH_DIR" ]; then
    accounts=$(find "$AUTH_DIR" -mindepth 1 -maxdepth 1 -type d ! -name '.*' 2>/dev/null | wc -l)
  fi
  info "accounts : $accounts account(s)"
  info "backup   : $BACKUP_DIR$(sync_running && echo ' [auto-sync + watchdog running]')"
  [ -s "$HEAL_LOG" ] && info "last heal: $(tail -1 "$HEAL_LOG")"
  info "UI (host): $UI_URL_HOST"
  info "Preview  : $PREVIEW_URL_HOST (isolated sandbox for rendered artifacts)"
  info "API base : $API_BASE_HOST/v1 (host) / $API_BASE_LOCAL/v1 (in-container)"
  local pkey="" apass=""
  if [ -f "$ENV_FILE" ]; then
    pkey="$(grep -E '^PROXY_API_KEY=' "$ENV_FILE" | cut -d= -f2-)"
    apass="$(grep -E '^ADMIN_PASSWORD=' "$ENV_FILE" | cut -d= -f2-)"
  fi
  info "admin pw : ${apass:-?}"
  info "api key  : ${pkey:-?}"
}

cmd_key() {
  if [ -f "$ENV_FILE" ]; then
    grep -E '^PROXY_API_KEY=' "$ENV_FILE" | cut -d= -f2-
  else
    err "no config found at $ENV_FILE - run 'start' first"
    return 1
  fi
}

cmd_password() {
  if [ -f "$ENV_FILE" ]; then
    grep -E '^ADMIN_PASSWORD=' "$ENV_FILE" | cut -d= -f2-
  else
    err "no config found at $ENV_FILE - run 'start' first"
    return 1
  fi
}

cmd_url() {
  echo "$UI_URL_HOST"
}

cmd_rotate() {
  local pkey akey
  pkey="$(gen_key)"
  akey="$(gen_password)"
  ensure_dirs
  if [ -f "$ENV_FILE" ]; then
    sed -i "s|^PROXY_API_KEY=.*|PROXY_API_KEY=$pkey|" "$ENV_FILE"
    sed -i "s|^ADMIN_PASSWORD=.*|ADMIN_PASSWORD=$akey|" "$ENV_FILE"
  else
    ensure_config
  fi
  info "rotated PROXY_API_KEY and ADMIN_PASSWORD"
  do_backup >/dev/null 2>&1 || true
  if is_running; then
    info "restarting to adopt rotated credentials"
    do_stop
    do_launch || return 1
  fi
  print_banner
}

cmd_update() {
  local current target ver
  current="$(bin_version)"
  target="${1:-}"
  info "checking for releases (installed: $current)..."
  ver="$(install_version "$target")" || return 1
  info "installed $ver"
  if is_running; then
    info "restarting to adopt the new binary..."
    do_stop
    do_launch || return 1
    print_banner
  fi
}

cmd_version() {
  local cur lat
  cur="$(bin_version)"
  lat="$(latest_tag)"
  info "installed: $cur"
  info "latest   : ${lat:-unknown}"
}

cmd_backup() {
  ensure_config || return 1
  do_backup
  info "backed up state to $BACKUP_DIR"
  ls -la "$BACKUP_DIR" 2>/dev/null | sed 's/^/[aistudio2api]   /'
}

cmd_restore() {
  info "restoring from $BACKUP_DIR / secrets..."
  local was_running=0
  if is_running; then
    was_running=1
    do_stop
  fi
  if ! do_restore; then
    err "restore failed: no backup found in $BACKUP_DIR (run gcage restore-secrets on the host)"
    [ "$was_running" = "1" ] && do_launch
    return 1
  fi
  info "restored successfully"
  if [ "$was_running" = "1" ]; then
    do_launch || return 1
    print_banner
  fi
}

cmd_accounts() {
  if [ ! -d "$AUTH_DIR" ]; then
    info "no accounts directory found at $AUTH_DIR"
    return 0
  fi
  info "Configured accounts in $AUTH_DIR:"
  local found=0
  for d in "$AUTH_DIR"/*; do
    [ -d "$d" ] || continue
    local name
    name="$(basename "$d")"
    [[ "$name" == .* ]] && continue
    echo "  - $name"
    found=1
  done
  if [ "$found" -eq 0 ]; then
    echo "  (none yet - import via WebUI or 'aistudio2api setup')"
  fi
}

cmd_refresh() {
  local target_account="${1:-}"
  ensure_dirs
  local token=""
  local session_file="$RUNTIME_DIR/admin-sessions.json"
  if [ -f "$session_file" ]; then
    token="$(grep -o '"token":"[^"]*"' "$session_file" | head -1 | cut -d'"' -f4)"
  fi

  local accounts=()
  if [ -n "$target_account" ]; then
    accounts=("$target_account")
  else
    for d in "$AUTH_DIR"/*; do
      [ -d "$d" ] || continue
      local name
      name="$(basename "$d")"
      [[ "$name" == .* ]] && continue
      accounts+=("$name")
    done
  fi

  if [ ${#accounts[@]} -eq 0 ]; then
    info "no accounts found to refresh"
    return 0
  fi

  for acct in "${accounts[@]}"; do
    info "refreshing model catalog for account $acct..."
    local res
    if [ -n "$token" ]; then
      res="$(curl -s -X POST -H "Cookie: aistudio_admin=$token" "http://127.0.0.1:$PORT/api/accounts/$acct/refresh")"
    else
      res="$(curl -s -X POST "http://127.0.0.1:$PORT/api/accounts/$acct/refresh")"
    fi
    local m_count
    m_count="$(echo "$res" | grep -o '"models":[0-9]*' | cut -d: -f2)"
    local tier
    tier="$(echo "$res" | grep -o '"tier":"[^"]*"' | head -1 | cut -d'"' -f4)"
    if [ -n "$m_count" ]; then
      info "refreshed $acct: tier=${tier:-unknown}, models=$m_count"
    else
      info "result: $res"
    fi
  done
}

cmd_logs() {
  local sub="${1:-tail}"
  case "$sub" in
    tail)
      [ -f "$LOG_FILE" ] || { info "no log file at $LOG_FILE yet"; return 0; }
      tail -f -n 50 "$LOG_FILE"
      ;;
    last|dump)
      [ -f "$LOG_FILE" ] || { info "no log file at $LOG_FILE yet"; return 0; }
      cat "$LOG_FILE"
      ;;
    clean)
      rm -f "$LOG_FILE"
      info "cleared $LOG_FILE"
      ;;
    *)
      err "unknown logs subcommand: $sub (tail|last|clean)"
      return 1
      ;;
  esac
}

case "${1:-}" in
  start)        cmd_start ;;
  stop)         cmd_stop ;;
  restart)      cmd_restart ;;
  status)       cmd_status ;;
  key|apikey)   cmd_key ;;
  pw|password)  cmd_password ;;
  url)          cmd_url ;;
  rotate)       cmd_rotate ;;
  update)       shift; cmd_update "$@" ;;
  version)      cmd_version ;;
  backup)       cmd_backup ;;
  restore)      cmd_restore ;;
  accounts)     cmd_accounts ;;
  refresh)      shift; cmd_refresh "$@" ;;
  logs)         shift; cmd_logs "$@" ;;
  __sync-loop)  cmd_sync_loop ;;
  "")           cmd_start ;;
  *)
    err "unknown command: $1"
    echo "Usage: aistudio2api-ctl.sh <start|stop|restart|status|key|password|url|rotate|update|version|backup|restore|accounts|refresh|logs>"
    exit 1
    ;;
esac
