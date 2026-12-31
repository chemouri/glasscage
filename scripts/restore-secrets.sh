#!/bin/bash
# Run on the HOST (not inside the devcontainer). Reverse of backup-secrets.sh:
# pushes secrets/ files INTO the running container. Use this after
# hand-editing a credential/config file under secrets/ (e.g. swapping in a
# new token) and wanting it live without a full container rebuild.
#
# This INTENTIONALLY overwrites whatever's currently in the container -
# unlike post_install.py's restore step, which only fills in a file if it's
# missing. If you just want to snapshot what's currently live, you want
# backup-secrets.sh instead, not this.
#
# One thing it will NOT do by default: overwrite a container file that is NEWER
# than the copy in secrets/. That is never the intended direction - it means
# the container has changes secrets/ has not seen, and pushing would destroy
# them. It is not hypothetical: an OmniRoute proxy configured after the last
# backup was wiped exactly this way, while the older providers in the same
# database survived, which makes it look like a partial restore rather than an
# overwrite. Pass --force if you really do mean to roll the container back.
set -euo pipefail

FORCE=0
DRY_RUN=0
SEED_ONLY=0
for arg in "$@"; do
  case "$arg" in
    -f|--force)   FORCE=1 ;;
    -n|--dry-run) DRY_RUN=1 ;;
    --seed|--if-missing) SEED_ONLY=1 ;;
    -h|--help)
      echo "Usage: restore-secrets.sh [--seed] [--dry-run] [--force]"
      echo "  --seed     only populate missing files/uninitialized volumes (safe on up/rebuild)"
      echo "  --dry-run  show what would be pushed or skipped, change nothing"
      echo "  --force    push even where the container's copy is newer"
      exit 0 ;;
    *) echo "Unknown argument: $arg" >&2; exit 1 ;;
  esac
done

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

