#!/bin/bash
# Run on the HOST (not inside the devcontainer). Refreshes secrets/ from
# whatever is currently live in the running devcontainer - re-run this any
# time after you relogin to claude/multica/agy inside the container, or
# change their settings there, so secrets/ never goes stale. Never overwrites
# with empty data: if a file isn't found in the container, the existing
# on-disk copy (if any) is left untouched.
#
# Reverse direction: restore-secrets.sh (push host-edited secrets/ back in).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SECRETS_DIR="$REPO_ROOT/secrets"
source "$REPO_ROOT/scripts/_container.sh"
source "$REPO_ROOT/scripts/_secret_paths.sh"

CONTAINER="$(find_container "$REPO_ROOT")"
if [ -z "$CONTAINER" ]; then
  echo "Error: no running devcontainer found for $REPO_ROOT" >&2
  echo "(is it started? 'docker ps' should show a vsc-$(basename "$REPO_ROOT")-* container)" >&2
  exit 1
fi
echo "[*] Using container: $CONTAINER"

mkdir -p "$SECRETS_DIR"/{claude,multica,antigravity,cliproxy,omniroute,aistudio2api,geminiweb,gflow,kimi,grok,kiro,vibe,cursor,trae-ide,openwork,qoder-cli,qoder-ide,t3-code,strix,decepticon,openhack,rea,vpn,devin,sentinel}

docker_exec_for_path() {
  local p="$1"; shift
  if [[ "$p" == /var/lib/sentinel || "$p" == /var/lib/sentinel/* ]]; then
    docker exec -u 0 "$CONTAINER" "$@"
  else
    docker exec "$CONTAINER" "$@"
  fi
}

STAGE_DIRS=()
cleanup_stages() {
  local d
  for d in "${STAGE_DIRS[@]}"; do
    [ -n "$d" ] && rm -rf "$d" 2>/dev/null || true
  done
}
trap cleanup_stages EXIT


# `docker cp` of a live SQLite database reads storage.sqlite, -wal and -shm as
# three separate files while the app is still writing, so the copy can be torn:
# a setting committed to the WAL but not yet checkpointed is in the -wal, and if
# the three don't agree SQLite discards the WAL on open and that setting is
# gone. omniroute-ctl.sh already avoids this for its own scratchpad copy with
# `sqlite3 ".backup"`, which takes a consistent snapshot of a live database.
# Do the same here, then drop the -wal/-shm: after a .backup they describe a
# different file and can only cause harm.
snapshot_sqlite_file() {
  local cfile="$1" hfile="$2" label="$3" safe tmp rc=0
  safe="$(basename "$cfile" | tr -c 'A-Za-z0-9._-' '_')"
  tmp="/tmp/.secrets-snap-$$-$safe"
  # Check the 16-byte SQLite 3 magic header before backing up so non-SQLite
  # *.db files (e.g. Electron LevelDB/custom stores) are skipped silently.
  docker exec "$CONTAINER" python3 -c '
import os, sqlite3, sys
src, dst = sys.argv[1], sys.argv[2]
try:
    with open(src, "rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            sys.exit(2)
except OSError:
    sys.exit(2)
if os.path.exists(dst):
    os.unlink(dst)
s = sqlite3.connect(src, timeout=5.0)
d = sqlite3.connect(dst)
try:
    s.backup(d)
finally:
    d.close()
    s.close()
' "$cfile" "$tmp" 2>/dev/null || rc=$?
  [ "$rc" -eq 2 ] && return 0
  if [ "$rc" -eq 0 ]; then
    mkdir -p "$(dirname "$hfile")"
    if docker cp "$CONTAINER:$tmp" "$hfile" 2>/dev/null; then
      rm -f "$hfile-wal" "$hfile-shm"
      echo "    $label: consistent snapshot (sqlite3 backup), -wal/-shm dropped"
    fi
  else
    echo "    $label: WARNING - sqlite3 backup failed, copied raw (may be torn)" >&2
  fi
  docker exec "$CONTAINER" rm -f "$tmp" 2>/dev/null || true
}

snapshot_sqlite() {
  local cdir="$1" hdir="$2" db rel
  while IFS= read -r -d '' db; do
    [ -n "$db" ] || continue
    rel="${db#"$cdir"/}"
    is_secret_excluded "$rel" && continue
    snapshot_sqlite_file "$db" "$hdir/$rel" "$rel"
  done < <(docker_exec_for_path "$cdir" find "$cdir" -type f \( \
    -name '*.sqlite' -o -name '*.sqlite3' -o -name '*.vscdb' -o -name '*.db' -o -name 'Cookies' \
    \) -print0 2>/dev/null)
}

is_secret_excluded() {
  local rel="${1#./}" ex sfx
  for ex in ${SECRET_EXCLUDED_DIRS[@]+"${SECRET_EXCLUDED_DIRS[@]}"}; do
    case "$rel" in
      "$ex"|"$ex"/*|*/"$ex"|*/"$ex"/*) return 0 ;;
    esac
  done
  for sfx in ${SECRET_EXCLUDED_SUFFIXES[@]+"${SECRET_EXCLUDED_SUFFIXES[@]}"}; do
    case "$rel" in
      *"$sfx") return 0 ;;
    esac
  done
  return 1
}

prune_excluded_secrets() {
  local dir="$1" f rel
  while IFS= read -r -d '' f; do
    rel="${f#"$dir"/}"
    if is_secret_excluded "$rel"; then
      rm -f "$f"
    fi
  done < <(find "$dir" -type f -print0 2>/dev/null)
  # Remove directories that match excluded dir names or became empty.
  local ex d
  for ex in ${SECRET_EXCLUDED_DIRS[@]+"${SECRET_EXCLUDED_DIRS[@]}"}; do
    if [[ "$ex" == */* ]]; then
      find "$dir" -type d -path "*/$ex" -exec rm -rf {} + 2>/dev/null || true
    else
      find "$dir" -type d -name "$ex" -exec rm -rf {} + 2>/dev/null || true
    fi
  done
  find "$dir" -depth -mindepth 1 -type d -empty -delete 2>/dev/null || true
}

