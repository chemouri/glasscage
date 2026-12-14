#!/bin/bash
# Control script for the OmniRoute "AI Gateway" + its dashboard, which the
# gateway serves itself at :20128.
#
# Runs INSIDE the devcontainer (it's on the writable /workspace bind mount).
# Called on every container start by startup.d/25-omniroute.sh, and by hand via
# `devc omniroute <cmd>`. Everything here is idempotent - safe to re-run.
#
# Same shape as cliproxy-ctl.sh, and deliberately so: one state dir on a named
# volume, a scratchpad folder for logs + a config backup the host can see, a
# 60s sync loop that doubles as a watchdog. The differences all come from
# OmniRoute being a Node app that keeps its state in SQLite rather than a Go
# binary with a YAML file:
#
#   * secrets live in $STATE_DIR/.env, and STORAGE_ENCRYPTION_KEY in there is
#     load-bearing - lose it and storage.sqlite is undecryptable. It must be
#     written BEFORE the first boot creates the database, because OmniRoute
#     refuses to generate one once the database exists.
#   * the database is copied with `sqlite3 ".backup"`, not cp: it runs in WAL
#     mode and a plain copy of a live WAL database can be torn.
#   * `omniroute serve` already supervises its own child process, so the
#     watchdog here only has to notice the wrapper dying.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE_DIR="${OMNIROUTE_STATE_DIR:-$HOME/.omniroute}"
export DATA_DIR="$STATE_DIR"      # what OmniRoute itself reads; also picks up .env
ENV_FILE="$STATE_DIR/.env"
DB="$STATE_DIR/storage.sqlite"
PW_FILE="$STATE_DIR/.dashboard-password"  # dashboard login (INITIAL_PASSWORD)
API_KEY_FILE="$STATE_DIR/.api-key"        # client key for the LLM APIs
LOG_DIR="${OMNIROUTE_LOG_DIR:-/shared/logs}"
PID_FILE="$LOG_DIR/omniroute.pid"
LOG_FILE="$LOG_DIR/omniroute.log"
SERVER_PID_FILE="$STATE_DIR/server/.pid"  # written by `omniroute serve` itself

# Everything we want to (a) see from the host and (b) keep across a rebuild
# lives under one scratchpad folder - /scratchpad is a bind mount of the repo's
# scratchpad/, not a volume:
#
#   $SCRATCH_DIR/logs/    the application log (APP_LOG_FILE_PATH points here)
#   $SCRATCH_DIR/backup/  .env, the two credentials and storage.sqlite
SCRATCH_DIR="${OMNIROUTE_SCRATCH_DIR:-/scratchpad/omniroute}"
BACKUP_DIR="$SCRATCH_DIR/backup"
GW_LOG_DIR="$SCRATCH_DIR/logs"
APP_LOG="$GW_LOG_DIR/app.log"

# What it takes to rebuild the gateway's identity. storage.sqlite is handled
# separately (see do_backup) because it needs a WAL-safe copy.
# config.json is where `omniroute connect` stores the admin-scoped CLI token
# (see ensure_context) - without it a restored container has to re-connect.
BACKUP_FILES=(".env" ".dashboard-password" ".api-key" "config.json")

# Devin CLI Agentic Bridge. OmniRoute's devin-cli-agentic executor runs the
# `devin` child with HOME=$DEVIN_AGENTIC_HOME, and rejects the value (500,
# "must be an absolute path inside the bridge sandbox") unless it is absolute
# and either exactly "/home/bridge" or contains "/.sandbox/". We put the
# isolated home under the vscode home - it satisfies "/.sandbox/", so it needs
# no root, no chown and no rebuild - and symlink the real Devin login into it so
# the bridge shares one authenticated session (see ensure_devin_bridge). The env
# var itself is written to $ENV_FILE, which OmniRoute reads at process start.
DEVIN_BRIDGE_HOME="${DEVIN_AGENTIC_HOME:-$HOME/.sandbox/devin}"
DEVIN_REAL_CONFIG="$HOME/.config/devin"       # devin's real XDG_CONFIG_HOME/devin
DEVIN_REAL_DATA="$HOME/.local/share/devin"    # devin's real XDG_DATA_HOME/devin

# OmniRoute ships a hand-curated Devin model catalog (open-sse/.../devin/catalog.ts)
# that assertKnownDevinModel gates every dva/* request on. It drifts from the
# account's live catalog - missing models (e.g. swe-1-6-slow) are rejected 400
# before they ever reach Devin. We regenerate it from `devin models list` so the
# gateway accepts every model the CLI offers. Same shape as the kimi-web patch:
# an npm reinstall restores upstream's copy, so it is re-applied on start and
# after `omniroute update`. Bump the version when the generator changes so an
# already-synced install regenerates instead of being skipped by the fast path.
#
# OmniRoute runs its COMPILED Next.js build (dist/.build/next/server/chunks),
# not the open-sse/*.ts source, so the catalog lives inlined in the bundle as
# `["DEVIN_MODEL_CATALOG",0,[{id:"..",name:".."},...]]` - duplicated across a
# handful of chunk files. Its elements never contain a `]`, so the array body is
# the run of characters between that anchor and the first `]`, which is what we
# replace. Selection is by content (grep), because the chunk filenames are
# content hashes that change every release - same reason as the kimi patch.
DEVIN_BIN="${DEVIN_BIN:-devin}"
DEVIN_CATALOG_ANCHOR='"DEVIN_MODEL_CATALOG",0,['
DEVIN_CATALOG_PATCH_VERSION=2

# The dashboard writes settings, provider credentials and OAuth tokens straight
# into SQLite behind our back, and there's no hook to hang off, so poll. 0
# disables the loop.
SYNC_PID_FILE="$LOG_DIR/omniroute-sync.pid"
SYNC_INTERVAL="${OMNIROUTE_SYNC_INTERVAL:-60}"

# The same loop supervises the wrapper. `omniroute serve` restarts its own child
# on a crash (--max-restarts), so this only catches the wrapper itself dying.
# HEAL_MAX caps restarts so a genuinely broken install isn't relaunched every
# minute forever; the budget refills after HEAL_STABLE consecutive healthy ticks.
HEAL="${OMNIROUTE_HEAL:-1}"
HEAL_MAX="${OMNIROUTE_HEAL_MAX:-5}"
HEAL_STABLE=10
HEAL_LOG="$LOG_DIR/omniroute-heal.log"
MAX_RESTARTS="${OMNIROUTE_MAX_RESTARTS:-5}"   # passed to `omniroute serve`

# One port serves everything: the dashboard, the OpenAI-compatible API
# (/v1/...), the Anthropic-compatible one (/v1/messages) and the
# Gemini-compatible one (/v1beta/...). PORT is the in-container listen port;
# HOST_PORT is where it's published on the host (see appPort in
# devcontainer.json). HOST_PORT only affects the URLs we print.
PORT="${OMNIROUTE_PORT:-20128}"
HOST_PORT="${OMNIROUTE_HOST_PORT:-$PORT}"

UI_URL_HOST="http://127.0.0.1:${HOST_PORT}"          # open from host browser
API_BASE_HOST="http://127.0.0.1:${HOST_PORT}"        # host clients
API_BASE_LOCAL="http://127.0.0.1:${PORT}"            # in-container clients (agents)

# The ML stack behind the LLMLingua-2 compression engine. Installed by default
# (the image ships the full feature set); `ml-pack remove` strips it, and the
# OMNIROUTE_PRUNE_ML build arg does the same at build time. Measured at 619 MB
# of a 3.0 GB install.
#
# Names, not versions: the exact specs come from the installed package's own
# `optionalDependencies` (see ml_specs), so an upstream version bump reaches us
# without an edit here. onnxruntime-* are pulled in by @huggingface/transformers
# and are the bulk of the weight, so they have to be named for the removal.
ML_NAMES=("@atjsh/llmlingua-2" "@huggingface/transformers" "@tensorflow/tfjs")
ML_EXTRA_DIRS=("onnxruntime-node" "onnxruntime-web")
ML_PROBE="@atjsh/llmlingua-2"

NEW_SECRETS=0   # set to 1 by ensure_config when it generates a fresh .env

info()  { echo "[omniroute] $*"; }
warn()  { echo "[omniroute] WARN: $*" >&2; }
err()   { echo "[omniroute] ERROR: $*" >&2; }