# Newest mtime anywhere under a path, in ONE `docker exec` per entry.
#
# The first cut of this guard ran `stat` per file. For the OmniRoute tree that
# is thousands of execs - minutes of wall clock, indistinguishable from a hang,
# on a script whose whole job is to be a quick safety check. Ask the container
# once instead, and for a directory ask for the newest file inside it rather
# than the directory's own mtime, which barely moves.
declare -A CONTAINER_MTIME=()
prime_container_mtimes() {
  local pair cp
  local -a paths=()
  for pair in "${SECRET_PATHS[@]}"; do
    cp="${pair%%:*}"
    paths+=("${cp%/}")
  done
  local mtime path
  while read -r mtime path; do
    [ -n "$path" ] && CONTAINER_MTIME["$path"]="$mtime"
  done < <(docker exec -u 0 "$CONTAINER" sh -c '
    for p in "$@"; do
      if [ -d "$p" ]; then
        n=$(find "$p" -type f -printf "%T@\n" 2>/dev/null | sort -rn | head -1)
        [ -n "$n" ] && echo "${n%%.*} $p"
      elif [ -f "$p" ]; then
        echo "$(stat -c %Y "$p") $p"
      fi
    done
  ' sh "${paths[@]}" 2>/dev/null)
}

# Same question on the host side. For gateway directories that have a live
# 60s scratchpad sync loop (omniroute, cliproxy), also check whether the
# scratchpad backup is newer than the secrets/ copy. If it is, use the
# scratchpad mtime so the clobber comparison is container-vs-scratchpad
# rather than container-vs-stale-secrets. This prevents a fresh container's
# startup mtime from silently blocking restore of a perfectly good backup.
SCRATCHPAD_BACKUP_MAP=(
  "omniroute/:${REPO_ROOT}/scratchpad/omniroute/backup"
  "cliproxy/:${REPO_ROOT}/scratchpad/cliproxy/backup"
  "aistudio2api/:${REPO_ROOT}/scratchpad/aistudio2api/backup"
  "geminiweb/:${REPO_ROOT}/scratchpad/gemini-web2api/backup"
  "gflow/:${REPO_ROOT}/scratchpad/gflow/backup"
  "qoder-cli/home/:${REPO_ROOT}/scratchpad/qoder-cli/backup/home"
  "qoder-ide/config/:${REPO_ROOT}/scratchpad/qoder-ide/backup/config"
  "qoder-ide/home/:${REPO_ROOT}/scratchpad/qoder-ide/backup/home"
  "trae-ide/config/:${REPO_ROOT}/scratchpad/trae/backup/config"
  "trae-ide/home/:${REPO_ROOT}/scratchpad/trae/backup/home"
  "openwork/config/:${REPO_ROOT}/scratchpad/openwork/backup/config"
  "openwork/home/:${REPO_ROOT}/scratchpad/openwork/backup/home"
  "openwork/server/:${REPO_ROOT}/scratchpad/openwork/backup/server"
  "openwork/opencode-config/:${REPO_ROOT}/scratchpad/openwork/backup/opencode-config"
  "openwork/opencode-data/:${REPO_ROOT}/scratchpad/openwork/backup/opencode-data"
  "openwork/keyrings/:${REPO_ROOT}/scratchpad/openwork/backup/keyrings"
  "t3-code/config/:${REPO_ROOT}/scratchpad/t3-code/backup/config"
  "t3-code/data/:${REPO_ROOT}/scratchpad/t3-code/backup/data"
)
host_newest_mtime() {
  local path="$1" rel_path="${2:-}" mtime
  if [ -d "$path" ]; then
    mtime="$(find "$path" -type f -printf '%T@\n' 2>/dev/null | sort -rn | head -1 | cut -d. -f1)"
  else
    mtime="$(stat -c %Y "$path" 2>/dev/null)"
  fi
  # For known gateway/app trees: also check the matching scratchpad backup
  # path (exact dir or subpath) and take the max mtime.
  if [ -n "$rel_path" ]; then
    local entry prefix sbdir sub sbpath sbm
    for entry in "${SCRATCHPAD_BACKUP_MAP[@]}"; do
      prefix="${entry%%:*}"
      if [ "$rel_path" = "$prefix" ] || [[ "$rel_path" == "$prefix"* ]]; then
        sbdir="${entry#*:}"
        sub="${rel_path#"$prefix"}"
        sub="${sub%/}"
        sbpath="${sbdir}${sub:+/$sub}"
        sbm=""
        if [ -d "$sbpath" ]; then
          sbm="$(find "$sbpath" -type f -printf '%T@\n' 2>/dev/null | sort -rn | head -1 | cut -d. -f1)"
        elif [ -f "$sbpath" ]; then
          sbm="$(stat -c %Y "$sbpath" 2>/dev/null)"
        fi
        if [ -n "$sbm" ] && { [ -z "$mtime" ] || [ "$sbm" -gt "$mtime" ]; }; then
          mtime="$sbm"
        fi
        break
      fi
    done
  fi
  echo "${mtime:-0}"
}

# Would pushing $2 (host) over $1 (container) lose work? Only if the container
# copy exists and is strictly newer. A missing container path is the normal
# fresh-container case and is always safe to fill in.
# $3 (optional) = secrets/-relative path, passed to host_newest_mtime for the
# scratchpad backup lookup on gateway directories.
# Pre-run snapshot for --seed guards (mirrors post_install.py).
A2A_ENV_BEFORE=0
KIMI_INIT_BEFORE=0
if [ "$SEED_ONLY" -eq 1 ]; then
  docker exec "$CONTAINER" test -f /home/vscode/.aistudio2api/.env 2>/dev/null && A2A_ENV_BEFORE=1 || true
  if docker exec "$CONTAINER" sh -c 'test -f /home/vscode/.kimi-code/device_id || test -f /home/vscode/.kimi-code/config.toml' 2>/dev/null; then
    KIMI_INIT_BEFORE=1
  fi
fi

would_clobber_newer() {
  if [ "$SEED_ONLY" -eq 1 ]; then
    local p="${1%/}" rel="${3:-}"
    local norm="${rel%/}"
    if [ "$norm" = "aistudio2api/auth" ] && [ "$A2A_ENV_BEFORE" -eq 1 ]; then
      return 0
    fi
    if { [ "$norm" = "kimi/credentials" ] || [ "$norm" = "kimi/workspace-trust" ]; } && [ "$KIMI_INIT_BEFORE" -eq 1 ]; then
      return 0
    fi
    [ -n "${CONTAINER_MTIME[$p]:-}" ] && return 0
    return 1
  fi
  [ "$FORCE" -eq 1 ] && return 1
  local cm="${CONTAINER_MTIME[${1%/}]:-}"
  [ -n "$cm" ] || return 1
  local hm
  hm="$(host_newest_mtime "$2" "${3:-}")"
  [ "$cm" -gt "$hm" ]
}

prime_container_mtimes


# Services that hold a restored path open while they run.
#
# This is the genuinely dangerous part of pushing into a live container:
# `docker cp` truncates and rewrites the SAME inode, so a running server's file
# descriptor, page cache and (for SQLite) the -shm WAL index all still describe
# the database that used to be there. Its own -wal still holds committed frames
# referencing the old page images, and the next checkpoint writes them into the
# new file. That is corruption, not a stale read.
#
# omniroute-ctl.sh restore already gets this right - stop, replace, relaunch -
# so delegate to the owner rather than reimplementing it here.
#
#   <container path the service owns>:<ctl script inside the container>
SERVICE_OWNERS=(
  "/home/vscode/.omniroute:/workspace/scripts/omniroute-ctl.sh"
  "/home/vscode/.cli-proxy-api:/workspace/scripts/cliproxy-ctl.sh"
  "/home/vscode/.aistudio2api:/workspace/scripts/aistudio2api-ctl.sh"
  "/home/vscode/.geminiweb:/workspace/scripts/geminiweb-ctl.sh"
  "/home/vscode/.gflow:/workspace/scripts/gflow-ctl.sh"
  "/home/vscode/.config/Qoder:/workspace/scripts/qoder-ide-ctl.sh"
  "/home/vscode/.qoder:/workspace/scripts/qoder-ide-ctl.sh"
  "/home/vscode/.config/Trae:/workspace/scripts/trae-ide-ctl.sh"
  "/home/vscode/.config/com.differentai.openwork:/workspace/scripts/openwork-ctl.sh"
  "/home/vscode/.config/openwork:/workspace/scripts/openwork-ctl.sh"
  "/home/vscode/.openwork:/workspace/scripts/openwork-ctl.sh"
  "/home/vscode/.config/opencode:/workspace/scripts/openwork-ctl.sh"
  "/home/vscode/.local/share/opencode:/workspace/scripts/openwork-ctl.sh"
  "/home/vscode/.config/t3code-v2:/workspace/scripts/t3-code-ctl.sh"
  "/home/vscode/.t3:/workspace/scripts/t3-code-ctl.sh"
  "/var/lib/sentinel:/workspace/.devcontainer/sentinel/sentinel.sh"
)

is_root_secret_path() {
  [[ "$1" == /var/lib/sentinel || "$1" == /var/lib/sentinel/* ]]
}

docker_exec_for_path() {
  local p="$1"; shift
  if is_root_secret_path "$p"; then
    docker exec -u 0 "$CONTAINER" "$@"
  else
    docker exec "$CONTAINER" "$@"
  fi
}

STOPPED_SERVICES=()

# The ctl script owning a container path, or nothing.
owner_ctl_for() {
  local p="${1%/}" e root
  for e in "${SERVICE_OWNERS[@]}"; do
    root="${e%%:*}"
    if [ "$p" = "$root" ] || [[ "$p" == "$root"/* ]]; then
      echo "${e#*:}"
      return 0
    fi
  done
  return 0
}

# Stop a service once, remembering it so the EXIT trap can bring it back.
stop_owner() {
  local ctl="$1" s
  for s in ${STOPPED_SERVICES[@]+"${STOPPED_SERVICES[@]}"}; do
    [ "$s" = "$ctl" ] && return 0
  done
  docker exec "$CONTAINER" test -x "$ctl" 2>/dev/null || return 0
  echo "  [service] stopping $(basename "$ctl" .sh) - it holds these files open"
  if [ "$ctl" = "/workspace/.devcontainer/sentinel/sentinel.sh" ]; then
    docker exec -u 0 "$CONTAINER" "$ctl" stop >/dev/null 2>&1 || true
  else
    docker exec "$CONTAINER" "$ctl" stop >/dev/null 2>&1 || true
  fi
  STOPPED_SERVICES+=("$ctl")
}

# Always bring back whatever we stopped - on success, on error, on Ctrl-C. A
# half-finished restore must never be the reason the gateway stays down.
restart_stopped_services() {
  local s
  for s in ${STOPPED_SERVICES[@]+"${STOPPED_SERVICES[@]}"}; do
    echo "  [service] starting $(basename "$s" .sh)"
    if [ "$s" = "/workspace/.devcontainer/sentinel/sentinel.sh" ]; then
      docker exec -u 0 "$CONTAINER" "$s" start >/dev/null 2>&1 \
        || echo "  [service] WARNING: '$s start' failed - start it by hand" >&2
    else
      docker exec "$CONTAINER" "$s" start >/dev/null 2>&1 \
        || echo "  [service] WARNING: '$s start' failed - start it by hand" >&2
    fi
  done
  STOPPED_SERVICES=()
}
# EXIT alone is not enough: bash does not reliably run an EXIT trap when the
# script is killed by an untrapped SIGINT, and Ctrl-C in the middle of a
# restore is exactly when you most want the gateway back. The handler clears
# its own list, so running it twice is a no-op.
trap 'restart_stopped_services; exit 130' INT
trap 'restart_stopped_services; exit 143' TERM
trap restart_stopped_services EXIT

# secrets/ no longer carries -wal/-shm (backup-secrets.sh takes a checkpointed
# sqlite3 ".backup" instead). The container may still have the old ones lying
# beside the database we just replaced, and replaying that WAL onto a different
# file is precisely the corruption above. Drop them while the owner is stopped.
drop_stale_wal() {
  docker exec "$CONTAINER" find "${1%/}" -type f \( \
    -name '*.sqlite' -o -name '*.sqlite3' -o -name '*.vscdb' -o -name '*.db' -o -name 'Cookies' \
    \) -exec sh -c 'for db in "$@"; do rm -f "$db-wal" "$db-shm"; done' sh {} + 2>/dev/null || true
}

stage_filtered_dir() {
  local src_dir="$1" dst_dir="$2" ex sfx
  cp -a "$src_dir/." "$dst_dir/"
  for ex in ${SECRET_EXCLUDED_DIRS[@]+"${SECRET_EXCLUDED_DIRS[@]}"}; do
    if [[ "$ex" == */* ]]; then
      find "$dst_dir" -type d -path "*/$ex" -exec rm -rf {} + 2>/dev/null || true
    else
      find "$dst_dir" -type d -name "$ex" -exec rm -rf {} + 2>/dev/null || true
    fi
  done
  for sfx in ${SECRET_EXCLUDED_SUFFIXES[@]+"${SECRET_EXCLUDED_SUFFIXES[@]}"}; do
    find "$dst_dir" -type f -name "*$sfx" -delete 2>/dev/null || true
  done
  find "$dst_dir" -depth -mindepth 1 -type d -empty -delete 2>/dev/null || true
}

pushed=0
skipped=0
for pair in "${SECRET_PATHS[@]}"; do
  container_path="${pair%%:*}"
  rel_path="${pair#*:}"
  # sentinel-env-sync.py owns /var/lib/sentinel/sentinel.env below so snapshot
  # values and current host shell env vars are merged atomically.
  if [ "$container_path" = "/var/lib/sentinel/sentinel.env" ]; then
    continue
  fi
  src="$SECRETS_DIR/$rel_path"
  if [[ "$container_path" == */ ]]; then
    # Directory entry: push the whole tree in, overwriting matching files.
    dir_src="$SECRETS_DIR/${rel_path%/}"
    if [ -d "$dir_src" ]; then
      # Check the tree as a unit. Half-pushing a directory is worse than not
      # pushing it - a SQLite database restored beside newer siblings is
      # exactly the inconsistent state this guard exists to prevent.
      if would_clobber_newer "${container_path%/}" "$dir_src" "$rel_path"; then
        echo "  SKIPPED ${rel_path%/}/ - the container's tree is newer than secrets/ (and scratchpad backup)"
        echo "          Capture it first: devc backup-secrets     Roll back anyway: --force"
        skipped=$((skipped + 1))
        continue
      fi
      stage_dir="$(mktemp -d)"
      stage_filtered_dir "$dir_src" "$stage_dir"
      if [ "${container_path%/}" = "/var/lib/sentinel/creds" ]; then
        rm -rf "$stage_dir/ui.token" "$stage_dir/ca"
        if [ -z "$(find "$stage_dir" -type f -print -quit 2>/dev/null)" ]; then
          rm -rf "$stage_dir"
          continue
        fi
      fi
      if [ "$DRY_RUN" -eq 1 ]; then
        rm -rf "$stage_dir"
        echo "  would push ${rel_path%/}/ -> $container_path (dir)"
        pushed=$((pushed + 1))
        continue
      fi
      ctl="$(owner_ctl_for "$container_path")"
      [ -n "$ctl" ] && stop_owner "$ctl"
      docker_exec_for_path "$container_path" mkdir -p "${container_path%/}"
      docker cp "$stage_dir/." "$CONTAINER:${container_path%/}"
      rm -rf "$stage_dir"
      if is_root_secret_path "$container_path"; then
        docker exec -u 0 "$CONTAINER" sh -c '
          chown -R 0:0 "$1"
          chmod 700 /var/lib/sentinel
          if [ "$1" = "/var/lib/sentinel/creds" ]; then
            chmod 700 "$1"
            find "$1" -maxdepth 1 -type f -exec chmod 600 {} +
          else
            chmod -R go-w "$1"
          fi
        ' sh "${container_path%/}" 2>/dev/null || true
      else
        drop_stale_wal "${container_path%/}"
        # Single-file entries below land as 600 (700 if the file is executable -
        # never strip the x bit from a binary). Same for a tree via go-rwX: the
        # mode comes from whatever the file had on the host, and a hand-copied
        # token arrives world-readable more often than not.
        docker exec "$CONTAINER" chmod -R go-rwX "${container_path%/}" 2>/dev/null || true
      fi
      echo "  pushed ${rel_path%/}/ -> $container_path (dir)"
      pushed=$((pushed + 1))
    fi
  elif [ -f "$src" ]; then
    if would_clobber_newer "$container_path" "$src" "$rel_path"; then
      echo "  SKIPPED $rel_path - the container's copy is newer"
      skipped=$((skipped + 1))
      continue
    fi
    if [ "$DRY_RUN" -eq 1 ]; then
      echo "  would push $rel_path -> $container_path"
      pushed=$((pushed + 1))
      continue
    fi
    ctl="$(owner_ctl_for "$container_path")"
    [ -n "$ctl" ] && stop_owner "$ctl"
    docker_exec_for_path "$container_path" mkdir -p "$(dirname "$container_path")"
    docker cp "$src" "$CONTAINER:$container_path"
    if is_root_secret_path "$container_path"; then
      docker exec -u 0 "$CONTAINER" sh -c '
        chown 0:0 "$1"
        chmod 700 /var/lib/sentinel
        case "$1" in
          /var/lib/sentinel/config.yaml|/var/lib/sentinel/sentinel.env|/var/lib/sentinel/creds/*)
            chmod 600 "$1" ;;
          *)
            chmod 644 "$1" ;;
        esac
      ' sh "$container_path" 2>/dev/null || true
    else
      case "$(basename "$container_path")" in
        *.sqlite|*.sqlite3|*.vscdb|*.db|Cookies)
          docker exec "$CONTAINER" rm -f "$container_path-wal" "$container_path-shm" 2>/dev/null || true ;;
      esac
      if docker exec "$CONTAINER" test -x "$container_path" 2>/dev/null; then
        docker exec "$CONTAINER" chmod 700 "$container_path" 2>/dev/null || true
      else
        docker exec "$CONTAINER" chmod 600 "$container_path" 2>/dev/null || true
      fi
    fi
    echo "  pushed $rel_path -> $container_path"
    pushed=$((pushed + 1))
  fi
done

# Merge/restore Glassgate custom AI & runtime env vars into /var/lib/sentinel/sentinel.env
if [ -f "$REPO_ROOT/scripts/sentinel-env-sync.py" ]; then
  env_sync_args=(restore --container "$CONTAINER" --secrets-dir "$SECRETS_DIR" --report-changed)
  [ "$FORCE" -eq 1 ] && env_sync_args+=(--force)
  if [ "$DRY_RUN" -eq 1 ]; then
    env_probe_out="$(python3 "$REPO_ROOT/scripts/sentinel-env-sync.py" "${env_sync_args[@]}" --dry-run)"
    if grep -q '^SENTINEL_ENV_CHANGED=1$' <<<"$env_probe_out"; then
      printf '%s\n' "$env_probe_out" | grep -v '^SENTINEL_ENV_CHANGED=1$'
      pushed=$((pushed + 1))
    fi
  else
    env_probe_out="$(python3 "$REPO_ROOT/scripts/sentinel-env-sync.py" "${env_sync_args[@]}" --dry-run)"
    if grep -q '^SENTINEL_ENV_CHANGED=1$' <<<"$env_probe_out"; then
      stop_owner "/workspace/.devcontainer/sentinel/sentinel.sh"
      env_apply_out="$(python3 "$REPO_ROOT/scripts/sentinel-env-sync.py" "${env_sync_args[@]}")"
      printf '%s\n' "$env_apply_out" | grep -v '^SENTINEL_ENV_CHANGED=1$' || true
      pushed=$((pushed + 1))
    fi
  fi
fi

if [ "$pushed" -eq 0 ] && [ "$skipped" -gt 0 ]; then
  echo
  echo "Nothing pushed: every entry is newer in the container than in secrets/."
  echo "That is the normal state after you have been working - the container is"
  echo "ahead. Capture it with 'devc backup-secrets'; use --force only to roll back."
  exit 0
elif [ "$pushed" -eq 0 ]; then
  echo "Nothing to push - secrets/ is empty. Run backup-secrets.sh first, or hand-edit a file there."
  exit 0
fi

# Claude decides whether to show the first-run wizard from hasCompletedOnboarding,
# and that flag lives in the same .claude.json we just overwrote. The backup is
# taken from a container that never had it set, so restoring is precisely what
# brings the "Select login method" prompt back - valid credentials and all.
# Re-assert it after every push.
if [ "$DRY_RUN" -eq 1 ]; then
  echo
  echo "[dry run] nothing was changed."
  exit 0
fi

docker exec "$CONTAINER" python3 - <<'PY' 2>/dev/null || true
import json, os
from pathlib import Path
cfg = Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home())))
for f in {cfg / ".claude.json", Path.home() / ".claude.json"}:
    if not f.exists():
        continue
    try:
        d = json.loads(f.read_text())
    except json.JSONDecodeError:
        continue
    if d.get("hasCompletedOnboarding") is not True:
        d["hasCompletedOnboarding"] = True
        f.write_text(json.dumps(d, indent=2) + "\n")
        print(f"  marked onboarding complete: {f}")
PY

echo
echo "[+] Done ($pushed entr(y/ies) pushed, $skipped skipped as newer in the container)."
echo "    The gateways were stopped around their own files and started again, so"
echo "    they are already running on the restored state. multica is not, and"
echo "    caches credentials in its daemon:"
echo "      docker exec $CONTAINER multica daemon restart"
echo "    Kimi and Grok read their config per invocation, so a restored login is"
echo "    live for the next 'kimi' / 'grok' - but a session already open keeps the"
echo "    old one. Their own snapshot loops are separate:"
echo "      docker exec $CONTAINER /workspace/scripts/kimi-ctl.sh backup"
echo "      docker exec $CONTAINER /workspace/scripts/grok-ctl.sh backup"