synced=0
for pair in "${SECRET_PATHS[@]}"; do
  container_path="${pair%%:*}"
  rel_path="${pair#*:}"
  if [[ "$container_path" == */ ]]; then
    # Directory entry: stage into a temp dir first, then swap atomically when
    # non-empty so removed files (e.g. deleted CLIProxyAPI OAuth tokens) are
    # pruned from secrets/ instead of resurrecting on the next rebuild, while
    # an empty/unmounted container directory never wipes an existing backup.
    if docker_exec_for_path "$container_path" test -d "${container_path%/}" 2>/dev/null; then
      dest_dir="$SECRETS_DIR/${rel_path%/}"
      stage_dir="$(mktemp -d "$SECRETS_DIR/.stage.XXXXXX")"
      chmod 700 "$stage_dir"
      STAGE_DIRS+=("$stage_dir")
      if docker cp "$CONTAINER:${container_path%/}/." "$stage_dir" 2>/dev/null; then
        # Never expose root-only ui.token or ca/ (ca.key) into host secrets/.
        if [ "${container_path%/}" = "/var/lib/sentinel/creds" ]; then
          rm -rf "$stage_dir/ui.token" "$stage_dir/ca"
        fi
        prune_excluded_secrets "$stage_dir"
        snapshot_sqlite "${container_path%/}" "$stage_dir"
        if [ -n "$(find "$stage_dir" -type f -print -quit 2>/dev/null)" ]; then
          mkdir -p "$(dirname "$dest_dir")"
          if [ -e "$dest_dir" ]; then
            old_dir="${dest_dir}.old.$$"
            rm -rf "$old_dir"
            mv "$dest_dir" "$old_dir"
            mv "$stage_dir" "$dest_dir"
            rm -rf "$old_dir"
          else
            mv "$stage_dir" "$dest_dir"
          fi
          echo "  synced ${rel_path%/}/ (dir)"
          synced=$((synced + 1))
        else
          rm -rf "$stage_dir"
          echo "  skipped ${rel_path%/}/ (empty in container, kept existing backup)"
        fi
      else
        rm -rf "$stage_dir"
      fi
    fi
  elif docker_exec_for_path "$container_path" test -f "$container_path" 2>/dev/null; then
    mkdir -p "$(dirname "$SECRETS_DIR/$rel_path")"
    docker cp "$CONTAINER:$container_path" "$SECRETS_DIR/$rel_path" && echo "  synced $rel_path"
    case "$(basename "$container_path")" in
      *.sqlite|*.sqlite3|*.vscdb|*.db|Cookies)
        snapshot_sqlite_file "$container_path" "$SECRETS_DIR/$rel_path" "$rel_path" ;;
    esac
    synced=$((synced + 1))
  fi
done

# Snapshot Glassgate custom AI / runtime env vars into secrets/sentinel/sentinel.env
if [ -f "$REPO_ROOT/scripts/sentinel-env-sync.py" ]; then
  env_sync_out="$(python3 "$REPO_ROOT/scripts/sentinel-env-sync.py" snapshot --container "$CONTAINER" --secrets-dir "$SECRETS_DIR" 2>&1 || true)"
  if [ -n "$env_sync_out" ]; then
    printf '%s\n' "$env_sync_out"
    synced=$((synced + 1))
  fi
fi

chmod -R go-rwX "$SECRETS_DIR"
echo "[+] Done. secrets/ refreshed from $CONTAINER ($synced file(s))."