BIN="$(command -v omniroute 2>/dev/null || true)"

# Where npm put the global package - needed by ml-pack and by the CLI-token
# helper. Cached because `npm root -g` costs ~200ms and the sync loop is chatty.
_pkg_dir=""
pkg_dir() {
  if [ -z "$_pkg_dir" ]; then
    _pkg_dir="$(npm root -g 2>/dev/null)/omniroute"
  fi
  echo "$_pkg_dir"
}

gen_hex() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32
  else
    python3 -c 'import secrets; print(secrets.token_hex(32))'
  fi
}

gen_b64() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -base64 48 | tr -d '\n'
  else
    python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
  fi
}

# Dashboard password. Kept URL/JSON-safe so it can be pasted and curl'd without
# quoting games.
gen_password() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 16
  else
    python3 -c 'import secrets; print(secrets.token_hex(16))'
  fi
}

ensure_dirs() {
  mkdir -p "$STATE_DIR" "$LOG_DIR" "$GW_LOG_DIR" "$BACKUP_DIR" 2>/dev/null || true
  # The backup holds every gateway secret in plaintext plus the credential
  # database, so keep the directory to ourselves.
  chmod 700 "$BACKUP_DIR" 2>/dev/null || true
}

# ---------------------------------------------------------------------------
# .env handling
# ---------------------------------------------------------------------------

# Set a KEY=value in $ENV_FILE, appending it if it isn't there. Anchored at
# column 0; a commented-out line is left alone and the real one appended, which
# is what OmniRoute's own parser (first non-# match wins per line) expects.
env_set() {
  local key="$1" val="$2"
  ensure_dirs
  touch "$ENV_FILE" 2>/dev/null || { err "cannot write $ENV_FILE"; return 1; }
  if grep -qE "^${key}=" "$ENV_FILE"; then
    sed -i -E "s|^${key}=.*|${key}=${val}|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$val" >> "$ENV_FILE"
  fi
  chmod 600 "$ENV_FILE" 2>/dev/null || true
}

env_get() {
  [ -f "$ENV_FILE" ] || return 1
  sed -nE "s|^$1=(.*)$|\\1|p" "$ENV_FILE" | tail -1
}

# ---------------------------------------------------------------------------
# Backup / restore
# ---------------------------------------------------------------------------

# WAL-safe snapshot of the database. `sqlite3 ".backup"` takes a consistent
# copy of a live database; `cp` does not, because the newest pages may still be
# in storage.sqlite-wal. Falls back to cp only when sqlite3 is missing, and says
# so, rather than silently producing a backup that won't open.
backup_db() {
  local dst="$BACKUP_DIR/storage.sqlite"
  [ -f "$DB" ] || return 1
  if command -v sqlite3 >/dev/null 2>&1; then
    sqlite3 "$DB" ".backup '$dst'" 2>/dev/null || return 1
  else
    warn "sqlite3 not installed - falling back to a plain copy, which can be torn"
    cp -p "$DB" "$dst" 2>/dev/null || return 1
  fi
  if [ -x "$DB" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
  return 0
}

# Copy the credential files + the database out to the scratchpad backup,
# skipping files that already match. Quiet by design: this runs on every start
# and on a timer.
do_backup() {
  ensure_dirs
  local f src dst copied=0
  for f in "${BACKUP_FILES[@]}"; do
    src="$STATE_DIR/$f"
    dst="$BACKUP_DIR/$f"
    [ -f "$src" ] || continue
    cmp -s "$src" "$dst" 2>/dev/null && continue
    cp -p "$src" "$dst" 2>/dev/null || continue
    if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
    copied=$((copied + 1))
  done

  # The database changes on essentially every request (usage rows, call logs),
  # so there's no point diffing it first - just re-snapshot when it exists.
  if [ -f "$DB" ] && backup_db; then
    copied=$((copied + 1))
  fi
  echo "$copied"
}

# Pull the backup back into the state dir. force=1 overwrites what's live;
# otherwise only files that are missing are filled in, which is what a fresh
# container (empty volume) needs.
do_restore() {
  local force="${1:-0}" f src dst restored=0
  mkdir -p "$STATE_DIR" 2>/dev/null || true
  for f in "${BACKUP_FILES[@]}"; do
    src="$BACKUP_DIR/$f"
    dst="$STATE_DIR/$f"
    [ -f "$src" ] || continue
    if [ -f "$dst" ] && [ "$force" != "1" ]; then continue; fi
    cp -p "$src" "$dst" 2>/dev/null || continue
    if [ -x "$src" ]; then chmod 700 "$dst" 2>/dev/null || true; else chmod 600 "$dst" 2>/dev/null || true; fi
    restored=$((restored + 1))
  done

  # Never drop a restored database on top of a live one unless explicitly told
  # to: the live copy is by definition newer, and overwriting it would lose
  # every provider added since the snapshot. Also clear any stale -wal/-shm,
  # which belong to the database we just replaced and would corrupt the new one.
  src="$BACKUP_DIR/storage.sqlite"
  if [ -f "$src" ] && { [ ! -f "$DB" ] || [ "$force" = "1" ]; }; then
    rm -f "$DB-wal" "$DB-shm" 2>/dev/null || true
    if cp -p "$src" "$DB" 2>/dev/null; then
      chmod 600 "$DB" 2>/dev/null || true
      restored=$((restored + 1))
    fi
  fi
  echo "$restored"
}

# ---------------------------------------------------------------------------
# First-run bootstrap
# ---------------------------------------------------------------------------

# Order matters here. The backup is restored FIRST so a fresh container adopts
# the previous identity before anything can mint a new one - otherwise we'd
# generate a new STORAGE_ENCRYPTION_KEY and then restore a database that key
# cannot decrypt.
ensure_config() {
  ensure_dirs
  local restored
  restored="$(do_restore 0)"
  [ "${restored:-0}" -gt 0 ] && info "restored $restored file(s) from $BACKUP_DIR"

  if [ ! -f "$ENV_FILE" ]; then
    if [ -f "$DB" ]; then
      # A database with no .env next to it: the encryption key is gone and the
      # credential columns can't be read. Generating a fresh key here would
      # make that permanent, so refuse and let a human decide.
      err "$DB exists but $ENV_FILE is missing - the STORAGE_ENCRYPTION_KEY that"
      err "decrypts it is gone. Restore .env from scratchpad/omniroute/backup/ or"
      err "secrets/omniroute/, or move $DB aside to start fresh."
      return 1
    fi
    local pw
    pw="$(gen_password)"
    info "first run - generating gateway secrets in $ENV_FILE"
    ( umask 077
    cat > "$ENV_FILE" <<EOF
# Generated by scripts/omniroute-ctl.sh on first run. Backed up to
# $BACKUP_DIR and to secrets/omniroute/ via \`devc backup-secrets\`.
#
# STORAGE_ENCRYPTION_KEY is load-bearing: storage.sqlite cannot be decrypted
# without it, and OmniRoute will not generate a replacement once the database
# exists. Keep this file with the database.

JWT_SECRET=$(gen_b64)
API_KEY_SECRET=$(gen_hex)
STORAGE_ENCRYPTION_KEY=$(gen_hex)
STORAGE_ENCRYPTION_KEY_VERSION=v1
INITIAL_PASSWORD=$pw

PORT=$PORT
NEXT_PUBLIC_BASE_URL=$UI_URL_HOST
BASE_URL=$API_BASE_LOCAL
# Served over plain http on the loopback publish, so the Secure cookie flag
# would stop the dashboard logging in at all.
AUTH_COOKIE_SECURE=false
# The published port is host-loopback only, but anything inside the container
# can also reach :$PORT - so make the LLM API require the client key.
REQUIRE_API_KEY=true

# Centralized logs: everything lands in the scratchpad bind mount, so it is
# visible from the host and survives \`devc destroy\`. OmniRoute rotates and
# prunes these itself.
APP_LOG_TO_FILE=true
APP_LOG_FILE_PATH=$APP_LOG
APP_LOG_FORMAT=json
APP_LOG_LEVEL=info
APP_LOG_MAX_FILE_SIZE=64M
APP_LOG_MAX_FILES=10
APP_LOG_RETENTION_DAYS=7

# Full prompt/reply capture, the equivalent of cliproxy's request-log. These
# rows live in the call_logs table inside storage.sqlite - read them with
# 'omniroute-ctl.sh logs calls' or in the dashboard. Bounded so they can't
# grow the database without limit.
ENABLE_REQUEST_LOGS=true
CALL_LOG_RETENTION_DAYS=7
CALL_LOGS_TABLE_MAX_ROWS=100000

# Streaming timeouts. A STREAM_READINESS_TIMEOUT_MS below the stock 80000 aborts
# slow-but-alive upstreams (upstream #12185); 120000 leaves reasoning models room.
STREAM_READINESS_TIMEOUT_MS=120000

# Time-to-first-byte bound on the direct (no-proxy) egress path. The stock 30000
# sits on the p99 of Claude traffic here, so roughly 10% of cc/ turns died as a
# self-inflicted 504 upstream_timeout - OmniRoute giving up, not the provider
# failing. Still bounded, so the dropped-pooled-socket retry (upstream #10214)
# it was added for keeps working.
OMNIROUTE_DIRECT_HEADERS_TIMEOUT_MS=180000

# Optimal Throughput Settings. HEALTHY_HEADROOM defaults to MAX_HEAVY anyway, so
# the pair allows up to 10 structurally heavy requests in flight.
OMNIROUTE_CHAT_MAX_HEAVY_IN_FLIGHT=5
OMNIROUTE_CHAT_ADMISSION_HEALTHY_HEADROOM=5

# A heavy lease is held for the whole SSE lifetime, so the stock 2s wait plus
# Retry-After: 1 turns agent bursts into a retry storm (upstream #12135).
OMNIROUTE_CHAT_ADMISSION_QUEUE_MS=15000

# 0 = off (stock). A positive value returns a terminal 413 before the compression
# pipeline runs, for every provider - not just xAI.
OMNIROUTE_CHAT_HARD_MAX_MESSAGES=0
EOF
    printf '%s\n' "$pw" > "$PW_FILE"
    ) || { err "could not write $ENV_FILE"; return 1; }
    chmod 600 "$ENV_FILE" "$PW_FILE"
    NEW_SECRETS=1
  fi

  # Reconcile the Devin CLI Agentic Bridge on every launch path, before do_launch
  # reads the env. Upserts DEVIN_AGENTIC_HOME into $ENV_FILE, so it reaches both
  # fresh installs and ones provisioned before this wiring existed.
  ensure_devin_bridge
  # Sync the Devin model catalog to the account's live one (fast no-op once done).
  ensure_devin_catalog

  # Migrate any legacy localhost URLs to 127.0.0.1 for browser and IPv6 compatibility
  if [ -f "$ENV_FILE" ] && grep -q "localhost" "$ENV_FILE" 2>/dev/null; then
    sed -i -E 's|http://localhost:|http://127.0.0.1:|g' "$ENV_FILE"
  fi

  do_backup >/dev/null 2>&1 || true
}

# ---------------------------------------------------------------------------
# Process control
# ---------------------------------------------------------------------------

# Identify the loop by pid file + a /proc cross-check, never by pgrep -f: that
# pattern also matches any unrelated shell whose command line happens to
# mention __sync-loop (including a human debugging this script).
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
  # The loop records its own pid (see cmd_sync_loop) - setsid is free to fork,
  # so $! here isn't necessarily it.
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

cmd_sync_loop() {
  local restarts=0 stable=0
  ensure_dirs
  echo $$ > "$SYNC_PID_FILE"
  trap 'rm -f "$SYNC_PID_FILE"' EXIT
  while sleep "$SYNC_INTERVAL"; do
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
      continue   # already gave up; said so once below
    fi
    restarts=$((restarts + 1))
    heal_log "gateway is down - restarting (attempt $restarts/$HEAL_MAX)"
    if do_launch >>"$HEAL_LOG" 2>&1; then
      heal_log "restarted, pid $(running_pid)"
    elif [ "$restarts" -ge "$HEAL_MAX" ]; then
      heal_log "gave up after $HEAL_MAX attempts - see $LOG_FILE, then run 'omniroute start'"
    fi
  done
}

# Two processes, and telling them apart matters:
#
#   wrapper  node .../bin/omniroute serve --no-open --log --max-restarts N
#   child    omniroute (v16.2.12)        <- it rewrites its own process title,
#                                           and this is what $SERVER_PID_FILE
#                                           points at
#
# The wrapper supervises the child, so killing only the child gets it instantly
# respawned. The wrapper has to go first.
#
# Never a bare `pgrep -f "omniroute serve"`: that pattern also matches this
# script's own shell, a `docker exec` wrapper, or a human debugging it - which
# reports a phantom server and, worse, lets pkill hit innocent processes.
# Cross-check /proc/<pid>/cmdline and never return our own process.
wrapper_pids() {
  local pid cmd
  for pid in $(pgrep -f "omniroute" 2>/dev/null); do
    [ "$pid" = "$$" ] && continue
    [ "$pid" = "$PPID" ] && continue
    cmd="$(cat "/proc/$pid/cmdline" 2>/dev/null | tr '\0' ' ')"
    [ -n "$cmd" ] || continue   # exited between pgrep and this read
    case "$cmd" in
      */omniroute\ serve*|*omniroute.mjs\ serve*) echo "$pid" ;;
    esac
  done
}

