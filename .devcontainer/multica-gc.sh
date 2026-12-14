#!/bin/bash
# Delete stale multica runtime registrations. Runs inside the container, from
# startup.sh, just after the daemon comes up.
#
# Every container generation used to register a fresh pair of runtimes, because
# the runtime name is derived from the device name and that defaulted to the
# container hostname - a new random ID on every rebuild. Setting
# MULTICA_DAEMON_DEVICE_NAME (see devcontainer.json) makes the daemon reuse the
# same records instead, so this is now mostly a safety net plus a way to clear
# what earlier rebuilds left behind.
#
# Safety: by default this only touches runtimes whose device matches THIS
# sandbox's device name. Deleting every offline runtime would be wrong if you
# also run multica on a laptop or another host - those are legitimately offline
# most of the time, and they are not ours to remove. --all-offline exists for
# the one-off cleanup of pre-existing junk, and says what it's doing.
set -uo pipefail

DEVICE_NAME="${MULTICA_DAEMON_DEVICE_NAME:-$(hostname)}"
DRY_RUN=0
ALL_OFFLINE=0
CASCADE=0
for a in "$@"; do
  case "$a" in
    --dry-run)     DRY_RUN=1 ;;
    --all-offline) ALL_OFFLINE=1 ;;
    --cascade)     CASCADE=1 ;;
    -h|--help)
      echo "Usage: multica-gc.sh [--dry-run] [--all-offline] [--cascade]"
      echo "  default       remove offline runtimes belonging to '$DEVICE_NAME'"
      echo "  --all-offline remove every offline runtime, including other machines'"
      echo "  --cascade     also remove runtimes with agents still bound to them,"
      echo "                archiving those agents and cancelling their tasks"
      exit 0 ;;
  esac
done

command -v multica >/dev/null 2>&1 || exit 0
multica daemon status >/dev/null 2>&1 || exit 0   # nothing to talk to

LIST=$(multica runtime list --output json 2>/dev/null) || exit 0
[ -n "$LIST" ] || exit 0

# device_info is "<device> · <version>"; the part before the separator is what
# the daemon registered as the device.
#
# The JSON goes via a temp file rather than a pipe because the Python itself
# comes in on stdin as a quoted heredoc - which is worth it, since escaping
# quotes inside an inline `python3 -c` string is how this silently matched
# nothing the first time.
LISTFILE=$(mktemp)
trap 'rm -f "$LISTFILE"' EXIT
printf '%s' "$LIST" > "$LISTFILE"

VICTIMS=$(DEVICE="$DEVICE_NAME" ALL="$ALL_OFFLINE" LISTFILE="$LISTFILE" python3 - <<'PY'
import json, os, sys

device = os.environ["DEVICE"]
want_all = os.environ["ALL"] == "1"
try:
    with open(os.environ["LISTFILE"]) as fh:
        rows = json.load(fh)
except (OSError, json.JSONDecodeError):
    sys.exit(0)

for r in rows:
    if r.get("status") != "offline":
        continue
    info = (r.get("device_info") or "").split("\u00b7")[0].strip()
    if want_all or info == device:
        print("\t".join([r["id"], r.get("name") or "?", info or "?"]))
PY
)

[ -n "$VICTIMS" ] || exit 0

COUNT=$(printf '%s\n' "$VICTIMS" | wc -l | tr -d ' ')
if [ "$DRY_RUN" -eq 1 ]; then
  echo "[multica-gc] would delete $COUNT stale runtime(s):"
  printf '%s\n' "$VICTIMS" | while IFS=$'\t' read -r id name info; do
    echo "    $name  ($info)  $id"
  done
  exit 0
fi

echo "[multica-gc] removing $COUNT stale runtime(s)"
DELETE_ARGS=()
# Deleting a runtime that still has agents bound archives those agents and
# cancels their queued tasks, so that stays opt-in: by default such a runtime
# is reported and left alone rather than quietly taking work with it.
[ "$CASCADE" -eq 1 ] && DELETE_ARGS+=(--cascade)

printf '%s\n' "$VICTIMS" | while IFS=$'\t' read -r id name info; do
  if multica runtime delete "$id" "${DELETE_ARGS[@]}" >/dev/null 2>&1; then
    echo "    removed $name ($info)"
  else
    echo "    kept $name ($info) - has agents bound; re-run with --cascade to force"
  fi
done