# The pid to show and to kill: our own record first, then OmniRoute's, then a
# verified scan.
running_pid() {
  local pid
  if [ -f "$PID_FILE" ]; then
    pid="$(cat "$PID_FILE" 2>/dev/null)"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then echo "$pid"; return 0; fi
  fi
  pid="$(wrapper_pids | head -1)"
  if [ -n "$pid" ]; then echo "$pid"; return 0; fi
  if [ -f "$SERVER_PID_FILE" ]; then
    pid="$(cat "$SERVER_PID_FILE" 2>/dev/null)"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then echo "$pid"; return 0; fi
  fi
  return 1
}

is_running() {
  if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  # `omniroute serve` writes its own pid file for the actual server process.
  if [ -f "$SERVER_PID_FILE" ] && kill -0 "$(cat "$SERVER_PID_FILE" 2>/dev/null)" 2>/dev/null; then
    return 0
  fi
  # Last resort: a wrapper we didn't record a pid for (started by hand, or one
  # whose pid file was removed).
  [ -n "$(wrapper_pids)" ]
}

# Is the HTTP surface actually answering? is_running only proves a process
# exists; Next.js takes a few seconds to mount its routes after that.
is_healthy() {
  curl -fsS -m 3 -o /dev/null "http://127.0.0.1:$PORT/healthz" 2>/dev/null && return 0
  curl -fsS -m 3 -o /dev/null "http://127.0.0.1:$PORT/api/monitoring/health" 2>/dev/null
}

wait_healthy() {
  local tries="${1:-60}" i=0
  while [ "$i" -lt "$tries" ]; do
    is_healthy && return 0
    is_running || return 1     # died on the way up; no point waiting out the timeout
    sleep 1
    i=$((i + 1))
  done
  return 1
}

do_launch() {
  if [ -z "$BIN" ]; then
    err "omniroute not found on PATH (expected the image to npm-install it)"
    return 1
  fi
  ensure_dirs
  # Append, don't truncate: the watchdog restarts through here and the previous
  # run's last words are the only clue to why it died.
  #
  # NOT `serve --daemon`: that spawns the server with stdio "ignore", which
  # throws away every line of output. Backgrounding the foreground mode instead
  # keeps the output (and the built-in restart supervisor, which --daemon has
  # no equivalent of).
  #
  # `( ... ) &` + exec so $! is the server wrapper itself rather than the
  # subshell around it.
  ( cd "$STATE_DIR" && exec nohup "$BIN" serve --no-open --log \
      --max-restarts "$MAX_RESTARTS" >>"$LOG_FILE" 2>&1 ) &
  echo $! > "$PID_FILE"
  sleep 2
  if ! is_running; then
    warn "gateway exited immediately - see $LOG_FILE"
    return 1
  fi
  info "started (pid $(running_pid)) on :$PORT - waiting for it to answer..."
  if wait_healthy 90; then
    info "healthy on :$PORT"
  else
    warn "started but not answering on :$PORT yet - see $LOG_FILE"
  fi
  start_sync
}

# skip_backup=1 for the one caller that must NOT snapshot first: `restore`
# stops the server before copying the backup over the live state, and a backup
# at that moment would overwrite the snapshot with exactly what we are replacing.
do_stop() {
  local skip_backup="${1:-0}"
  [ "$skip_backup" = "1" ] || do_backup >/dev/null 2>&1 || true
  stop_sync

  # Wrapper first. It supervises the child (--max-restarts), so stopping the
  # child while the wrapper lives just gets it respawned a second later - which
  # is exactly what made an earlier `stop` look like it had done nothing.
  local pid pids i
  pids="$(wrapper_pids)"
  [ -f "$PID_FILE" ] && pids="$(printf '%s\n%s\n' "$pids" "$(cat "$PID_FILE" 2>/dev/null)")"
  for pid in $(printf '%s\n' "$pids" | sort -u); do
    [ -n "$pid" ] && kill "$pid" 2>/dev/null
  done

  # Then let OmniRoute stop the server process its own way: it checkpoints the
  # WAL on shutdown, which a bare kill would skip.
  [ -n "$BIN" ] && "$BIN" stop >/dev/null 2>&1

  # Give both a moment, then escalate to anything still standing.
  for i in 1 2 3 4 5 6 7 8 9 10; do
    is_running || break
    sleep 1
  done
  if is_running; then
    warn "gateway did not exit on SIGTERM - forcing"
    for pid in $(wrapper_pids); do kill -9 "$pid" 2>/dev/null; done
    [ -f "$SERVER_PID_FILE" ] && kill -9 "$(cat "$SERVER_PID_FILE" 2>/dev/null)" 2>/dev/null
  fi
  rm -f "$PID_FILE"
}

# ---------------------------------------------------------------------------
# Management auth + the client API key
# ---------------------------------------------------------------------------

# Authenticating to the management API goes through OmniRoute's own supported
# path, not a hand-rolled header.
#
# Its default mechanism - an HMAC of the machine id in `x-omniroute-cli-token`
# (docs/security/CLI_TOKEN.md) - does not work in this image: node-machine-id
# yields nothing usable here, so getCliToken() returns an empty string and every
# management call goes out unauthenticated. The documented alternative is the
# password -> scoped-token exchange that `omniroute connect` performs; it stores
# an admin-scoped token in a named CLI context ($STATE_DIR/config.json) and every
# later `omniroute api ...` call picks it up automatically.
CONTEXT_NAME="${OMNIROUTE_CONTEXT_NAME:-sandbox}"

# `--output json` still prints a "Loaded env from ..." preamble on STDOUT
# before the document, so every JSON response has to be trimmed to the first
# line that starts a JSON value before jq will parse it.
or_json() {
  [ -n "$BIN" ] || return 1
  "$BIN" "$@" --output json 2>/dev/null | awk '/^[[{]/{f=1} f'
}

context_ready() {
  or_json contexts list \
    | jq -e --arg n "$CONTEXT_NAME" \
        'any(.[]?; .name == $n and (.scope // "") == "admin")' >/dev/null 2>&1
}

# Exchange the dashboard password for an admin-scoped token, once. Idempotent.
ensure_context() {
  context_ready && return 0
  [ -n "$BIN" ] || { err "omniroute not on PATH"; return 1; }
  [ -s "$PW_FILE" ] || { err "no dashboard password on disk - cannot connect"; return 1; }
  wait_healthy 30 || { warn "gateway is not answering yet - skipping the management login"; return 1; }
  if printf '%s\n' "$(cat "$PW_FILE")" | "$BIN" connect 127.0.0.1 \
       --port "$PORT" --scope admin --name "$CONTEXT_NAME" >/dev/null 2>&1 \
     && context_ready; then
    info "authenticated to the management API (context '$CONTEXT_NAME', scope admin)"
    do_backup >/dev/null 2>&1 || true
    return 0
  fi
  warn "could not authenticate to the management API with the stored password"
  return 1
}

# Mint the client key that LLM clients send as their bearer token. Idempotent:
# no-ops when $API_KEY_FILE already holds one.
ensure_api_key() {
  [ -s "$API_KEY_FILE" ] && return 0
  wait_healthy 30 || { warn "cannot mint the client API key - gateway is not answering yet"; return 1; }
  ensure_context || return 1

  local key
  key="$(or_json api api-keys post-api-keys --body '{"name":"devcontainer-sandbox"}' \
        | jq -r 'select(type == "object") | .key // empty' | head -1)"
  if [ -z "$key" ]; then
    warn "the gateway did not return a key - create one in the dashboard"
    warn "($UI_URL_HOST -> API Manager) and save it to $API_KEY_FILE"
    return 1
  fi
  printf '%s\n' "$key" > "$API_KEY_FILE"
  chmod 600 "$API_KEY_FILE"
  info "minted a client API key"
  do_backup >/dev/null 2>&1 || true
}

# ---------------------------------------------------------------------------
# Kimi international domain patch
# ---------------------------------------------------------------------------

# Kimi split its domains: www.kimi.com is now the China-mainland site (Chinese
# page title) and www.kimi.ai is the international one (English). OmniRoute
# 3.8.49 - and main as of 2026-08-22 - still hardcodes www.kimi.com and its
# comment calls it "International consumer chat", which is now wrong. There is
# no per-connection override: it is `const BASE_URL` in
# open-sse/executors/kimi-web.ts, inlined into the compiled bundle.
#
# Verified before patching: both hosts serve the same Connect-RPC endpoint
# (/apiv2/kimi.gateway.chat.v1.ChatService/Chat, identical unauthenticated
# error) and both auth.* hosts share one OAuth backend, so this is a straight
# swap. It matters because a browser session captured on kimi.ai does not
# authenticate against kimi.com - the cookies are scoped to the other domain.
#
# Deliberately narrow: only files that ALSO mention the ChatService path or the
# kimi-web provider id, so the dashboard's i18n message bundles and the
# affiliate website link keep saying kimi.com. Selection is by content, not
# filename, because the compiled chunk names are content hashes that change
# with every release.
KIMI_HOSTS=("www.kimi.ai" "www.kimi.com")
KIMI_DEFAULT_HOST="www.kimi.ai"
KIMI_SENTINEL_REL="open-sse/executors/kimi-web.ts"
# Bump when the rewrite rule itself changes, so an already-patched install is
# re-processed instead of being skipped by the fast path.
KIMI_PATCH_VERSION=4

# Configured host: .env wins (it is backed up and survives a rebuild), then the
# environment, then the international default.
kimi_host() {
  local h
  h="$(env_get OMNIROUTE_KIMI_WEB_HOST 2>/dev/null)"
  [ -n "$h" ] || h="${OMNIROUTE_KIMI_WEB_HOST:-$KIMI_DEFAULT_HOST}"
  echo "$h"
}

kimi_valid_host() {
  local h
  for h in "${KIMI_HOSTS[@]}"; do [ "$1" = "$h" ] && return 0; done
  return 1
}

# Which host the installed package currently points at, read from the one
# source file rather than scanning the 800 MB bundle.
kimi_current_host() {
  local pkg f h
  pkg="$(pkg_dir)"
  f="$pkg/$KIMI_SENTINEL_REL"
  [ -f "$f" ] || { echo "unknown"; return 1; }
  for h in "${KIMI_HOSTS[@]}"; do
    grep -q "https://$h" "$f" 2>/dev/null && { echo "$h"; return 0; }
  done
  echo "unknown"
}

KIMI_STAMP_FILE=""
kimi_stamp() { echo "${KIMI_STAMP_FILE:-$STATE_DIR/.kimi-patch}"; }

# Rewrite the Kimi domain across the installed package. Echoes the number of
# files changed.
#
# Swaps the registrable domain, so every subdomain moves together:
#
#   www.kimi.com  -> www.kimi.ai    web chat + the dashboard's "Open {host}"
#   api.kimi.com  -> api.kimi.ai    Kimi Coding API base
#   auth.kimi.com -> auth.kimi.ai   OAuth device flow
#
# Verified equivalent before relying on it: /apiv2/...ChatService/Chat returns
# the same unauthenticated payload on both, /coding/v1/messages the same 401,
# and the OAuth endpoints the same "client_id is required".
#
# The affiliate URL (/code?aff=omniroute) moves with the host, and that is
# required rather than collateral: upstream's comment in web-cookie.ts notes
# the dashboard's "Open {host}" button is built from it and that "origin, not
# path, decides localStorage access". The referral rides on the aff query
# parameter, which a hostname-only rewrite preserves.
#
# `kimi.moonshot.cn`, the legacy China host, is a different domain and is not
# touched. Nothing else in the tree matches `kimi.com` as a prefix of a longer
# label, so the bare swap is safe (the one `kimi.com-` hit is Bengali grammar
# attaching to the URL, which rewrites correctly).
apply_kimi_host() {
  local want="${1:-$(kimi_host)}" pkg other f changed=0 want_dom other_dom esc_o
  pkg="$(pkg_dir)"
  [ -d "$pkg" ] || { err "cannot find the omniroute package dir"; return 1; }
  kimi_valid_host "$want" || { err "unknown kimi host: $want (expected ${KIMI_HOSTS[*]})"; return 1; }
  want_dom="${want#www.}"

  for other in "${KIMI_HOSTS[@]}"; do
    [ "$other" = "$want" ] && continue
    other_dom="${other#www.}"
    esc_o="${other_dom//./\\.}"
    while IFS= read -r f; do
      [ -f "$f" ] || continue
      sed -i -e "s|${esc_o}|${want_dom}|g" "$f" 2>/dev/null && changed=$((changed + 1))
    done < <(grep -rl "$other_dom" "$pkg/open-sse" "$pkg/dist" "$pkg/src" 2>/dev/null)
  done

  printf '%s %s\n' "$KIMI_PATCH_VERSION" "$want" > "$(kimi_stamp)" 2>/dev/null || true
  echo "$changed"
}

# Called from start/update. Quiet when there is nothing to do.
#
# The fast path checks BOTH a stamp and the package itself: the stamp lives in
# the state volume while the patch lives in the image, so after a rebuild the
# stamp still says "applied" over a freshly-unpatched package. Requiring the
# sentinel to agree catches that.
ensure_kimi_host() {
  local want n stamp
  want="$(kimi_host)"
  kimi_valid_host "$want" || { warn "ignoring invalid OMNIROUTE_KIMI_WEB_HOST=$want"; return 0; }
  stamp="$(cat "$(kimi_stamp)" 2>/dev/null)"
  if [ "$stamp" = "$KIMI_PATCH_VERSION $want" ] && [ "$(kimi_current_host)" = "$want" ]; then
    return 0
  fi
  n="$(apply_kimi_host "$want")" || return 0
  [ "${n:-0}" -gt 0 ] && info "kimi-web host -> $want (patched $n file(s); upstream still ships www.kimi.com)"
  return 0
}

# Make the Devin CLI Agentic Bridge usable: set DEVIN_AGENTIC_HOME to an isolated
# home OmniRoute's executor will accept, create it, and symlink the real Devin
# config + data dirs in so the bridged `devin` child authenticates with the same
# login. Idempotent and never fatal - a broken bridge must not stop the gateway.
# The sole writer of DEVIN_AGENTIC_HOME (deliberately not in the first-run .env
# heredoc), so it also self-heals installs provisioned before this existed. The
# env var only takes effect on the next launch, since OmniRoute reads it at start.
ensure_devin_bridge() {
  case "$DEVIN_BRIDGE_HOME" in
    /home/bridge|*/.sandbox/*) : ;;
    *) warn "DEVIN_BRIDGE_HOME=$DEVIN_BRIDGE_HOME won't pass OmniRoute's isIsolatedHome (needs /home/bridge or a /.sandbox/ path) - skipping devin bridge"; return 0 ;;
  esac
  mkdir -p "$DEVIN_BRIDGE_HOME/.config" "$DEVIN_BRIDGE_HOME/.local/share" "$DEVIN_BRIDGE_HOME/.cache" 2>/dev/null \
    || { warn "cannot create devin bridge home $DEVIN_BRIDGE_HOME - skipping"; return 0; }
  # Share the real login: point the bridge's devin config + data at the user's.
  # -n so we replace a dangling/old symlink but leave a real dir a human placed.
  [ -e "$DEVIN_BRIDGE_HOME/.config/devin" ]      || ln -sfn "$DEVIN_REAL_CONFIG" "$DEVIN_BRIDGE_HOME/.config/devin" 2>/dev/null || true
  [ -e "$DEVIN_BRIDGE_HOME/.local/share/devin" ] || ln -sfn "$DEVIN_REAL_DATA"  "$DEVIN_BRIDGE_HOME/.local/share/devin" 2>/dev/null || true
  if [ "$(env_get DEVIN_AGENTIC_HOME)" != "$DEVIN_BRIDGE_HOME" ]; then
    env_set DEVIN_AGENTIC_HOME "$DEVIN_BRIDGE_HOME" || { warn "could not set DEVIN_AGENTIC_HOME in $ENV_FILE"; return 0; }
    info "devin bridge home -> $DEVIN_BRIDGE_HOME (restart needed for OmniRoute to adopt it)"
  fi
  [ -f "$DEVIN_REAL_DATA/credentials.toml" ] \
    || warn "devin is not logged in ($DEVIN_REAL_DATA/credentials.toml missing) - the bridge will 401 until 'devc devin login'"
  return 0
}

DEVIN_CATALOG_STAMP=""
devin_catalog_stamp() { echo "${DEVIN_CATALOG_STAMP:-$STATE_DIR/.devin-catalog}"; }

# The compiled chunk files that inline the catalog (the runtime copy).
devin_catalog_files() {
  python3 "$SCRIPT_DIR/omniroute-devin-catalog.py" "$(pkg_dir)/dist" files
}

devin_catalog_runtime_sha() {
  python3 "$SCRIPT_DIR/omniroute-devin-catalog.py" "$(pkg_dir)/dist" sha 2>/dev/null
}

devin_catalog_runtime_count() {
  python3 "$SCRIPT_DIR/omniroute-devin-catalog.py" "$(pkg_dir)/dist" count 2>/dev/null || echo 0
}

# Produce JSON only. The patcher validates and escapes the array itself.
gen_devin_catalog_body() {
  "$DEVIN_BIN" models list --format json 2>/dev/null | python3 -c '
import json,sys
seen=set(); out=[]
for family in json.load(sys.stdin).get("families",[]):
    for model in family.get("variants",[]):
        uid=model.get("model_uid")
        if not isinstance(uid,str) or not uid or uid in seen: continue
        seen.add(uid)
        item={"id":uid,"name":model.get("label") or uid}
        for src,dst in (("max_context_tokens","contextLength"),("max_output_tokens","maxOutputTokens")):
            value=model.get(src)
            if isinstance(value,int) and value>0: item[dst]=value
        out.append(item)
if len(out)<50: sys.exit(3)
print(json.dumps(out))
'
}

apply_devin_catalog() {
  printf '%s' "$1" | python3 "$SCRIPT_DIR/omniroute-devin-catalog.py" "$(pkg_dir)/dist" apply
}

# Keep the runtime Devin catalog in sync with the account's live one. Fast path:
# if the bundle's catalog matches what we last wrote (stamp version + runtime sha),
# do nothing and spend no network. Otherwise (first run, a version bump, or an
# `omniroute update` that restored upstream's curated subset) refetch and repatch.
# Idempotent and never fatal - if devin can't be read, the shipped catalog stays.
# Takes effect on the next gateway restart (the chunks load at process start).
ensure_devin_catalog() {
  local stamp cur_sha line v sha body n
  [ -n "$(devin_catalog_files)" ] || { warn "devin catalog not found in the omniroute bundle - layout changed? skipping"; return 0; }
  stamp="$(devin_catalog_stamp)"
  cur_sha="$(devin_catalog_runtime_sha)"
  line="$(cat "$stamp" 2>/dev/null)"; v="${line%% *}"; sha="${line##* }"
  if [ "$v" = "$DEVIN_CATALOG_PATCH_VERSION" ] && [ -n "$cur_sha" ] && [ "$sha" = "$cur_sha" ]; then
    return 0
  fi
  body="$(gen_devin_catalog_body 2>/dev/null)" || {
    warn "could not read 'devin models list' (logged in? network?) - leaving the Devin catalog as shipped"
    return 0
  }
  n="$(printf '%s' "$body" | python3 -c 'import json,sys;print(len(json.load(sys.stdin)))')"
  if [ "$(apply_devin_catalog "$body")" -gt 0 ]; then
    printf '%s %s\n' "$DEVIN_CATALOG_PATCH_VERSION" "$(devin_catalog_runtime_sha)" > "$stamp" 2>/dev/null || true
    info "devin catalog synced -> ${n:-?} models (restart needed for OmniRoute to load it)"
  else
    warn "cannot patch the Devin catalog in the bundle (package read-only?) - not synced"
  fi
  return 0
}

# ---------------------------------------------------------------------------
# Install / update
# ---------------------------------------------------------------------------

bin_version() {
  local v=""
  [ -n "$BIN" ] && v="$("$BIN" --version 2>/dev/null | tail -1)"
  [ -n "$v" ] || v="unknown"
  echo "$v"
}

ml_installed() {
  [ -d "$(pkg_dir)/node_modules/$ML_PROBE" ]
}

# The exact specs to reinstall, read from the installed package's own
# optionalDependencies so a version bump upstream needs no edit here.
ml_specs() {
  local pkg n v
  pkg="$(pkg_dir)"
  [ -f "$pkg/package.json" ] || return 1
  for n in "${ML_NAMES[@]}"; do
    v="$(jq -r --arg n "$n" '.optionalDependencies[$n] // empty' "$pkg/package.json")"
    [ -n "$v" ] && printf '%s@%s\n' "$n" "$v"
  done
}

# Bytes the ML stack is currently costing, for the status line.
ml_size() {
  local pkg d out=""
  pkg="$(pkg_dir)"
  for d in "${ML_NAMES[@]}" "${ML_EXTRA_DIRS[@]}"; do
    [ -d "$pkg/node_modules/$d" ] && out="$out $pkg/node_modules/$d"
  done
  [ -n "$out" ] || return 1
  # shellcheck disable=SC2086
  du -shc $out 2>/dev/null | tail -1 | cut -f1
}

# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

print_banner() {
  local pw="?" akey="?"
  [ -f "$PW_FILE" ] && pw="$(cat "$PW_FILE")"
  [ -f "$API_KEY_FILE" ] && akey="$(cat "$API_KEY_FILE")"
  info "AI Gateway on :$PORT - one port serves the dashboard and the OpenAI,"
  info "  Anthropic and Gemini compatible APIs."
  info "Dashboard (host browser)    : $UI_URL_HOST"
  info "API base - from host        : $API_BASE_HOST/v1"
  info "API base - in the container : $API_BASE_LOCAL/v1   (point agents here)"
  info "Dashboard password          : $pw"
  info "Client API key (LLM calls)  : $akey"
  info "Application log             : $APP_LOG   ('omniroute logs')"
  info "Config + DB backup          : $BACKUP_DIR   (survives rebuild)"
  info "  LLM clients send the client API key as their bearer token"
  info "  (OpenAI base_url=$API_BASE_LOCAL/v1). Claude Code is the exception:"
  info "  ANTHROPIC_BASE_URL=$API_BASE_LOCAL  - the root, with no /v1."
}

cmd_start() {
  ensure_config || return 1
  ensure_kimi_host      # before launch: BASE_URL is read at import time
  if is_running; then
    if [ "$NEW_SECRETS" = "1" ]; then
      info "new gateway secrets - restarting so it adopts them"
      do_stop
      do_launch || return 1
    else
      info "already running (pid $(running_pid))"
      start_sync
    fi
  else
    do_launch || return 1
  fi
  ensure_api_key || true
  print_banner
}

cmd_stop() {
  do_stop
  info "stopped"
}

cmd_restart() {
  do_stop
  ensure_config || return 1
  do_launch || return 1
  ensure_api_key || true
  print_banner
}

cmd_status() {
  if is_running; then
    info "running (pid $(running_pid)) on :$PORT$(is_healthy && echo ' [healthy]' || echo ' [not answering]')"
  else
    info "not running"
  fi
  info "version  : $(bin_version)"
  info "state    : $STATE_DIR ($([ -f "$DB" ] && du -h "$DB" 2>/dev/null | cut -f1 || echo 'no database yet'))"
  info "env      : $ENV_FILE"
  info "log      : $LOG_FILE (wrapper stdout)"
  info "app log  : $APP_LOG ($([ -f "$APP_LOG" ] && du -h "$APP_LOG" 2>/dev/null | cut -f1 || echo 'empty'), request logs: $(env_get ENABLE_REQUEST_LOGS || echo '?'))"
  info "backup   : $BACKUP_DIR ($(ls -1A "$BACKUP_DIR" 2>/dev/null | wc -l) file(s))$(sync_running && echo ' [auto-sync + watchdog running]')"
  info "kimi-web : $(kimi_current_host) $([ "$(kimi_current_host)" = "$KIMI_DEFAULT_HOST" ] && echo '(international)' || echo '(China mainland)')"
  info "ml-pack  : $(ml_installed && echo "installed, ~$(ml_size || echo '?') (LLMLingua-2 available)" || echo 'removed (LLMLingua-2 no-ops; every other engine works)')"
  [ -s "$HEAL_LOG" ] && info "last heal: $(tail -1 "$HEAL_LOG")"
  info "UI (host): $UI_URL_HOST"
  info "API base : $API_BASE_HOST/v1 (host) / $API_BASE_LOCAL/v1 (in-container)"
  [ -f "$PW_FILE" ]      && info "password : $(cat "$PW_FILE")"
  [ -f "$API_KEY_FILE" ] && info "api key  : $(cat "$API_KEY_FILE")"
  return 0   # the two tests above are the last statement; don't leak their status
}

cmd_rotate() {
  case "${1:-all}" in
    apikey|key)
      rm -f "$API_KEY_FILE"
      ensure_api_key || return 1
      info "rotated the client API key"
      do_backup >/dev/null ;;
    password|pw)
      local pw
      pw="$(gen_password)"
      # Reads the password from stdin, not from argv (bin/reset-password.mjs).
      if command -v omniroute-reset-password >/dev/null 2>&1; then
        printf '%s' "$pw" | omniroute-reset-password --password-stdin >/dev/null 2>&1 \
          || { err "omniroute-reset-password failed"; return 1; }
      elif [ -n "$BIN" ]; then
        printf '%s' "$pw" | "$BIN" reset-password --password-stdin >/dev/null 2>&1 \
          || { err "omniroute reset-password failed"; return 1; }
      else
        err "no reset-password entrypoint found - change it in the dashboard instead"
        return 1
      fi
      printf '%s\n' "$pw" > "$PW_FILE"
      chmod 600 "$PW_FILE"
      env_set "INITIAL_PASSWORD" "$pw"
      info "rotated the dashboard password"
      do_backup >/dev/null
      cmd_restart ;;
    all)
      cmd_rotate password && cmd_rotate apikey ;;
    *) err "usage: rotate [password|apikey|all]"; return 1 ;;
  esac
}

cmd_update() {
  local old new had_ml=1
  old="$(bin_version)"
  ml_installed || had_ml=0
  info "updating OmniRoute (current: $old)..."
  if ! npm install -g --no-audit --no-fund omniroute@latest; then
    err "update failed"
    return 1
  fi
  _pkg_dir=""   # npm may have moved the package; re-resolve
  BIN="$(command -v omniroute 2>/dev/null || true)"
  ensure_kimi_host   # the reinstall restores upstream's www.kimi.com
  ensure_devin_catalog   # the reinstall restores upstream's curated Devin catalog
  # A reinstall brings the ML stack back. Re-strip it if that is what was
  # there before, so `update` never silently undoes the opt-out.
  if [ "$had_ml" = "0" ] && ml_installed; then
    info "re-applying the ML opt-out (the reinstall brought it back)"
    local d pkg; pkg="$(pkg_dir)"
    for d in "${ML_NAMES[@]}" "${ML_EXTRA_DIRS[@]}"; do
      rm -rf "${pkg:?}/node_modules/$d" "${pkg:?}/dist/node_modules/$d"
    done
  fi
  new="$(bin_version)"
  info "installed OmniRoute $new (was: $old)"
  cmd_restart
}

# LLMLingua-2 is the one compression engine that needs an ML runtime, and the
# image installs it by default so the feature works out of the box. This is the
# opt-out: `remove` reclaims ~620 MB and turns LLMLingua-2 into a silent no-op
# (it fail-opens when its dependency probe fails), leaving every other engine -
# RTK, Caveman, CCR, session-dedup, headroom, omniglyph, ultra - untouched.
# OMNIROUTE_PRUNE_ML=1 does the same at image build time.
#
# `omniroute packs install ml-runtime` exists in the Electron build but is not
# registered in the npm CLI, so this drives npm against the installed package.
cmd_ml_pack() {
  local pkg d
  pkg="$(pkg_dir)"
  case "${1:-status}" in
    install)
      if ml_installed; then info "ML stack already installed"; return 0; fi
      [ -d "$pkg" ] || { err "cannot find the omniroute package dir"; return 1; }
      local specs
      specs="$(ml_specs)" || { err "could not read the pinned versions from package.json"; return 1; }
      [ -n "$specs" ] || { err "package.json lists no ML optionalDependencies"; return 1; }
      info "installing $(echo "$specs" | tr '\n' ' ')"
      # --legacy-peer-deps because the package's own tree already carries an
      # unresolvable marked/marked-terminal peer conflict: `npm install -g` gets
      # past it, but re-resolving inside the installed tree does not.
      # shellcheck disable=SC2086
      ( cd "$pkg" && npm install --no-save --no-audit --no-fund --legacy-peer-deps $specs ) \
        || { err "ML dependency install failed"; return 1; }
      info "LLMLingua-2 is now available. The TinyBERT model (~57 MB) downloads"
      info "lazily into $STATE_DIR/models/llmlingua on its first call."
      warn "this lives in the image layer, so a rebuild reverts it - leave"
      warn "OMNIROUTE_PRUNE_ML unset (the default) to keep it across rebuilds"
      warn "and note the re-resolve does not dedupe like the original install,"
      warn "so the tree ends up larger than a build that never pruned"
      cmd_restart ;;
    remove)
      if ! ml_installed; then info "ML stack already absent"; return 0; fi
      local freed; freed="$(ml_size || echo '?')"
      for d in "${ML_NAMES[@]}" "${ML_EXTRA_DIRS[@]}"; do
        rm -rf "${pkg:?}/node_modules/$d" "${pkg:?}/dist/node_modules/$d"
      done
      info "removed the ML stack (~$freed reclaimed) - LLMLingua-2 is now a"
      info "silent no-op; every other compression engine is unaffected."
      info "Set OMNIROUTE_PRUNE_ML=1 to make this the default at build time."
      cmd_restart ;;
    status|"")
      if ml_installed; then
        info "ML stack installed (~$(ml_size || echo '?')) - LLMLingua-2 compression is available"
        info "Remove it with 'omniroute ml-pack remove', or set OMNIROUTE_PRUNE_ML=1"
        info "before a rebuild to strip it from the image."
      else
        info "ML stack not installed - LLMLingua-2 selects as a no-op (fail-open)."
        info "Every other engine (RTK, Caveman, CCR, session-dedup, headroom,"
        info "omniglyph, ultra) is pure JS and works today."
        info "Run 'omniroute ml-pack install' to enable it."
      fi ;;
    *) err "usage: ml-pack [install|remove|status]"; return 1 ;;
  esac
}

# Two different things are called "logs" here. The application log is a rotating
# file on the host bind mount (server lifecycle, routing decisions, errors).
# The per-call prompts and completions live in the call_logs table inside
# storage.sqlite and are read back over the API - `logs calls`.
cmd_logs() {
  local sub="${1:-tail}"; shift 2>/dev/null || true
  case "$sub" in
    dir|path) echo "$GW_LOG_DIR" ;;
    calls)
      [ -n "$BIN" ] || { err "omniroute not on PATH"; return 1; }
      "$BIN" logs "$@" ;;
    tail|"")
      [ -f "$APP_LOG" ] || { err "no application log yet at $APP_LOG"; return 1; }
      tail -n "${1:-50}" -F "$APP_LOG" ;;
    last)
      [ -f "$APP_LOG" ] || { err "no application log yet at $APP_LOG"; return 1; }
      tail -n "${1:-100}" "$APP_LOG" ;;
    errors)
      [ -f "$APP_LOG" ] || { err "no application log yet at $APP_LOG"; return 1; }
      grep -aiE '"level":"(error|fatal)"|\berror\b' "$APP_LOG" | tail -n "${1:-50}" ;;
    clean)
      rm -f "$GW_LOG_DIR"/app.log* 2>/dev/null
      info "cleared $GW_LOG_DIR" ;;
    list)
      info "log dir      : $GW_LOG_DIR"
      info "request logs : $(env_get ENABLE_REQUEST_LOGS || echo 'unset') (toggle with 'logging on|off')"
      ls -1At "$GW_LOG_DIR" 2>/dev/null | head -"${1:-20}" ;;
    *) err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

# ENABLE_REQUEST_LOGS overrides the dashboard's own toggle, so setting it here
# and restarting is authoritative either way.
cmd_logging() {
  case "${1:-status}" in
    on)
      ensure_config || return 1
      env_set "ENABLE_REQUEST_LOGS" "true" || return 1
      do_backup >/dev/null
      info "full request/response logging enabled -> call_logs in $DB"
      cmd_restart ;;
    off)
      ensure_config || return 1
      env_set "ENABLE_REQUEST_LOGS" "false" || return 1
      do_backup >/dev/null
      info "full request/response logging disabled"
      cmd_restart ;;
    status|"")
      info "ENABLE_REQUEST_LOGS      : $(env_get ENABLE_REQUEST_LOGS || echo 'unset (follows the dashboard setting)')"
      info "CALL_LOG_RETENTION_DAYS  : $(env_get CALL_LOG_RETENTION_DAYS || echo 'unset (7)')"
      info "CALL_LOGS_TABLE_MAX_ROWS : $(env_get CALL_LOGS_TABLE_MAX_ROWS || echo 'unset (100000)')"
      info "APP_LOG_FILE_PATH        : $(env_get APP_LOG_FILE_PATH || echo "unset ($STATE_DIR/logs/application/app.log)")"
      info "read the captured calls with 'omniroute logs calls'" ;;
    *) err "usage: logging [on|off|status]"; return 1 ;;
  esac
}

cmd_backup() {
  local n
  n="$(do_backup)"
  info "backed up ${n:-0} file(s) to $BACKUP_DIR"
  ls -1A "$BACKUP_DIR" 2>/dev/null | sed 's/^/[omniroute]   /'
}

cmd_restore() {
  if [ ! -d "$BACKUP_DIR" ] || [ -z "$(ls -A "$BACKUP_DIR" 2>/dev/null)" ]; then
    err "nothing to restore - $BACKUP_DIR is empty"
    return 1
  fi
  # Stop first: restoring storage.sqlite under a running server would leave it
  # holding a file handle on the database we just replaced. Explicitly without
  # a backup - that would clobber the snapshot we are about to restore.
  do_stop 1
  local n
  n="$(do_restore 1)"
  info "restored ${n:-0} file(s) from $BACKUP_DIR (overwriting live state)"
  ensure_config || return 1
  do_launch || return 1
  print_banner
}

# Claude Code is the one tool that does NOT take the /v1 suffix: it wants the
# Anthropic gateway root. Getting this wrong 404s every request.
cmd_claude_setup() {
  local akey="<run 'omniroute start' first>"
  [ -f "$API_KEY_FILE" ] && akey="$(cat "$API_KEY_FILE")"
  cat <<EOF
Point Claude Code at OmniRoute by adding this to ~/.claude/settings.json:

  {
    "env": {
      "ANTHROPIC_BASE_URL": "$API_BASE_LOCAL",
      "ANTHROPIC_AUTH_TOKEN": "$akey"
    }
  }

Note the base URL is the server ROOT - no /v1. Every other tool (Cursor, Cline,
Aider, Codex, plain OpenAI SDKs) uses $API_BASE_LOCAL/v1 instead.
EOF
  [ "$PORT" = "$HOST_PORT" ] || \
    echo "From a host-side tool, swap $API_BASE_LOCAL for $API_BASE_HOST."
}

# Switch the kimi-web provider between the international and mainland hosts.
cmd_kimi_host() {
  local want="${1:-}" n
  if [ -z "$want" ]; then
    info "kimi-web host : $(kimi_current_host)"
    info "configured    : $(kimi_host)"
    info "available     : ${KIMI_HOSTS[*]}  (www.kimi.ai = international, www.kimi.com = China mainland)"
    info "upstream OmniRoute hardcodes www.kimi.com; this sandbox re-patches it"
    info "on every start and after 'omniroute update'."
    return 0
  fi
  kimi_valid_host "$want" || { err "usage: kimi-host [${KIMI_HOSTS[0]}|${KIMI_HOSTS[1]}]"; return 1; }
  env_set OMNIROUTE_KIMI_WEB_HOST "$want" || return 1
  n="$(apply_kimi_host "$want")" || return 1
  info "kimi-web host set to $want (patched ${n:-0} file(s))"
  do_backup >/dev/null
  info "note: a session captured on the other domain will not authenticate here"
  cmd_restart
}

# Show or (re)apply the Devin CLI Agentic Bridge wiring. No argument reports;
# 'apply' reconciles the home + symlinks + env key without a restart, so the
# change lands on the gateway's next launch (caller picks the restart moment).
cmd_devin_bridge() {
  case "${1:-}" in
    apply)
      ensure_devin_bridge
      info "applied - run 'restart' when ready for OmniRoute to adopt DEVIN_AGENTIC_HOME"
      ;;
    ""|status)
      info "bridge home : $DEVIN_BRIDGE_HOME $([ -d "$DEVIN_BRIDGE_HOME" ] && echo '(exists)' || echo '(missing - run start/apply)')"
      info "env var     : DEVIN_AGENTIC_HOME=$(env_get DEVIN_AGENTIC_HOME || echo '(unset)')"
      info "config link : $DEVIN_BRIDGE_HOME/.config/devin -> $(readlink "$DEVIN_BRIDGE_HOME/.config/devin" 2>/dev/null || echo '(none)')"
      info "data link   : $DEVIN_BRIDGE_HOME/.local/share/devin -> $(readlink "$DEVIN_BRIDGE_HOME/.local/share/devin" 2>/dev/null || echo '(none)')"
      info "devin login : $([ -f "$DEVIN_REAL_DATA/credentials.toml" ] && echo 'present' || echo 'MISSING - run devc devin login')"
      ;;
    *) err "usage: devin-bridge [status|apply]"; return 1 ;;
  esac
}

# Show or force a resync of the Devin model catalog. 'sync' clears the stamp so
# ensure_devin_catalog refetches even if our copy is already in place - use it to
# pick up new Devin models between updates. Both are config-only; the gateway
# adopts a new catalog on its next restart.
cmd_devin_catalog() {
  local nfiles n live
  case "${1:-}" in
    sync|refresh)
      rm -f "$(devin_catalog_stamp)" 2>/dev/null
      ensure_devin_catalog
      info "run 'restart' when ready for OmniRoute to load the synced catalog"
      ;;
    ""|status)
      nfiles="$(devin_catalog_files | grep -c . 2>/dev/null)"
      n="$(devin_catalog_runtime_count)"
      live="$("$DEVIN_BIN" models list --format json 2>/dev/null | python3 -c 'import json,sys;print(sum(len(f.get("variants",[])) for f in json.load(sys.stdin).get("families",[])))' 2>/dev/null || echo '?')"
      info "bundle chunks : ${nfiles:-0} file(s) carrying the catalog"
      info "in OmniRoute  : ${n:-?} models (runtime)"
      info "in Devin now  : ${live} models (variants; 'devin-catalog sync' to pull)"
      info "synced by us  : $([ "$(cat "$(devin_catalog_stamp)" 2>/dev/null | cut -d' ' -f2)" = "$(devin_catalog_runtime_sha)" ] && echo 'yes' || echo 'no (upstream curated subset)')"
      ;;
    *) err "usage: devin-catalog [status|sync]"; return 1 ;;
  esac
}

cmd_password() { [ -s "$PW_FILE" ] && cat "$PW_FILE" || { err "no dashboard password yet - run 'start'"; return 1; }; }
cmd_apikey()   { [ -s "$API_KEY_FILE" ] && cat "$API_KEY_FILE" || { err "no client API key yet - run 'start'"; return 1; }; }
cmd_url()      { echo "$UI_URL_HOST"; }
cmd_version()  { echo "OmniRoute: $(bin_version)"; }
cmd_doctor()   { [ -n "$BIN" ] || { err "omniroute not on PATH"; return 1; }; "$BIN" doctor "$@"; }

usage() {
  cat <<EOF
Usage: omniroute-ctl.sh <command>

  start     Ensure secrets exist, then start the gateway (idempotent). Mints
            the client API key on first run and prints the dashboard URL,
            password and key.
  stop      Stop the gateway (checkpoints the database first).
  restart   Restart the gateway.
  status    Show running state, paths, URLs, credentials and ML-pack state.
  url       Print the dashboard URL (host).
  password  Print the dashboard login password.
  apikey    Print the client API key (the LLM APIs' bearer token).
  rotate [password|apikey|all]
            Generate a new credential and restart.
  logs [tail|last|errors|calls|list|dir|clean] [n]
            'tail'/'last'/'errors' read the application log on the host bind
            mount; 'calls' streams the captured per-request prompts and
            completions out of the database ('logs calls --follow').
  logging <on|off|status>
            Toggle full request/response capture (ENABLE_REQUEST_LOGS) and
            restart.
  backup    Snapshot .env, both credentials and a WAL-safe copy of
            storage.sqlite to the scratchpad backup dir (also done
            automatically on start/stop and every OMNIROUTE_SYNC_INTERVAL
            seconds). The same loop restarts the gateway if it dies
            (OMNIROUTE_HEAL=0 to disable; restarts go to omniroute-heal.log).
  restore   Push that backup back over the live state and restart.
  update    Update to the latest npm release and restart, keeping the
            hand-picked optional deps (and the ML pack, if you installed it).
  ml-pack <install|remove|status>
            LLMLingua-2 needs an ML runtime, installed by default (~620 MB).
            'remove' reclaims that and turns the engine into a silent no-op;
            every other compression engine is unaffected either way. Set the
            OMNIROUTE_PRUNE_ML=1 build arg to strip it at image build time.
  kimi-host [www.kimi.ai|www.kimi.com]
            Kimi split its domains - www.kimi.ai is international, www.kimi.com
            is China mainland - but OmniRoute still hardcodes .com. Shows or
            switches which one the kimi-web provider talks to; re-applied on
            every start and after 'update'. No argument just reports.
  devin-bridge [status|apply]
            The Devin CLI Agentic Bridge (dva/* models) needs DEVIN_AGENTIC_HOME
            set to an isolated home and the Devin login linked in; wired
            automatically on every start. Reports the wiring or re-applies it
            without a restart. No argument just reports.
  devin-catalog [status|sync]
            OmniRoute's built-in Devin model list drifts from your account's live
            catalog (missing models get a 400 before reaching Devin). Synced from
            'devin models list' on every start and after 'update'. 'sync' forces a
            refresh to pick up new models between updates. No argument just reports.
  claude-setup
            Print the Claude Code settings.json snippet (root URL, no /v1).
  doctor    Run OmniRoute's own diagnostics.
  version   Print the installed version.
EOF
}

case "${1:-start}" in
  start)    cmd_start ;;
  stop)     cmd_stop ;;
  restart)  cmd_restart ;;
  status)   cmd_status ;;
  url)      cmd_url ;;
  password) cmd_password ;;
  apikey)   cmd_apikey ;;
  rotate)   shift; cmd_rotate "$@" ;;
  logs)     shift; cmd_logs "$@" ;;
  logging)  shift; cmd_logging "$@" ;;
  backup)   cmd_backup ;;
  restore)  cmd_restore ;;
  __sync-loop) cmd_sync_loop ;;
  update)   cmd_update ;;
  ml-pack)  shift; cmd_ml_pack "$@" ;;
  kimi-host) shift; cmd_kimi_host "$@" ;;
  devin-bridge) shift; cmd_devin_bridge "$@" ;;
  devin-catalog) shift; cmd_devin_catalog "$@" ;;
  claude-setup) cmd_claude_setup ;;
  doctor)   shift; cmd_doctor "$@" ;;
  version)  cmd_version ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
