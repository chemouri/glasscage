#!/usr/bin/env bash
# docker-root-ctl.sh - move the container storage of Docker and/or Podman to an
# external USB drive, and back to the system disk. Host-wide and self-contained:
# it knows nothing about any project (copy it next to reclaim_disk.sh if you like).
#
# Run it with NO arguments: an interactive wizard shows where your engines store
# their data now, lists the USB drives, and walks the whole switch step by step
# (pick drive -> checks -> plan -> ONE confirm -> do it -> verify -> guard).
#
# Scripting subcommands (same code the wizard uses):
#   list                   USB partitions with filesystem, size, free space, UUID
#   select                 pick the target partition; remembered by UUID, so a
#                          /dev/sdX rename after re-plugging does not matter
#   status                 per engine: current root, driver, size, USB state, guard
#   to-usb                 move the selected engines to the USB drive
#   to-system              move them back to the system disk
#   install-guard          unplug-guard: at engine start use the USB root only if
#                          the drive is present, else the system root
#   guard                  show what the guard would decide right now
#   volumes-internal       (docker) move the named volumes - databases, credentials - from the
#                          USB to the internal disk, behind a symlink; the recommended layout
#   safe-eject             stop the containers and Docker, sync, unmount and power the drive off
#   recover-network        restart running containers whose veth was severed by a USB disconnect
#   check-network          exit 0 when all running containers have a valid IP
#
# Options: --dry-run|-n    print every action, change nothing
#          --yes|-y        answer yes to questions, EXCEPT the final "stop the engine"
#          --engine E      docker | podman | podman_root | all   (default: all detected)
#          --podman        shorthand: also include podman (rootless)
#          --fresh         never copy the image store, only the volumes (see below)
#          --volumes-on-usb  keep the named volumes on the drive too (default: they stay on
#                          the internal disk, see "Volumes" below)
#   env:   DRC_ASSUME=yes  same as --yes.   DOCKER_ROOT_CTL_CONF=path  config file
#
# Engines: docker (system daemon, data-root in /etc/docker/daemon.json), podman
# (rootless, ~/.config/containers/storage.conf), podman_root (rootful,
# /etc/containers/storage.conf; only detected when /var/lib/containers/storage exists).
#
# What is copied. NAMED VOLUMES ARE ALWAYS CARRIED (databases, credentials): they are
# plain directories, independent of the storage driver, so they are recreated on the
# new root (same name, labels, options) and their data is rsynced across. Images and
# containers are copied only when the storage driver stays the same and the target is
# empty (docker overlay2 -> overlay2). When the driver changes (this host: btrfs ->
# overlay2 on an ext4/xfs drive) they are NOT copied: images are re-pulled/rebuilt.
# Layers of one driver are unreadable by another, so copying them would give a broken
# root. Volumes are checked after the move (volume list + size, before vs after).
#
# Volumes (docker): by default the named volumes - your databases and credentials, usually
# small - stay on the INTERNAL disk (/var/lib/docker-volumes-internal, or VOLUMES_DIR in the
# conf): <usb>/docker-root/volumes is a symlink to it. Only images and containers, which are
# rebuildable, live on the drive, so pulling the drive out can never corrupt a database.
#
# Safety: nothing is ever formatted or deleted. Data goes into a subdirectory of the
# drive (docker-root/, podman-root/, podman-rootful-root/), so files already on the
# drive are untouched. The OLD root is left as it is; "switch back" is therefore a
# repoint plus a volume sync, and you free the old space by hand when happy.
#
# Unplug-guard (recommended, installed as part of the first switch, BEFORE it): (1) makes an
# engine fall back to the system disk when the saved drive is missing at start, and (2) stops
# Docker when the drive disappears while it runs (a small systemd unit bound to the drive's
# device). HONEST LIMIT: a sudden yank cannot be made safe - Docker is stopped, but data not
# yet written is lost; that limits the damage, it does not make it zero. A clean eject is
# refused by the kernel while containers use the drive: use 'safe-eject'. Docker / rootful
# podman: checked at every engine start. Rootless podman: needs no root - a systemd --user
# timer (every 45s while logged in, 5s after login) rewrites graphroot; it never repoints
# under a running container and does not shadow the podman binary (optional helper:
# podman-guard-run). Residual gap: a podman call between unplug and the next check errors
# out (missing graphroot) - it loses nothing. The wizard shows the guard state per engine.
#
# Stopping docker stops every container (gateways, agents, databases); the script
# lists them and asks once, even with --yes.
set -uo pipefail

CONF="${DOCKER_ROOT_CTL_CONF:-$HOME/.config/docker-root-ctl.conf}"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/docker-root-ctl"
DAEMON_JSON="/etc/docker/daemon.json"
GUARD_BIN="/usr/local/sbin/docker-root-guard"
DOCKER_DROPIN="/etc/systemd/system/docker.service.d/usb-dataroot.conf"
WATCH_UNIT="/etc/systemd/system/docker-root-watch.service"
PODMAN_ROOT_UNIT="/etc/systemd/system/podman-root-guard.service"
PODMAN_USER_UNIT="$HOME/.config/systemd/user/podman-root-guard.service"
ASSUMED_MBPS=60          # only for the "how long-ish" estimate

DRY_RUN=false; ASSUME_YES=false; FRESH=false; VOLS_INTERNAL=true; VOLS_FLAG_SET=false
[[ "${DRC_ASSUME:-}" =~ ^(1|yes|true)$ ]] && ASSUME_YES=true
CMD=""; ENGINE_OPT=""
SEL_ENGINES=(); SEL_UUID=""; MNT=""; KEEPALIVE=""; CRITICAL=""; CARRY_FAILS=0

if [[ -t 1 ]]; then
  B=$'\e[1m'; DIM=$'\e[2m'; GRN=$'\e[32m'; YLW=$'\e[33m'; CYN=$'\e[36m'; RED=$'\e[31m'; RST=$'\e[0m'
else
  B=; DIM=; GRN=; YLW=; CYN=; RED=; RST=
fi
section() { printf '\n%s== %s ==%s\n' "$B$CYN" "$1" "$RST"; }
note()    { printf '%s  %s%s\n' "$DIM" "$1" "$RST"; }
say()     { printf '  %s\n' "$1"; }
ok()      { printf '%s  ok %s%s\n' "$GRN" "$1" "$RST"; }
warn()    { printf '%s  ! %s%s\n' "$YLW" "$1" "$RST"; }
die()     { printf '%s  x %s%s\n' "$RED" "$1" "$RST" >&2; exit 1; }
have()    { command -v "$1" >/dev/null 2>&1; }
human()   { [[ "${1:-}" =~ ^[0-9]+$ ]] || { echo "unknown"; return; }; numfmt --to=iec --suffix=B "$1" 2>/dev/null || echo "${1}B"; }

cleanup() { [[ -n "$KEEPALIVE" ]] && kill "$KEEPALIVE" 2>/dev/null; }
on_int() {
  cleanup
  [[ -n "$CRITICAL" ]] && printf '\n%s  ! Interrupted while %s was stopped/being switched. Check with: %s status ; restart with: sudo systemctl start docker (podman needs nothing).%s\n' "$YLW" "$CRITICAL" "$0" "$RST"
  exit 130
}
trap cleanup EXIT
trap on_int INT TERM

# Root for reads (du/ls on root-owned dirs): sudo only if it needs no password.
priv() { if [[ $EUID -eq 0 ]]; then "$@"; else sudo -n "$@"; fi; }

# Run (or, with --dry-run, print) a mutating command; run_sudo needs root.
run() {
  if $DRY_RUN; then printf '  %s[dry-run]%s %s\n' "$YLW" "$RST" "$*"; return 0; fi
  printf '  %s$ %s%s\n' "$DIM" "$*" "$RST"; "$@"
}
run_sudo() {
  if [[ $EUID -eq 0 ]]; then run "$@"; return; fi
  if $DRY_RUN; then printf '  %s[dry-run]%s sudo %s\n' "$YLW" "$RST" "$*"; return 0; fi
  printf '  %s$ sudo %s%s\n' "$DIM" "$*" "$RST"; sudo "$@"
}

# Ask for the sudo password ONCE up front and keep it alive for long rsyncs.
need_root() {
  if $DRY_RUN; then note "[dry-run] would ask for sudo once here"; return 0; fi
  [[ $EUID -eq 0 ]] && return 0
  have sudo || die "root is needed but sudo is not installed - nothing was changed"
  note "Root is needed (mount, engine stop/start, config files). Asking once:"
  sudo -v || die "root not obtainable - nothing was changed"
  ( while kill -0 "$$" 2>/dev/null; do sudo -n true 2>/dev/null; sleep 50; done ) &
  KEEPALIVE=$!
}

confirm() { # confirm "question" [always]   -> 'always' ignores --yes (still auto in dry-run)
  local q="$1" always="${2:-}" a
  if $DRY_RUN; then note "[dry-run] auto-confirm: $q"; return 0; fi
  if $ASSUME_YES && [[ -z "$always" ]]; then return 0; fi
  if have whiptail && [[ -t 0 && -t 1 ]]; then whiptail --title "docker-root-ctl" --yesno "$q" 16 76; return $?; fi
  read -r -p "  ? $q [y/N] " a || return 1
  [[ "$a" =~ ^[Yy]$ ]]
}

confirm_yes() { # like confirm, but the default answer is YES (Enter accepts); --yes and dry-run also accept
  local q="$1" a
  if $DRY_RUN; then note "[dry-run] auto-confirm: $q"; return 0; fi
  if $ASSUME_YES; then return 0; fi
  if have whiptail && [[ -t 0 && -t 1 ]]; then whiptail --title "docker-root-ctl" --yesno "$q" 16 76; return $?; fi
  read -r -p "  ? $q [Y/n] " a || return 1
  [[ -z "$a" || "$a" =~ ^[Yy]$ ]]
}

menu() { # menu TITLE PROMPT tag label [tag label]...  -> echoes the chosen tag
  local title="$1" prompt="$2" i t a; shift 2
  local -a tags=() labels=()
  while (($#)); do tags+=("$1"); labels+=("$2"); shift 2; done
  if have whiptail && [[ -t 0 && -t 1 ]]; then
    local args=()
    for i in "${!tags[@]}"; do args+=("${tags[$i]}" "${labels[$i]}"); done
    whiptail --title "$title" --menu "$prompt" 22 110 10 "${args[@]}" 3>&1 1>&2 2>&3
    return $?
  fi
  printf '\n%s%s%s\n  %s\n' "$B" "$title" "$RST" "$prompt" >&2
  for i in "${!tags[@]}"; do printf '    %s) %s\n' "${tags[$i]}" "${labels[$i]}" >&2; done
  read -r -p "  choice: " a || return 1
  for t in "${tags[@]}"; do [[ "$a" == "$t" ]] && { echo "$a"; return 0; }; done
  warn "not a valid choice: '$a'" >&2; return 1
}

# ---- config -------------------------------------------------------------------
conf_get() { [[ -f "$CONF" ]] && sed -n "s/^$1=//p" "$CONF" | tail -1; }
conf_set() {
  $DRY_RUN && { note "[dry-run] would set $1=$2 in $CONF"; return 0; }
  mkdir -p "$(dirname "$CONF")"; touch "$CONF"
  grep -v "^$1=" "$CONF" > "$CONF.tmp" || true
  printf '%s=%s\n' "$1" "$2" >> "$CONF.tmp"; mv "$CONF.tmp" "$CONF"
}

# ---- engines -------------------------------------------------------------------
eng_label()  { case $1 in docker) echo "Docker";; podman) echo "Podman (rootless, $USER)";; podman_root) echo "Podman (rootful)";; esac; }
eng_key()    { echo "ACTIVE_${1^^}"; }
eng_subdir() { case $1 in docker) echo docker-root;; podman) echo podman-root;; podman_root) echo podman-rootful-root;; esac; }
eng_system_root() { case $1 in docker) echo /var/lib/docker;; podman) echo "$HOME/.local/share/containers/storage";; podman_root) echo /var/lib/containers/storage;; esac; }
eng_storage_conf(){ case $1 in podman) echo "$HOME/.config/containers/storage.conf";; podman_root) echo /etc/containers/storage.conf;; esac; }
eng_installed() { case $1 in docker) have docker;; podman) have podman;; podman_root) have podman && [[ -d /var/lib/containers/storage ]];; esac; }

ecli() { local e="$1"; shift
  case $e in
    docker) docker "$@";;
    podman) podman "$@";;
    podman_root) if [[ $EUID -eq 0 ]]; then podman "$@"; else sudo -n podman "$@"; fi;;
  esac
}
eng_up() { ecli "$1" info >/dev/null 2>&1; }
eng_root_now() {
  local e="$1" r=""
  case $e in
    docker) r=$(docker info -f '{{.DockerRootDir}}' 2>/dev/null)
            [[ -z "$r" && -f "$DAEMON_JSON" ]] && r=$(jq -r '."data-root" // empty' "$DAEMON_JSON" 2>/dev/null) ;;
    *)      r=$(ecli "$e" info -f '{{.Store.GraphRoot}}' 2>/dev/null)
            [[ -z "$r" ]] && r=$(sed -n 's/^graphroot *= *"\(.*\)"/\1/p' "$(eng_storage_conf "$e")" 2>/dev/null | tail -1) ;;
  esac
  echo "${r:-$(eng_system_root "$e")}"
}
eng_driver_now() {
  case $1 in docker) docker info -f '{{.Driver}}' 2>/dev/null || echo "?";;
             *)      ecli "$1" info -f '{{.Store.GraphDriverName}}' 2>/dev/null || echo "?";; esac
}
eng_running() { # one "name (image)" per line
  case $1 in docker) ecli "$1" ps --format '{{.Names}} ({{.Image}})' 2>/dev/null;;
             *)      ecli "$1" ps --format '{{.Names}} ({{.Image}})' 2>/dev/null;; esac
}

detect_engines() { local e; for e in docker podman podman_root; do eng_installed "$e" && echo "$e"; done; }

# Engines the current command works on: --engine, else every detected one.
resolve_engines() {
  SEL_ENGINES=()
  local e
  case "$ENGINE_OPT" in
    "")  mapfile -t SEL_ENGINES < <(detect_engines) ;;
    all) mapfile -t SEL_ENGINES < <(detect_engines) ;;
    docker|podman|podman_root) eng_installed "$ENGINE_OPT" || die "engine '$ENGINE_OPT' is not installed here"; SEL_ENGINES=("$ENGINE_OPT") ;;
    *) die "unknown engine '$ENGINE_OPT' (docker | podman | podman_root | all)" ;;
  esac
  ((${#SEL_ENGINES[@]})) || die "no container engine found (docker / podman not installed)"
}

# ---- filesystems, sizes -------------------------------------------------------
path_fs() { local p="$1"; while [[ ! -e "$p" && "$p" != / ]]; do p="$(dirname "$p")"; done; findmnt -no FSTYPE -T "$p" 2>/dev/null | head -1; }
fs_ok()   { case "$1" in ext4|btrfs|xfs) return 0;; *) return 1;; esac; }
fs_driver() { case "$1" in btrfs) echo btrfs;; ext4|xfs) echo overlay2;; *) echo "?";; esac; }
free_bytes() { local p="$1"; while [[ ! -e "$p" && "$p" != / ]]; do p="$(dirname "$p")"; done; df -B1 --output=avail "$p" 2>/dev/null | tail -1 | tr -d ' '; }
dir_bytes() { local n; n=$(priv du -sxb "$1" 2>/dev/null) || n=$(du -sxb "$1" 2>/dev/null) || n=""; echo "${n%%[[:space:]]*}"; }
dir_empty() { [[ ! -d "$1" ]] || [[ -z "$(priv ls -A "$1" 2>/dev/null)" ]]; }
eta() { local b="${1:-}"; [[ "$b" =~ ^[0-9]+$ ]] || { echo "unknown"; return; }
  local m=$(( b / 1048576 / ASSUMED_MBPS / 60 )); (( m < 1 )) && echo "under a minute" || echo "about $m min at $ASSUMED_MBPS MB/s (a USB-3 SSD is often 3x faster)"; }

# ---- USB devices, always addressed by UUID ---------------------------------------
usb_partitions() { # name|fstype|size|label|uuid|mountpoint
  lsblk -rnpo NAME,TYPE,TRAN,FSTYPE,SIZE,LABEL,UUID,MOUNTPOINT,PKNAME 2>/dev/null |
  python3 -c '
import sys
rows = [l.rstrip("\n").split(" ") for l in sys.stdin]
def unesc(s): return s.encode().decode("unicode_escape") if "\\x" in s else s
tran = {r[0]: r[2] for r in rows if len(r) >= 9 and r[2]}
for r in rows:
    if len(r) < 9 or r[1] not in ("part", "disk"): continue
    if r[2] != "usb" and tran.get(r[8]) != "usb": continue
    if not r[3] or not r[6]: continue
    print("|".join(unesc(x) for x in (r[0], r[3], r[4], r[5] or "-", r[6], r[7] or "-")))
'
}
dev_for_uuid()    { lsblk -rnpo NAME,UUID 2>/dev/null | awk -v u="$1" '$2==u{print $1; exit}'; }
mount_for_uuid()  { local d; d="$(dev_for_uuid "$1")"; [[ -n "$d" ]] && findmnt -rno TARGET "$d" 2>/dev/null | head -1; }
fstype_for_uuid() { local d; d="$(dev_for_uuid "$1")"; [[ -n "$d" ]] && lsblk -rnpo FSTYPE "$d" 2>/dev/null | head -1; }
uuid_desc() { local d; d="$(dev_for_uuid "$1")"; echo "$d  $(fstype_for_uuid "$1")  $(lsblk -rnpo SIZE "$d" 2>/dev/null | head -1)  label=$(lsblk -rnpo LABEL "$d" 2>/dev/null | head -1)  uuid=$1"; }

cmd_list() {
  section "USB partitions"
  local out; out="$(usb_partitions)"
  if [[ -z "$out" ]]; then
    warn "no USB partition with a filesystem found (plugged in? formatted?)"
    note "A brand-new drive needs a filesystem first. THIS ERASES THE DRIVE - only run it on an empty one, after checking the device name with lsblk:"
    note "  sudo mkfs.ext4 -L container-root /dev/sdX1"
    return 1
  fi
  printf '  %-14s %-7s %-8s %-9s %-14s %-38s %s\n' DEVICE FS SIZE FREE LABEL UUID MOUNT
  local n f s l u m fr
  while IFS='|' read -r n f s l u m; do
    fr="-"; [[ "$m" != "-" ]] && fr="$(human "$(free_bytes "$m")")"
    printf '  %-14s %-7s %-8s %-9s %-14s %-38s %s%s\n' "$n" "$f" "$s" "$fr" "$l" "$u" "$m" "$(fs_ok "$f" || echo "   <- NOT usable: needs ext4/xfs/btrfs")"
  done <<<"$out"
}

# Pick a drive; sets SEL_UUID. Prints the exact mkfs command (never runs it) if unusable.
select_drive() {
  SEL_UUID=""
  local out; out="$(usb_partitions)"
  if [[ -z "$out" ]]; then cmd_list; return 1; fi
  local -a args=() uuids=() fss=() devs=(); local i=0 n f s l u m fr
  while IFS='|' read -r n f s l u m; do
    i=$((i+1)); uuids+=("$u"); fss+=("$f"); devs+=("$n")
    fr=""; [[ "$m" != "-" ]] && fr="  free $(human "$(free_bytes "$m")")"
    args+=("$i" "$n  $f  $s  label=$l$fr  $(fs_ok "$f" || echo '[not usable: needs ext4/xfs/btrfs]')")
  done <<<"$out"
  local pick; pick=$(menu "Pick the USB drive" "Kept by UUID, so re-plugging under another /dev name is fine. Nothing is formatted." "${args[@]}") || return 1
  [[ "$pick" =~ ^[0-9]+$ && "$pick" -ge 1 && "$pick" -le ${#uuids[@]} ]] || return 1
  if ! fs_ok "${fss[$((pick-1))]}"; then
    warn "'${fss[$((pick-1))]}' cannot hold a container root (no POSIX ownership/permissions)."
    note "To use this drive you would have to format it. THAT ERASES EVERYTHING ON IT - this script will not do it. If the drive is empty/expendable:"
    note "  sudo mkfs.ext4 -L container-root ${devs[$((pick-1))]}"
    return 1
  fi
  SEL_UUID="${uuids[$((pick-1))]}"
  return 0
}
cmd_select() {
  select_drive || die "no drive selected"
  confirm "Remember $(uuid_desc "$SEL_UUID") as the container-storage drive?" || { note "cancelled"; return 1; }
  conf_set UUID "$SEL_UUID"; $DRY_RUN || ok "stored UUID=$SEL_UUID in $CONF"
}

# Mount the chosen drive if needed; sets MNT (and the drive's fs in USB_FS).
ensure_mounted() {
  local uuid="$1" dev; dev="$(dev_for_uuid "$uuid")"
  [[ -n "$dev" ]] || die "drive $uuid is not attached - plug it in"
  MNT="$(mount_for_uuid "$uuid")"
  if [[ -z "$MNT" ]]; then
    note "$dev is attached but not mounted."
    confirm "Mount it now?" || die "aborted - nothing was changed"
    if $DRY_RUN; then MNT="/mnt/container-root-usb"; note "[dry-run] would mount $dev"; return 0; fi
    udisksctl mount -b "$dev" >/dev/null 2>&1 || { run_sudo mkdir -p /mnt/container-root-usb && run_sudo mount "$dev" /mnt/container-root-usb; }
    MNT="$(mount_for_uuid "$uuid")"; [[ -n "$MNT" ]] || die "mount failed"
  fi
  local opts; opts="$(findmnt -rno OPTIONS "$dev" 2>/dev/null | head -1)"
  [[ "$opts" == *noexec* ]] && warn "$MNT is mounted noexec - containers may misbehave; remount without it."
  return 0
}

# ---- volumes: driver-independent, always carried -------------------------------------
vols_internal_dir() { local v; v="$(conf_get VOLUMES_DIR)"; echo "${v:-/var/lib/docker-volumes-internal}"; }
docker_volumes_state() { # -> system | internal | usb | none | unknown   (where docker's named volumes physically live)
  local now vd; now="$(eng_root_now docker)"
  [[ "$now" == "$(eng_system_root docker)" ]] && { echo system; return; }
  vd="$now/volumes"
  # priv uses sudo -n: without a cached credential every 'priv test' below fails regardless of
  # the real answer, which would otherwise be misread as "none" (see cmd_volumes_internal, which
  # calls need_root first so this never triggers there; cmd_status is read-only and can hit it).
  if [[ $EUID -ne 0 ]] && ! sudo -n true 2>/dev/null; then echo unknown; return; fi
  if priv test -L "$vd"; then echo internal; elif priv test -d "$vd"; then echo usb; else echo none; fi
}
vol_manifest() { # JSON lines {n,mp,d,l,o} for every volume of engine $1
  local e="$1" names
  mapfile -t names < <(ecli "$e" volume ls -q 2>/dev/null)
  ((${#names[@]})) || return 0
  ecli "$e" volume inspect "${names[@]}" 2>/dev/null |
    jq -c '.[] | {n:.Name, mp:.Mountpoint, d:.Driver, l:(.Labels//{}), o:(.Options//{})}'
}
vol_bytes() { # engine path
  local n
  if [[ "$1" == podman ]]; then n=$(podman unshare du -sxb "$2" 2>/dev/null); else n=$(priv du -sxb "$2" 2>/dev/null); fi
  echo "${n%%[[:space:]]*}"
}
vol_rsync() { # engine src dst
  if [[ "$1" == podman ]]; then run podman unshare rsync -aHAX --numeric-ids "$2"/ "$3"/
  else run_sudo rsync -aHAX --numeric-ids "$2"/ "$3"/; fi
}
manifest_total() { # manifest file -> bytes of all local volumes
  local t=0 line mp b
  while IFS= read -r line; do
    [[ "$(jq -r .d <<<"$line")" == local ]] || continue
    mp="$(jq -r .mp <<<"$line")"; b="$(vol_bytes "$1" "$mp")"
    if [[ "$b" =~ ^[0-9]+$ ]]; then t=$((t+b)); else echo ""; return 0; fi   # unknown (no sudo yet)
  done < "$2"
  echo "$t"
}
carry_volumes() { # engine manifest : recreate each volume on the (already switched) engine and copy its data
  local e="$1" mf="$2" line n mp d newmp nopts
  local -a args
  CARRY_FAILS=0
  while IFS= read -r line; do
    n="$(jq -r .n <<<"$line")"; mp="$(jq -r .mp <<<"$line")"; d="$(jq -r .d <<<"$line")"; nopts="$(jq '.o|length' <<<"$line")"
    if [[ "$d" != local ]]; then warn "volume $n uses driver '$d': its data does not live in the root, nothing to carry"; continue; fi
    if $DRY_RUN; then note "[dry-run] would recreate volume $n (labels/options kept) and copy $(human "$(vol_bytes "$e" "$mp")")"; continue; fi
    if ! ecli "$e" volume inspect "$n" >/dev/null 2>&1; then
      mapfile -t args < <(jq -r '(.l|to_entries[]|"--label\n\(.key)=\(.value)"), (.o|to_entries[]|"--opt\n\(.key)=\(.value)")' <<<"$line")
      ecli "$e" volume create "${args[@]}" "$n" >/dev/null || { warn "could not create volume $n"; CARRY_FAILS=$((CARRY_FAILS+1)); continue; }
    fi
    if (( nopts == 0 )); then
      newmp="$(ecli "$e" volume inspect -f '{{.Mountpoint}}' "$n" 2>/dev/null)"
      [[ -n "$newmp" ]] || { warn "no mountpoint for $n"; CARRY_FAILS=$((CARRY_FAILS+1)); continue; }
      vol_rsync "$e" "$mp" "$newmp" || { warn "copy of $n failed"; CARRY_FAILS=$((CARRY_FAILS+1)); }
    fi
  done < "$mf"
}
verify_volumes() { # engine manifest ; prints a before/after table, returns 1 on any difference
  local e="$1" mf="$2" bad=0 line n mp d newmp ob nb st
  [[ -s "$mf" ]] || { note "no volumes to verify on $(eng_label "$e")"; return 0; }
  section "Verify volumes ($(eng_label "$e"))"
  local after; after="$(ecli "$e" volume ls -q 2>/dev/null | sort)"
  printf '  %-44s %12s %12s  %s\n' VOLUME BEFORE AFTER RESULT
  while IFS= read -r line; do
    n="$(jq -r .n <<<"$line")"; mp="$(jq -r .mp <<<"$line")"; d="$(jq -r .d <<<"$line")"
    if $DRY_RUN; then printf '  %-44s %12s %12s  %s\n' "${n:0:44}" "$(human "$(vol_bytes "$e" "$mp")")" "-" "(dry-run)"; continue; fi
    if ! grep -qxF "$n" <<<"$after"; then printf '  %-44s %12s %12s  %s\n' "${n:0:44}" "?" "MISSING" "LOST"; bad=1; continue; fi
    if [[ "$d" != local || "$(jq '.o|length' <<<"$line")" != 0 ]]; then printf '  %-44s %12s %12s  %s\n' "${n:0:44}" "-" "-" "same driver/options, data elsewhere"; continue; fi
    newmp="$(ecli "$e" volume inspect -f '{{.Mountpoint}}' "$n" 2>/dev/null)"
    ob="$(vol_bytes "$e" "$mp")"; nb="$(vol_bytes "$e" "$newmp")"
    st="OK"; [[ "$ob" == "$nb" ]] || { st="SIZE DIFFERS"; bad=1; }
    printf '  %-44s %12s %12s  %s\n' "${n:0:44}" "$(human "$ob")" "$(human "$nb")" "$st"
  done < "$mf"
  ((bad)) && warn "some volumes differ or are missing - the old root is untouched, run '$0 to-system' to roll back."
  return $bad
}

# ---- engine root configuration -------------------------------------------------------
# Docker >= 29 keeps images in the containerd image store, served by the SYSTEM containerd
# whose root (/var/lib/containerd) stays on the system disk whatever "data-root" says. So
# for a USB switch daemon.json also gets "features": {"containerd-snapshotter": false}
# (classic overlay2 under data-root). DOCKER_SNAP: "" leave the key alone | off | restore:<absent|true|false>.
DOCKER_SNAP=""
docker_snap_now() { # what daemon.json says today: absent | true | false
  [[ -f "$DAEMON_JSON" ]] || { echo absent; return; }
  jq -r 'if ((.features // {}) | has("containerd-snapshotter")) then (.features["containerd-snapshotter"] | tostring) else "absent" end' "$DAEMON_JSON" 2>/dev/null || echo absent
}
docker_containerd_store() { # 0 when this Docker would keep its images in the system containerd
  local t major
  [[ "$(docker_snap_now)" == false ]] && return 1
  t="$(docker info --format '{{json .DriverStatus}}' 2>/dev/null | jq -r '.[]? | select(.[0]=="driver-type") | .[1]' 2>/dev/null)"
  [[ "$t" == *containerd* ]] && return 0
  major="$(docker version --format '{{.Server.Version}}' 2>/dev/null | cut -d. -f1)"
  [[ "$major" =~ ^[0-9]+$ ]] && (( major >= 29 ))
}
write_daemon_root() { # $1 = root, or "" to remove the key (default root); honours $DOCKER_SNAP
  local target="$1" tmp prog in='{}'; tmp="$(mktemp)"
  [[ -f "$DAEMON_JSON" ]] || [[ -n "$target" || -n "$DOCKER_SNAP" ]] || { rm -f "$tmp"; return 0; }
  [[ -f "$DAEMON_JSON" ]] && in="$(cat "$DAEMON_JSON")"
  if [[ -n "$target" ]]; then prog='. + {"data-root": $r}'; else prog='del(."data-root")'; fi
  case "$DOCKER_SNAP" in
    off)           prog="$prog | .features = ((.features // {}) + {\"containerd-snapshotter\": false})" ;;
    restore:absent) prog="$prog | del(.features.\"containerd-snapshotter\") | if ((.features // null) == {}) then del(.features) else . end" ;;
    restore:true|restore:false) prog="$prog | .features = ((.features // {}) + {\"containerd-snapshotter\": (\$p == \"true\")})" ;;
  esac
  printf '%s' "$in" | jq --arg r "$target" --arg p "${DOCKER_SNAP#restore:}" "$prog" > "$tmp" || die "cannot parse $DAEMON_JSON"
  if $DRY_RUN; then printf '  %s[dry-run]%s would write %s:\n' "$YLW" "$RST" "$DAEMON_JSON"; sed 's/^/      /' "$tmp"; rm -f "$tmp"; return 0; fi
  [[ -f "$DAEMON_JSON" ]] && run_sudo cp -a "$DAEMON_JSON" "$DAEMON_JSON.bak.$(date +%Y%m%d%H%M%S)"
  run_sudo install -D -m 0644 "$tmp" "$DAEMON_JSON"; rm -f "$tmp"
}

# Exact copy of the engine's config file, taken before the first change, so a failed switch
# can put it back byte for byte (and prove it with cmp) instead of re-rendering it.
CONF_SAVE=""; CONF_SAVE_PATH=""; CONF_SAVE_EXISTED=0; CONF_SAVE_MODE=644
conf_snapshot() { # engine
  case $1 in docker) CONF_SAVE_PATH="$DAEMON_JSON";; *) CONF_SAVE_PATH="$(eng_storage_conf "$1")";; esac
  CONF_SAVE="$(mktemp)"; CONF_SAVE_EXISTED=0; CONF_SAVE_MODE=644
  if [[ -f "$CONF_SAVE_PATH" ]]; then
    if cp -p "$CONF_SAVE_PATH" "$CONF_SAVE" 2>/dev/null; then CONF_SAVE_EXISTED=1; CONF_SAVE_MODE="$(stat -c %a "$CONF_SAVE_PATH")"; else CONF_SAVE_EXISTED=-1; fi
  fi
}
conf_restore_exact() { # engine : put the snapshot back and verify it
  local e="$1" p="$CONF_SAVE_PATH"
  if (( CONF_SAVE_EXISTED == 1 )); then
    if [[ "$e" == podman ]]; then install -D -m "$CONF_SAVE_MODE" "$CONF_SAVE" "$p"; else run_sudo install -D -m "$CONF_SAVE_MODE" "$CONF_SAVE" "$p"; fi
    if cmp -s "$CONF_SAVE" "$p"; then ok "$p restored: byte-identical to before (cmp)"
    else warn "$p is NOT identical to the original - saved original: $CONF_SAVE  (diff '$CONF_SAVE' '$p')"; fi
  else
    if [[ "$e" == podman ]]; then rm -f "$p"; else run_sudo rm -f "$p"; fi
    [[ ! -e "$p" ]] && ok "$p did not exist before and is removed again" || warn "$p should not exist but does"
  fi
}
storage_conf_render() { # $1 file, $2 graphroot ("" = drop the line -> podman default), $3 driver to pin when the file names none
  local src=/dev/null drv="${3:-}"; [[ -r "$1" ]] && src="$1"
  grep -Eq '^[ \t]*driver[ \t]*=' "$src" 2>/dev/null && drv=""
  awk -v root="$2" -v drv="$drv" '
    /^\[/ { if (instor && !done && root != "") { if (drv != "") print "driver = \"" drv "\""; print "graphroot = \"" root "\""; done = 1 }
            instor = ($0 ~ /^\[storage\][ \t]*$/); if (instor) sawstor = 1 }
    /^[ \t]*graphroot[ \t]*=/ { if (root != "" && !done) { if (drv != "") print "driver = \"" drv "\""; print "graphroot = \"" root "\""; done = 1 } ; next }
    { print }
    END { if (root != "" && !done) { if (!sawstor) print "[storage]"; if (drv != "") print "driver = \"" drv "\""; print "graphroot = \"" root "\"" } }
  ' "$src"
}
write_podman_root() { # engine root-or-""
  local e="$1" r="$2" f tmp; f="$(eng_storage_conf "$e")"; tmp="$(mktemp)"
  local drv; drv="$(ecli "$e" info -f '{{.Store.GraphDriverName}}' 2>/dev/null)"; drv="${drv:-overlay}"
  storage_conf_render "$f" "$r" "$drv" > "$tmp"
  if $DRY_RUN; then printf '  %s[dry-run]%s would write %s:\n' "$YLW" "$RST" "$f"; sed 's/^/      /' "$tmp"; rm -f "$tmp"; return 0; fi
  if [[ "$e" == podman ]]; then
    mkdir -p "$(dirname "$f")"; [[ -f "$f" ]] && cp -a "$f" "$f.bak.$(date +%Y%m%d%H%M%S)"; install -m 0644 "$tmp" "$f"
  else
    [[ -f "$f" ]] && run_sudo cp -a "$f" "$f.bak.$(date +%Y%m%d%H%M%S)"; run_sudo install -D -m 0644 "$tmp" "$f"
  fi
  rm -f "$tmp"
}
set_root() { # engine root ; root == system root -> back to the engine default
  local e="$1" r="$2" sys; sys="$(eng_system_root "$e")"; [[ "$r" == "$sys" ]] && r=""
  case $e in docker) write_daemon_root "$r";; *) write_podman_root "$e" "$r";; esac
}

stop_engine() {
  case $1 in
    docker) run_sudo systemctl stop docker.socket docker;;
    *)      run ecli "$1" stop -a -t 10 >/dev/null 2>&1 || true;;
  esac
}
start_engine() {
  local e="$1" i
  case $e in
    docker) run_sudo systemctl start docker.socket docker || return 1
            $DRY_RUN && return 0
            for i in $(seq 1 30); do docker info >/dev/null 2>&1 && return 0; sleep 2; done; return 1;;
    *)      $DRY_RUN && { note "[dry-run] would run: podman system migrate, then podman info"; return 0; }
            ecli "$e" system migrate >/dev/null 2>&1 || true
            local out rc; out="$(ecli "$e" info 2>&1)"; rc=$?
            if (( rc != 0 )); then
              warn "'podman info' failed on the new root (exit $rc). It said:"
              printf '%s\n' "$out" | head -15 | sed 's/^/      /' >&2
              return 1
            fi
            return 0;;
  esac
}

# ---- self-healing switch: record containers, carry images, bring back what ran ------------
# Docker cannot read layers written by another storage driver (btrfs -> overlay2), so after
# such a switch every container is gone and every image must come back some other way:
#   1. capture_state   record every container (name, image, state, restart policy, compose
#                      labels) BEFORE the engine is stopped, next to the config file;
#   2. image carry     'save' the images those containers use into a tar on the USB, and
#                      'load' it after the engine restarted on the new root;
#   3. restore_running offer to bring the running ones back (compose projects only; plain
#                      'run' containers are listed - their flags were never recorded).
CSTATE_DIR="$(dirname "$CONF")"
IMG_USED=(); IMG_LOCAL=(); IMG_OTHER=(); IMG_SAVE=()
IMG_USED_BYTES=0; IMG_LOCAL_BYTES=0; IMG_OTHER_BYTES=0; IMG_SAVE_BYTES=0

capture_state() { # engine file -> one JSON object per container, any state
  local e="$1" f="$2" id; : > "$f"
  for id in $(ecli "$e" ps -a -q 2>/dev/null); do
    ecli "$e" inspect -f '{"name":{{json .Name}},"image":{{json .Config.Image}},"state":{{json .State.Status}},"restart":{{json .HostConfig.RestartPolicy.Name}},"project":{{json (index .Config.Labels "com.docker.compose.project")}},"workdir":{{json (index .Config.Labels "com.docker.compose.project.working_dir")}},"files":{{json (index .Config.Labels "com.docker.compose.project.config_files")}}}' "$id" 2>/dev/null >> "$f"
  done
}
img_bytes()    { local n; n=$(ecli "$1" image inspect -f '{{.Size}}' "$2" 2>/dev/null); [[ "$n" =~ ^[0-9]+$ ]] && echo "$n" || echo 0; }
img_pullable() { local n; n=$(ecli "$1" image inspect -f '{{len .RepoDigests}}' "$2" 2>/dev/null); [[ "$n" =~ ^[0-9]+$ ]] && (( n > 0 )); }
image_candidates() { # engine statefile : silent; fills IMG_USED / IMG_LOCAL / IMG_OTHER and their byte totals
  local e="$1" f="$2" i t b
  IMG_USED=(); IMG_LOCAL=(); IMG_OTHER=(); IMG_USED_BYTES=0; IMG_LOCAL_BYTES=0; IMG_OTHER_BYTES=0
  [[ -s "$f" ]] && mapfile -t IMG_USED < <(jq -r '.image // empty' "$f" | sort -u)
  for i in "${IMG_USED[@]}"; do
    b=$(img_bytes "$e" "$i"); IMG_USED_BYTES=$((IMG_USED_BYTES + b))
    img_pullable "$e" "$i" || { IMG_LOCAL+=("$i"); IMG_LOCAL_BYTES=$((IMG_LOCAL_BYTES + b)); }
  done
  while read -r t; do
    [[ -z "$t" || "$t" == *"<none>"* ]] && continue
    grep -qxF -- "$t" < <(printf '%s\n' "${IMG_USED[@]}") && continue
    IMG_OTHER+=("$t"); IMG_OTHER_BYTES=$((IMG_OTHER_BYTES + $(img_bytes "$e" "$t")))
  done < <(ecli "$e" images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null)
}
choose_images() { # asks (default: carry what the containers use); fills IMG_SAVE / IMG_SAVE_BYTES
  IMG_SAVE=(); IMG_SAVE_BYTES=0
  ((${#IMG_USED[@]} + ${#IMG_OTHER[@]})) || return 0
  echo
  if ((${#IMG_USED[@]})); then
    say "images used by your containers: ${#IMG_USED[@]} ($(human "$IMG_USED_BYTES")); built locally / no registry copy: ${#IMG_LOCAL[@]} ($(human "$IMG_LOCAL_BYTES"))"
    if confirm_yes "Carry those ${#IMG_USED[@]} image(s) across with save/load (~$(eta "$IMG_USED_BYTES"))? 'No' = pull them again instead; images that exist only here are carried either way."; then
      IMG_SAVE=("${IMG_USED[@]}"); IMG_SAVE_BYTES=$IMG_USED_BYTES
    else
      IMG_SAVE=("${IMG_LOCAL[@]}"); IMG_SAVE_BYTES=$IMG_LOCAL_BYTES
      note "pull instead: registry images are pulled when the containers come back"
    fi
  fi
  if ((${#IMG_OTHER[@]})) && ! $ASSUME_YES && ! $DRY_RUN \
     && confirm "Also carry the other ${#IMG_OTHER[@]} tagged image(s) ($(human "$IMG_OTHER_BYTES"))? Default is no."; then
    IMG_SAVE+=("${IMG_OTHER[@]}"); IMG_SAVE_BYTES=$((IMG_SAVE_BYTES + IMG_OTHER_BYTES))
  fi
}
img_tar_path() { # engine -> archive path: on the USB (outside both roots) when it is mounted, else next to the config
  local d="${MNT:-}" base
  [[ -n "$d" ]] || d="$(mount_for_uuid "$(conf_get UUID)")"
  if [[ -n "$d" && -d "$d" ]]; then base="$d/.docker-root-ctl"; else base="$CSTATE_DIR"; fi
  echo "$base/$1-images-$(date +%Y%m%d%H%M%S).tar"
}
load_images() { # engine tar : load, then PROVE every saved image is present; returns 1 naming what is missing
  local e="$1" tar="$2" out rc i nl ne; local -a absent=()
  if $DRY_RUN; then run ecli "$e" load -i "$tar"; return 0; fi
  printf '  %s$ %s load -i %s%s\n' "$DIM" "$e" "$tar" "$RST"
  out="$(ecli "$e" load -i "$tar" 2>&1)"; rc=$?
  printf '%s\n' "$out" | sed 's/^/  /'
  nl=$(grep -c '^Loaded image' <<<"$out"); ne=$(grep -ciE 'error unpacking|no space left on device' <<<"$out")
  for i in "${IMG_SAVE[@]}"; do ecli "$e" image inspect "$i" >/dev/null 2>&1 || absent+=("$i"); done
  if (( rc != 0 || ne > 0 || ${#absent[@]} )); then
    warn "IMAGE LOAD FAILED: the engine reported $nl loaded image(s) but $ne unpack error(s) (exit $rc); ${#absent[@]} of ${#IMG_SAVE[@]} saved image name(s) are not usable."
    ((${#absent[@]})) && { say "missing images:"; printf '        - %s\n' "${absent[@]}"; }
    grep -qi 'no space left' <<<"$out" && say "the engine ran out of space: check 'df -h /' and 'sudo du -sh /var/lib/containerd' (a containerd image store stays on the system disk)"
    say "retry once the cause is fixed:  $e load -i '$tar'"
    return 1
  fi
  ok "all ${#IMG_SAVE[@]} saved image name(s) are present after the load"
}
compose_local_images_missing() { # args of 'docker compose' ; prints images that exist only locally (carried or built) and are absent
  local im cfg
  cfg="$(docker compose "$@" config --format json 2>/dev/null)"
  local -a built=(); [[ -n "$cfg" ]] && mapfile -t built < <(jq -r '.services[]? | select(.build) | .image // empty' <<<"$cfg" 2>/dev/null)
  while read -r im; do
    [[ -n "$im" ]] || continue
    docker image inspect "$im" >/dev/null 2>&1 && continue
    if grep -qxF -- "$im" < <(printf '%s\n' "${IMG_SAVE[@]}" "${IMG_LOCAL[@]}" "${built[@]}"); then echo "$im"; fi
  done < <(docker compose "$@" config --images 2>/dev/null)
}
restore_running() { # engine statefile : offer to bring back what was running before the switch
  local e="$1" f="$2" n p wd files x
  [[ -s "$f" ]] || return 0
  n=$(jq -rs '[.[] | select(.state=="running")] | length' "$f" 2>/dev/null); [[ "$n" =~ ^[0-9]+$ ]] && ((n)) || { note "nothing was running before the switch - nothing to bring back"; return 0; }
  echo; say "$n container(s) were running before the switch (record: $f):"
  jq -r 'select(.state=="running") | "                 - \(.name|ltrimstr("/"))  [\(.image)]  " + (if .project!="" then "compose project " + .project else "plain container (restart policy: " + (.restart // "no") + ")" end)' "$f"
  confirm_yes "Bring back what was running? Compose projects are started with 'compose up -d --no-build' from their own directory; plain 'run' containers are only listed (their run flags were never recorded, so nothing is guessed)." \
    || { note "skipped - the record stays at $f"; return 0; }
  while IFS=$'\t' read -r p wd files; do
    [[ -n "$p" ]] || continue
    if [[ "$e" != docker ]]; then say "  compose project '$p' ($wd): start it yourself (automatic compose start is docker-only)"; continue; fi
    [[ -n "$wd" ]] || { warn "compose project '$p': no working directory was recorded for some of its containers (started with 'compose run' or a removed worktree) - skipped"; continue; }
    [[ -d "$wd" ]] || { warn "compose project '$p': directory $wd is gone - skipped"; continue; }
    local -a args=(-p "$p"); local missing=""
    IFS=',' read -ra farr <<<"$files"
    for x in "${farr[@]}"; do [[ -z "$x" ]] && continue; [[ -f "$x" ]] || missing="$x"; args+=(-f "$x"); done
    [[ -z "$missing" ]] || { warn "compose project '$p': file $missing is gone - skipped"; continue; }
    local miss; miss="$(cd "$wd" && compose_local_images_missing "${args[@]}" | tr '\n' ' ')"
    [[ -z "$miss" ]] || { warn "compose project '$p': image missing: ${miss}- the load failed or it was never carried; build it from $wd (docker compose -p $p build) or load the archive. Skipped, so compose does not try to pull a private name"; continue; }
    ( cd "$wd" && run docker compose "${args[@]}" up -d --no-build ) || warn "compose project '$p' did not come up - see the output above"
  done < <(jq -r 'select(.state=="running" and .project!="") | [.project, .workdir, .files] | @tsv' "$f" | sort -u)
  local plain; plain="$(jq -r 'select(.state=="running" and .project=="") | "    name=\(.name|ltrimstr("/"))  image=\(.image)  restart=\(.restart // "no")"' "$f")"
  if [[ -n "$plain" ]]; then
    say "Plain containers to recreate yourself (the run flags are not known):"; printf '%s\n' "$plain"
  fi
}

# The engine restart, containerd, journald and the guard all write to /: a full system disk
# turns a clean switch into ENOSPC halfway (that is what broke the first live run).
preflight_root_space() {
  local min="${DRC_MIN_ROOT_FREE_GB:-5}" free; free="$(free_bytes /)"
  [[ "$free" =~ ^[0-9]+$ ]] || return 0
  (( free >= min * 1024 * 1024 * 1024 )) && return 0
  warn "the system disk has only $(human "$free") free (< ${min}GB). The engine restart, containerd, journald and the guard all write there; a switch that runs out of space halfway leaves images half-loaded."
  say "free some first, e.g.: reclaim_disk.sh, 'sudo journalctl --vacuum-size=200M', 'sudo apt-get clean', 'docker image prune -a' (only images you can re-pull), ~/.cache"
  if $DRY_RUN; then warn "[dry-run] a real run would ask here (default NO); set DRC_MIN_ROOT_FREE_GB to change the ${min}GB threshold"; return 0; fi
  confirm "Continue anyway with only $(human "$free") free on /?  Default is NO." always || die "aborted - free space on / first (nothing was changed)"
}

# ---- the switch --------------------------------------------------------------------------
# switch_engine ENGINE usb|system   (needs UUID/MNT set for usb)
switch_engine() {
  local e="$1" dir="$2" now dst sysroot mode="volumes" reason="" srcdrv dstfs want
  sysroot="$(eng_system_root "$e")"
  section "$(eng_label "$e") -> $([[ $dir == usb ]] && echo "USB drive" || echo "system disk")"
  eng_up "$e" || { warn "$(eng_label "$e") is not running/reachable (rootful podman needs sudo) - skipped; the volume list is read from the live engine"; return 1; }
  now="$(eng_root_now "$e")"
  if [[ "$dir" == usb ]]; then dst="$MNT/$(eng_subdir "$e")"; else dst="$sysroot"; fi
  [[ "$now" == "$dst" ]] && { ok "already using $dst"; return 0; }
  dstfs="$(path_fs "$dst")"; fs_ok "${dstfs:-?}" || die "target filesystem '${dstfs:-?}' is not usable (ext4/xfs/btrfs needed)"
  srcdrv="$(eng_driver_now "$e")"; want="$(fs_driver "$dstfs")"

  # Volumes stay on the internal disk by default (docker -> USB only): ask once unless a flag decided.
  local vols=""
  if [[ "$e" == docker && "$dir" == usb ]]; then
    if ! $VOLS_FLAG_SET; then
      confirm_yes "Keep the volumes (databases, credentials) on your INTERNAL disk? Recommended: only images/containers go to the USB, so pulling the drive out can never corrupt a database. (No = volumes on the drive too.)" || VOLS_INTERNAL=false
    fi
    $VOLS_INTERNAL && vols="$(vols_internal_dir)"
  fi
  mkdir -p "$STATE_DIR"; local mf; mf="$STATE_DIR/$e-$(date +%Y%m%d%H%M%S).volumes.jsonl"
  vol_manifest "$e" > "$mf"
  local nvol vbytes rbytes need free
  nvol=$(wc -l < "$mf" | tr -d ' '); vbytes="$(manifest_total "$e" "$mf")"; rbytes="$(dir_bytes "$now")"

  if [[ "$e" == docker && $FRESH == false && "$srcdrv" == "$want" && "$srcdrv" != btrfs ]] && dir_empty "$dst"; then
    mode=full; reason="storage driver stays $srcdrv and the target is empty: images and containers are copied too"
  elif $FRESH; then reason="--fresh: only volumes are copied"
  elif [[ "$e" != docker ]]; then reason="podman: images are re-pulled (rootless layers are tied to your uid mapping, copying them is fragile)"
  elif [[ "$srcdrv" != "$want" ]]; then reason="the storage driver changes ($srcdrv -> $want): images/containers cannot be copied and will be re-pulled/rebuilt"
  else reason="the target already holds an engine root: only volumes are synced into it"; fi

  need="$vbytes"; [[ $mode == full ]] && need="${rbytes:-0}"
  free="$(free_bytes "$dst")"
  if [[ -n "$vols" ]]; then   # the volumes land on the internal disk, not on the drive
    local vfree; vfree="$(free_bytes "$vols")"
    if [[ $mode == volumes ]]; then free="$vfree"
    elif [[ "$vbytes" =~ ^[0-9]+$ && "$vfree" =~ ^[0-9]+$ ]] && (( vfree < vbytes + vbytes/10 )); then die "not enough free space on the internal disk for the volumes at $vols: need ~$(human $((vbytes + vbytes/10))), have $(human "$vfree")"; fi
  fi
  [[ "$need" =~ ^[0-9]+$ && "$free" =~ ^[0-9]+$ ]] && (( free > need + need/10 )) || {
    [[ "$need" =~ ^[0-9]+$ ]] || warn "could not size the data (needs sudo) - skipping the free-space check"
    [[ "$need" =~ ^[0-9]+$ && "$free" =~ ^[0-9]+$ ]] && die "not enough free space at $dst: need ~$(human $((need + need/10))), have $(human "$free")"; }

  local snapmode="" snap_prev=""
  if [[ "$e" == docker ]]; then
    if [[ "$dir" == usb ]]; then
      if docker_containerd_store; then snapmode=off; snap_prev="$(docker_snap_now)"; fi
    else
      snap_prev="$(conf_get DOCKER_SNAPSHOTTER_PREV)"; [[ -n "$snap_prev" ]] && snapmode="restore:$snap_prev"
    fi
  fi
  local running; running="$(eng_running "$e")"
  local vlink=""; [[ "$e" == docker && "$dir" == system ]] && priv test -L "$now/volumes" && vlink="$(priv readlink -f "$now/volumes")"
  # Record every container now (engine still up), and decide what to do about the images.
  local sf tar="" ncont; sf="$CSTATE_DIR/docker-root-ctl.$e.$(date +%Y%m%d%H%M%S).containers.jsonl"
  mkdir -p "$CSTATE_DIR"; capture_state "$e" "$sf"; ncont=$(wc -l < "$sf" | tr -d ' ')
  IMG_SAVE=(); IMG_SAVE_BYTES=0
  if [[ $mode == volumes ]]; then image_candidates "$e" "$sf"; choose_images; fi
  if ((${#IMG_SAVE[@]})); then
    tar="$(img_tar_path "$e")"; local tfree; tfree="$(free_bytes "$(dirname "$tar")")"
    [[ "$tfree" =~ ^[0-9]+$ ]] && (( tfree < IMG_SAVE_BYTES + IMG_SAVE_BYTES/10 )) && die "not enough free space for the image archive at $(dirname "$tar"): need ~$(human $((IMG_SAVE_BYTES + IMG_SAVE_BYTES/10))), have $(human "$tfree")"
  fi
  printf '\n%s  Plan%s\n' "$B" "$RST"
  say "engine     $(eng_label "$e")"
  say "now        $now   (driver $srcdrv, $(human "$rbytes"))"
  say "target     $dst   ($dstfs, free $(human "$free"))"
  if [[ $mode == full ]]; then say "copies     whole root ($(human "$rbytes")): $reason"
  else say "copies     $nvol volume(s), $(human "$vbytes")${vols:+ (to the internal disk: $vols)}. Not copied: images/containers. Why: $reason"; fi
  if [[ -n "$vols" ]]; then say "volumes    database and credential volumes stay on your internal disk ($vols); only images/containers go to the USB, so pulling the USB out can never corrupt them"
  elif [[ "$e" == docker && "$dir" == usb ]]; then say "volumes    ON THE DRIVE (--volumes-on-usb / your answer): a drive pulled out while Docker runs can corrupt a database; '$0 volumes-internal' moves them later"; fi
  say "duration   $(eta "$need")"
  if [[ -n "$running" ]]; then say "will stop  every running container:"; sed 's/^/                 - /' <<<"$running"; else say "will stop  nothing is running"; fi
  if [[ "$snapmode" == off ]]; then
    say "snapshotter Docker's containerd image store keeps images in /var/lib/containerd on the SYSTEM disk whatever data-root says (that filled / on the first attempt)."
    say "           daemon.json therefore also gets \"features\": {\"containerd-snapshotter\": false}: classic overlay2 under $dst. 'switch back' restores the key to how it was ($snap_prev)."
    say "           Images already in /var/lib/containerd become invisible to docker. Inspect/clean them yourself (never run here):  sudo ctr -n moby images ls ;  sudo du -sh /var/lib/containerd"
  elif [[ "$snapmode" == restore:* ]]; then
    say "snapshotter daemon.json's containerd-snapshotter key goes back to what it was before the first switch: ${snapmode#restore:}"
  fi
  say "kept       old root $now stays untouched (never deleted here); rollback = '$0 to-system'"
  say "manifest   volumes: $mf"
  say "records    $ncont container(s) recorded (name, image, state, compose project) in $sf"
  if [[ $mode == full ]]; then say "images     copied with the root (same driver)"
  elif ((${#IMG_SAVE[@]})); then say "images     ${#IMG_SAVE[@]} carried with save/load: $(human "$IMG_SAVE_BYTES"), $(eta "$IMG_SAVE_BYTES"), archive $tar (kept, never deleted here)"
  else say "images     none carried: they are pulled again / rebuilt"; fi
  say "guard      $(guard_line "$e")$($DRY_RUN && echo "   (dry-run: nothing is really installed)")"
  [[ "$dir" == usb ]] && ! $DRY_RUN && [[ "$(guard_state "$e")" != ok ]] && warn "no working unplug-guard: recommended to install it (menu entry 4 / '$0 install-guard') - without it an unplugged drive leaves $(eng_label "$e") without its data"
  echo
  confirm "Do it? This STOPS $(eng_label "$e")$([[ -n "$running" ]] && echo " and the containers above")." always || die "aborted - nothing was changed"

  conf_snapshot "$e"
  if ((${#IMG_SAVE[@]})); then   # engine still up, nothing changed yet: a failure here aborts cleanly
    run_sudo mkdir -p "$(dirname "$tar")"; run_sudo chown "$USER": "$(dirname "$tar")"
    run ecli "$e" save -o "$tar" "${IMG_SAVE[@]}" || die "image export failed - nothing was changed (partial archive: $tar)"
  fi
  CRITICAL="$e"
  stop_engine "$e"
  if [[ $e == podman ]]; then
    if $DRY_RUN; then note "[dry-run] would create $dst owned by $USER"; else mkdir -p "$dst" 2>/dev/null || { run_sudo mkdir -p "$dst"; run_sudo chown "$USER": "$dst"; }; fi
  else run_sudo mkdir -p "$dst"; fi
  if [[ $mode == full ]]; then
    run_sudo rsync -aHAX --numeric-ids --info=progress2 ${vols:+--exclude=/volumes} "$now"/ "$dst"/
    [[ -n "$vols" && -d "$now/volumes" ]] && { run_sudo install -d -m 0710 -o root -g root "$vols"; run_sudo rsync -aHAX --numeric-ids "$now/volumes"/ "$vols"/; }
  fi
  # <root>/volumes -> internal dir BEFORE the first start: docker then creates volumes/metadata.db
  # (its bolt database of volumes) and every volume directory on the internal disk.
  if [[ -n "$vols" ]]; then
    run_sudo install -d -m 0710 -o root -g root "$vols"
    if [[ -L "$dst/volumes" ]]; then note "$dst/volumes is already a symlink"
    elif [[ -d "$dst/volumes" ]] && ! dir_empty "$dst/volumes"; then warn "$dst/volumes already holds real volumes on the drive - not touching it; run '$0 volumes-internal' afterwards to move them to the internal disk"
    else [[ -d "$dst/volumes" ]] && run_sudo rmdir "$dst/volumes"; run_sudo ln -s "$vols" "$dst/volumes"; fi
  fi
  # The mode flag must be right BEFORE the engine starts: an installed guard reads it at
  # start and would otherwise put the old root straight back.
  local prev_mode newmode; prev_mode="$(conf_get "$(eng_key "$e")")"; newmode=$([[ $dir == usb ]] && echo usb || echo system)
  conf_set "$(eng_key "$e")" "$newmode"
  DOCKER_SNAP="$snapmode"; set_root "$e" "$dst"; DOCKER_SNAP=""
  if ! start_engine "$e"; then
    warn "$(eng_label "$e") did not come up on $dst - restoring the previous root"
    conf_set "$(eng_key "$e")" "${prev_mode:-$([[ $dir == usb ]] && echo system || echo usb)}"
    if (( CONF_SAVE_EXISTED >= 0 )); then conf_restore_exact "$e"; else set_root "$e" "$now"; fi
    start_engine "$e" || warn "could not restart it either: $([[ $e == docker ]] && echo "check 'journalctl -u docker -n 30' and 'systemctl status docker'" || echo "run '$([[ $e == podman_root ]] && echo 'sudo ')podman info' - its error is printed above")"
    CRITICAL=""; die "switch failed, previous root restored (data untouched)"
  fi
  if [[ "$snapmode" == off ]]; then conf_set DOCKER_SNAPSHOTTER_PREV "$snap_prev"
  elif [[ "$snapmode" == restore:* ]]; then conf_set DOCKER_SNAPSHOTTER_PREV ""; fi
  [[ $mode == volumes ]] && carry_volumes "$e" "$mf"
  local load_fail=0
  if [[ -n "$tar" ]]; then
    load_images "$e" "$tar" || load_fail=1
    $DRY_RUN || note "image archive kept (delete it yourself when happy): $tar  ($(human "$(stat -c %s "$tar" 2>/dev/null)"))"
  fi
  CRITICAL=""
  local got; got="$(eng_root_now "$e")"
  if ! $DRY_RUN; then
    if [[ "$got" == "$dst" ]]; then ok "$(eng_label "$e") now runs on $got"; else warn "expected root $dst but the engine reports $got"; fi
  fi
  verify_volumes "$e" "$mf" || true
  if ((load_fail)); then warn "NOT bringing containers back: some images are missing (see above). Fix the load first; the container record stays at $sf"
  else restore_running "$e" "$sf"; fi
  if [[ "$snapmode" == off ]] && ! $DRY_RUN; then
    local cb; cb="$(dir_bytes /var/lib/containerd)"
    [[ "$cb" =~ ^[0-9]+$ ]] && (( cb > 104857600 )) && warn "/var/lib/containerd still holds $(human "$cb") on the system disk (old containerd image store, now unused by docker). Inspect first: sudo ctr -n moby images ls ; then free it yourself when sure."
  fi
  ((CARRY_FAILS)) && warn "$CARRY_FAILS volume(s) failed to carry - see above"
  echo
  [[ "$dir" == system && -n "$vlink" ]] && note "the volumes were copied back to $dst/volumes; the internal copy ($vlink) and the symlink on the drive stay as your rollback - free them by hand when happy"
  ok "old root kept: $now  ($(human "$rbytes")). Once you have checked everything works, free that space with:"
  case $e in
    docker)
      if [[ -d "$now/btrfs/subvolumes" ]]; then
        say "    This old root used Docker's btrfs driver: every layer is a btrfs subvolume, and 'rm -rf' cannot free those. Use (in this order):"
        say "      findmnt '$now/btrfs'     (must print nothing)"
        say "      sudo sh -c 'btrfs subvolume delete --commit-after $now/btrfs/subvolumes/*'"
        say "      sudo btrfs subvolume sync /      (waits for btrfs to really free the space; 'df' rises for a minute or two)"
        say "      sudo rm -rf --one-file-system '$now'      (leftovers, small)"
      else
        say "    sudo systemctl stop docker; findmnt -R '$now' (must print nothing), then: sudo rm -rf --one-file-system '$now'; sudo systemctl start docker   (a docker started on the USB root does not touch it)"
      fi ;;
    podman)      say "    podman unshare rm -rf --one-file-system '$now'      (unshare: the files belong to your subuids)" ;;
    podman_root) say "    sudo rm -rf --one-file-system '$now'" ;;
  esac
  say "Do NOT run it before verifying: it is your rollback."
  ((load_fail)) && { warn "images were NOT all loaded: the old root is the only complete copy of the images - do not delete it yet."; return 1; }
  ((CARRY_FAILS)) && return 1
  return 0
}

# ---- status -------------------------------------------------------------------------------
# Where each guard artifact lives. Docker / rootful podman need root (a system unit +
# /usr/local/sbin); rootless podman is entirely inside $HOME (no root, nothing shadowed).
PODMAN_USER_BIN="$HOME/.local/bin/podman-root-guard"
PODMAN_USER_TIMER="$HOME/.config/systemd/user/podman-root-guard.timer"
PODMAN_HELPER="$HOME/.local/bin/podman-guard-run"
GUARD_INTERVAL_S=45      # rootless podman: how often the login-session timer re-checks the drive

# Expected file contents. The installer writes them and guard_state compares against
# them, so "stale" means "differs from what THIS version of the script would install".
dropin_docker_content() { printf '[Unit]\nAfter=local-fs.target\nWants=docker-root-watch.service\n\n[Service]\nExecStartPre=%s docker %s\n' "$GUARD_BIN" "$CONF"; }
# device unit of the saved drive, e.g. dev-disk-by\x2duuid-1960c656-....device (systemd-escape, else by hand)
dev_unit_for_uuid() {
  if have systemd-escape; then systemd-escape -p --suffix=device "/dev/disk/by-uuid/$1"
  else printf 'dev-disk-by\\x2duuid-%s.device' "$(printf '%s' "$1" | sed 's/-/\\x2d/g')"; fi
}
# BindsTo the device: when the drive disappears systemd stops this unit and its ExecStop stops Docker
# (only if Docker runs off the system disk). Wanted, not required, by docker.service, and not started
# at all while the drive is absent - so the fallback to the system root at start keeps working.
unit_docker_watch_content() {
  local u; u="$(dev_unit_for_uuid "$(conf_get UUID)")"
  printf '[Unit]\nDescription=docker-root-ctl: stop Docker when its USB drive disappears\nBindsTo=%s\nAfter=%s\n\n[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/bin/true\nExecStop=%s stopwatch docker %s\n' "$u" "$u" "$GUARD_BIN" "$CONF"
}
unit_podman_root_content() { printf '[Unit]\nDescription=Pick the podman (rootful) storage root\nAfter=local-fs.target\n\n[Service]\nType=oneshot\nExecStart=%s podman_root %s\n\n[Install]\nWantedBy=multi-user.target\n' "$GUARD_BIN" "$CONF"; }
unit_podman_user_service_content() { printf '[Unit]\nDescription=Pick the podman (rootless) storage root: USB if present, else the home disk\n\n[Service]\nType=oneshot\nExecStart=%s podman %s\n' "$PODMAN_USER_BIN" "$CONF"; }
unit_podman_user_timer_content() { printf '[Unit]\nDescription=Re-check the podman (rootless) USB storage root\n\n[Timer]\nOnStartupSec=5s\nOnUnitActiveSec=%ss\nAccuracySec=5s\n\n[Install]\nWantedBy=timers.target\n' "$GUARD_INTERVAL_S"; }
helper_podman_content() { printf '#!/bin/sh\n# Generated by docker-root-ctl.sh. Opt-in: runs the storage-root check, then podman.\n%s podman %s\nexec podman "$@"\n' "$PODMAN_USER_BIN" "$CONF"; }

file_is() { # file  expected-content-function  -> 0 when identical
  [[ -f "$1" ]] && diff -q <("$2") "$1" >/dev/null 2>&1
}

# guard_state ENGINE -> echoes  ok | missing | stale:<why>
guard_state() {
  local e="$1" uuid flag now mnt sub
  case $e in
    docker)
      [[ -f "$GUARD_BIN" || -f "$DOCKER_DROPIN" ]] || { echo missing; return; }
      [[ -f "$GUARD_BIN" ]]    || { echo "stale:the drop-in exists but $GUARD_BIN is gone"; return; }
      [[ -f "$DOCKER_DROPIN" ]] || { echo "stale:$GUARD_BIN exists but the systemd drop-in is gone"; return; }
      file_is "$DOCKER_DROPIN" dropin_docker_content || { echo "stale:the drop-in is an older version (no 'stop Docker when the drive disappears') or points at another config file (not $CONF)"; return; }
      [[ -f "$WATCH_UNIT" ]] || { echo "stale:$WATCH_UNIT is missing (the 'stop Docker when the drive disappears' unit) - reinstall adds it"; return; }
      file_is "$WATCH_UNIT" unit_docker_watch_content || { echo "stale:$WATCH_UNIT differs from this version (other drive or config file)"; return; }
      diff -q <(guard_script) "$GUARD_BIN" >/dev/null 2>&1 || { echo "stale:$GUARD_BIN is an older version of the guard"; return; } ;;
    podman_root)
      [[ -f "$GUARD_BIN" || -f "$PODMAN_ROOT_UNIT" ]] || { echo missing; return; }
      [[ -f "$GUARD_BIN" && -f "$PODMAN_ROOT_UNIT" ]] || { echo "stale:boot unit or $GUARD_BIN missing"; return; }
      file_is "$PODMAN_ROOT_UNIT" unit_podman_root_content || { echo "stale:the boot unit points at another config file (not $CONF)"; return; }
      diff -q <(guard_script) "$GUARD_BIN" >/dev/null 2>&1 || { echo "stale:$GUARD_BIN is an older version of the guard"; return; } ;;
    podman)
      [[ -f "$PODMAN_USER_UNIT" || -f "$PODMAN_USER_TIMER" || -f "$PODMAN_USER_BIN" ]] || { echo missing; return; }
      [[ -f "$PODMAN_USER_BIN" && -f "$PODMAN_USER_UNIT" && -f "$PODMAN_USER_TIMER" ]] \
        || { echo "stale:incomplete (the old login-only guard has no periodic timer) - reinstall adds it"; return; }
      file_is "$PODMAN_USER_UNIT" unit_podman_user_service_content || { echo "stale:the user service points at another config file (not $CONF)"; return; }
      file_is "$PODMAN_USER_TIMER" unit_podman_user_timer_content  || { echo "stale:the timer differs from this version"; return; }
      diff -q <(guard_script) "$PODMAN_USER_BIN" >/dev/null 2>&1 || { echo "stale:$PODMAN_USER_BIN is an older version of the guard"; return; }
      if have systemctl; then systemctl --user is-enabled podman-root-guard.timer >/dev/null 2>&1 || { echo "stale:the timer is installed but not enabled"; return; }; fi ;;
  esac
  uuid="$(conf_get UUID)"
  [[ -n "$uuid" ]] || { echo "stale:no drive UUID saved in $CONF, so the guard has nothing to look for"; return; }
  # mode flag vs reality: only checkable when the saved drive is attached and the engine is up
  flag="$(conf_get "$(eng_key "$e")")"; mnt="$(mount_for_uuid "$uuid")"; sub="$(eng_subdir "$e")"
  if [[ -n "$mnt" && -d "$mnt/$sub" ]] && eng_up "$e"; then
    now="$(eng_root_now "$e")"
    if [[ "$flag" == usb && "$now" != "$mnt/$sub" ]]; then echo "stale:mode says USB but the engine runs on $now (restart it, or a switch was interrupted)"; return; fi
    if [[ "$flag" != usb && "$now" == "$mnt/$sub" ]]; then echo "stale:mode says '${flag:-unset}' but the engine runs on the USB root"; return; fi
  fi
  echo ok
}
guard_line() { # ENGINE -> one plain-English status line
  local s; s="$(guard_state "$1")"
  case $s in ok) echo "installed & active";; missing) echo "NOT installed";; stale:*) echo "installed but stale (${s#stale:})";; esac
}
guard_installed() { [[ "$(guard_state "$1")" == ok ]]; }   # true only for "installed & active"

cmd_status() {
  local e uuid dev mnt
  section "Container storage"
  local -a engs; mapfile -t engs < <(detect_engines)
  ((${#engs[@]})) || { warn "no docker / podman found"; return 1; }
  for e in "${engs[@]}"; do
    if eng_up "$e"; then
      local r; r="$(eng_root_now "$e")"
      say "$(eng_label "$e"): root $r  driver $(eng_driver_now "$e")  size $(human "$(dir_bytes "$r")")  on-disk-free $(human "$(free_bytes "$r")")"
    else say "$(eng_label "$e"): not running (configured root: $(eng_root_now "$e"))"; fi
    local gl; gl="$(guard_line "$e")"
    note "   configured mode: ${e^^}=$(conf_get "$(eng_key "$e")")   unplug-guard: $gl"
    if [[ $e == docker ]] && eng_up docker; then
      case "$(docker_volumes_state)" in
        internal) note "   volumes: on the INTERNAL disk (symlink $(eng_root_now docker)/volumes -> $(priv readlink -f "$(eng_root_now docker)/volumes")) - pulling the drive out cannot corrupt them" ;;
        usb)      warn "   volumes: ON THE USB DRIVE - a drive pulled out while Docker runs can corrupt a database. Menu entry 5 (or '$0 volumes-internal') moves them to the internal disk." ;;
        unknown)  note "   volumes: unknown whether internal or on the drive - checking needs root; run 'sudo -v' first or rerun as root" ;;
      esac
    fi
    case $gl in
      "NOT installed") warn "   recommended: 'Switch to the USB drive' installs the guard in the same flow. It checks the drive at every start and stops Docker if the drive disappears (a sudden yank cannot be made fully safe)." ;;
      stale*)          warn "   the guard needs repair: menu entry 4 (or '$0 install-guard') reinstalls it." ;;
    esac
  done
  uuid="$(conf_get UUID)"
  if [[ -z "$uuid" ]]; then warn "no USB drive chosen yet (the wizard or '$0 select' will ask)"; return 0; fi
  dev="$(dev_for_uuid "$uuid")"
  if [[ -z "$dev" ]]; then warn "chosen drive $uuid is NOT attached"; return 0; fi
  mnt="$(mount_for_uuid "$uuid")"
  ok "chosen drive: $(uuid_desc "$uuid")   mounted: ${mnt:-no}${mnt:+   free $(human "$(free_bytes "$mnt")")}"
  cmd_list
}

# ---- guard ---------------------------------------------------------------------------------
guard_script() {
  cat <<'EOF'
#!/bin/sh
# Generated by docker-root-ctl.sh - do not edit.
# usage: docker-root-guard <docker|podman|podman_root> <conf-file>
# Picks the storage root for an engine: the USB one only if that mode is active in the
# conf AND the drive is mounted AND holds the subdirectory; otherwise the system root.
# Rootless podman: also refuses to change the root while any container is running.
# usage 2: docker-root-guard stopwatch docker <conf-file>   (run by docker-root-watch.service when the
#          drive disappears: stops Docker if it runs off the system disk; it cannot flush what the
#          gone drive never got - this limits the damage, it does not make a yank safe)
if [ "$1" = stopwatch ]; then
  root="$(jq -r '."data-root" // empty' /etc/docker/daemon.json 2>/dev/null)"
  [ -n "$root" ] && [ "$root" != /var/lib/docker ] || exit 0
  command -v logger >/dev/null 2>&1 && logger -t docker-root-guard "drive disappeared: stopping docker (data-root $root)"
  systemctl --no-block stop docker.socket docker
  # Drop a marker so devc can auto-trigger recover-network after the drive returns.
  marker_dir="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/docker-root-ctl"
  mkdir -p "$marker_dir" 2>/dev/null && touch "$marker_dir/network-recovery-needed" 2>/dev/null || true
  exit 0
fi
ENGINE="$1"; CONF="$2"
[ -n "$ENGINE" ] && [ -f "$CONF" ] || exit 0
get() { sed -n "s/^$1=//p" "$CONF" | tail -1; }
UUID="$(get UUID)"; ACTIVE="$(get "ACTIVE_$(echo "$ENGINE" | tr 'a-z' 'A-Z')")"
case "$ENGINE" in
  docker)      SYS=/var/lib/docker; SUB=docker-root ;;
  podman)      SYS="$HOME/.local/share/containers/storage"; SUB=podman-root; SC="$HOME/.config/containers/storage.conf" ;;
  podman_root) SYS=/var/lib/containers/storage; SUB=podman-rootful-root; SC=/etc/containers/storage.conf ;;
  *) exit 0 ;;
esac
want="$SYS"
if [ "$ACTIVE" = usb ] && [ -n "$UUID" ]; then
  dev="$(blkid -U "$UUID" 2>/dev/null)"
  [ -n "$dev" ] || { dev="$(readlink -f "/dev/disk/by-uuid/$UUID" 2>/dev/null)"; [ -b "$dev" ] || dev=""; }
  if [ -n "$dev" ]; then
    mnt="$(findmnt -rno TARGET "$dev" 2>/dev/null | head -1)"
    [ -n "$mnt" ] && [ -d "$mnt/$SUB" ] && want="$mnt/$SUB"
  fi
fi
log() { command -v logger >/dev/null 2>&1 && logger -t docker-root-guard "$1"; return 0; }
if [ "$ENGINE" = docker ]; then
  DJ=/etc/docker/daemon.json
  [ -f "$DJ" ] || echo '{}' > "$DJ"
  cur="$(jq -r '."data-root" // empty' "$DJ")"
  [ "${cur:-$SYS}" = "$want" ] && exit 0
  tmp="$(mktemp)"
  if [ "$want" = "$SYS" ]; then jq 'del(."data-root")' "$DJ" > "$tmp"; else jq --arg r "$want" '. + {"data-root": $r}' "$DJ" > "$tmp"; fi
  [ -s "$tmp" ] && cat "$tmp" > "$DJ"; rm -f "$tmp"
else
  mkdir -p "$(dirname "$SC")"; [ -f "$SC" ] || : > "$SC"
  cur="$(sed -n 's/^graphroot *= *"\(.*\)"/\1/p' "$SC" | tail -1)"
  [ "${cur:-$SYS}" = "$want" ] && exit 0
  # rootless: never repoint podman under a running container (conmon = one per container)
  if [ "$ENGINE" = podman ] && pgrep -u "$(id -u)" -x conmon >/dev/null 2>&1; then
    log "podman storage root change to $want deferred: containers are running"; exit 0
  fi
  if [ "$want" = "$SYS" ]; then sed -i '/^graphroot[ ]*=/d' "$SC"
  elif grep -q '^graphroot' "$SC"; then sed -i "s|^graphroot.*|graphroot = \"$want\"|" "$SC"
  elif grep -q '^\[storage\]' "$SC"; then sed -i "/^\[storage\]/a graphroot = \"$want\"" "$SC"
  else printf '[storage]\ngraphroot = "%s"\n' "$want" >> "$SC"; fi
fi
log "$ENGINE storage root -> $want"
exit 0
EOF
}

cmd_install_guard() { resolve_engines; install_guard_for "${SEL_ENGINES[@]}"; }
GUARD_PRECONFIRMED=false   # set by the switch flow, which already asked once for the whole guard install
install_guard_for() {
  have jq || die "need jq"
  [[ -n "$(conf_get UUID)" || -n "$SEL_UUID" ]] || die "no drive chosen yet - run '$0' (wizard) or '$0 select' first"
  local e g needroot=false todo=()
  for e in "$@"; do
    case "$(guard_state "$e")" in
      ok) if $GUARD_PRECONFIRMED || { $ASSUME_YES && ! $DRY_RUN; }; then ok "$(eng_label "$e"): unplug-guard already installed, nothing to do"; continue; fi
          confirm "$(eng_label "$e"): the guard is already installed and active. Reinstall it anyway?" || { ok "$(eng_label "$e"): already installed, nothing to do"; continue; } ;;
    esac
    todo+=("$e"); [[ $e == docker || $e == podman_root ]] && needroot=true
  done
  ((${#todo[@]})) || return 0
  $needroot && need_root
  section "Unplug-guard"
  note "Effect: (1) at every engine start the USB root is used only if the saved drive is mounted and holds its folder, otherwise the system root - an engine never starts on an empty root; (2) Docker is stopped if the drive disappears while it runs."
  note "HONEST LIMIT: a sudden yank cannot be made fully safe. Docker is stopped, but data not yet written is lost; that limits the damage, it does not make it zero. For a clean removal use '$0 safe-eject' (the kernel refuses a plain eject while containers use the drive)."
  note "Docker / rootful podman: checked at every engine start (systemd). Rootless podman: no root, nothing shadowed - a systemd --user timer re-checks every ${GUARD_INTERVAL_S}s while you are logged in (and 5s after login)."
  note "Residual gap (rootless podman): a podman call between unplugging the drive and the next check finds a missing graphroot and errors out - nothing is lost or corrupted; the next check (or 'podman-guard-run', optional below) repoints it to the home disk."
  if $needroot; then g="$(mktemp)"; guard_script > "$g"; run_sudo install -D -m 0755 "$g" "$GUARD_BIN"; rm -f "$g"; fi
  for e in "${todo[@]}"; do
    case $e in
      docker)
        $GUARD_PRECONFIRMED || confirm "Install the docker start-up guard ($DOCKER_DROPIN)? No restart needed." || continue
        local d w; d="$(mktemp)"; w="$(mktemp)"; dropin_docker_content > "$d"; unit_docker_watch_content > "$w"
        run_sudo install -D -m 0644 "$d" "$DOCKER_DROPIN"; run_sudo install -D -m 0644 "$w" "$WATCH_UNIT"; rm -f "$d" "$w"
        run_sudo systemctl daemon-reload
        # protect the CURRENT run too (no restart): starts only while the drive is attached
        if [[ -n "$(dev_for_uuid "$(conf_get UUID)")" ]]; then run_sudo systemctl start docker-root-watch.service || warn "could not start docker-root-watch.service now (it starts with docker)"; fi ;;
      podman_root)
        $GUARD_PRECONFIRMED || confirm "Install the rootful podman boot guard ($PODMAN_ROOT_UNIT)?" || continue
        local u; u="$(mktemp)"; unit_podman_root_content > "$u"
        run_sudo install -D -m 0644 "$u" "$PODMAN_ROOT_UNIT"; rm -f "$u"; run_sudo systemctl daemon-reload; run_sudo systemctl enable podman-root-guard.service ;;
      podman)
        $GUARD_PRECONFIRMED || confirm "Install the rootless podman guard (a systemd --user timer under ~/.config/systemd/user, no root needed)?" || continue
        local p; p="$(mktemp)"; guard_script > "$p"; run install -D -m 0755 "$p" "$PODMAN_USER_BIN"
        unit_podman_user_service_content > "$p"; run install -D -m 0644 "$p" "$PODMAN_USER_UNIT"
        unit_podman_user_timer_content > "$p";   run install -D -m 0644 "$p" "$PODMAN_USER_TIMER"; rm -f "$p"
        # the first version was a login-only service with an [Install] section: drop its enablement
        run systemctl --user disable podman-root-guard.service >/dev/null 2>&1 || true
        run systemctl --user daemon-reload; run systemctl --user enable --now podman-root-guard.timer
        # opt-in only: never installed by --yes, and it does NOT shadow the podman binary (own name)
        if confirm "Optional helper: also install '$PODMAN_HELPER' (run 'podman-guard-run ps' instead of 'podman ps' to check the drive right before the call, closing the gap above)?" always; then
          p="$(mktemp)"; helper_podman_content > "$p"; run install -D -m 0755 "$p" "$PODMAN_HELPER"; rm -f "$p"
        fi ;;
    esac
  done
  $DRY_RUN || ok "guard installed (docker: effective at its next start; rootless podman: the timer is already running)"
}
cmd_guard() {
  resolve_engines
  local e uuid mnt want act; uuid="$(conf_get UUID)"
  for e in "${SEL_ENGINES[@]}"; do
    want="$(eng_system_root "$e")"; act="$(conf_get "$(eng_key "$e")")"
    if [[ "$act" == usb && -n "$uuid" ]]; then mnt="$(mount_for_uuid "$uuid")"; [[ -n "$mnt" && -d "$mnt/$(eng_subdir "$e")" ]] && want="$mnt/$(eng_subdir "$e")"; fi
    say "$(eng_label "$e"): a start now would use $want   (running on: $(eng_root_now "$e"))   guard: $(guard_line "$e")"
  done
}

# ---- volumes-internal: move the named volumes off the drive -----------------------------------
cmd_volumes_internal() {
  have jq && have rsync || die "need jq and rsync"
  eng_installed docker || die "docker not found"
  eng_up docker || die "docker is not running - start it first (the volume list is read from the live daemon)"
  local now vols vdir vold ts mf mf2 vbytes vfree running
  now="$(eng_root_now docker)"; vols="$(vols_internal_dir)"; vdir="$now/volumes"; ts="$(date +%Y%m%d%H%M%S)"; vold="$vdir.on-usb-$ts"
  section "Volumes -> internal disk"
  need_root   # docker_volumes_state needs a cached sudo credential to tell "usb" from "none" correctly
  case "$(docker_volumes_state)" in
    system)   ok "Docker runs on the system disk: its volumes ($vdir) are already on the internal disk"; return 0 ;;
    internal) ok "volumes are already on the internal disk: $vdir -> $(priv readlink -f "$vdir")"; return 0 ;;
    none)     die "no $vdir found - nothing to move" ;;
  esac
  vbytes="$(dir_bytes "$vdir")"; vfree="$(free_bytes "$vols")"
  [[ "$vbytes" =~ ^[0-9]+$ && "$vfree" =~ ^[0-9]+$ ]] && (( vfree < vbytes + vbytes/10 )) && die "not enough free space on the internal disk at $vols: need ~$(human $((vbytes + vbytes/10))), have $(human "$vfree")"
  running="$(eng_running docker)"
  printf '\n%s  Plan%s\n' "$B" "$RST"
  say "now        volumes are physically on the drive: $vdir ($(human "$vbytes"))"
  say "target     $vols  (internal disk, free $(human "$vfree")); $vdir becomes a symlink to it"
  say "why        with the volumes on the drive, pulling it out while Docker runs can corrupt a database; on the internal disk it cannot"
  say "kept       the original directory is renamed to $vold and never deleted here (delete it yourself once verified)"
  if [[ -n "$running" ]]; then say "will stop  Docker and every running container:"; sed 's/^/                 - /' <<<"$running"; else say "will stop  Docker (nothing is running)"; fi
  echo
  confirm "Do it? This STOPS Docker$([[ -n "$running" ]] && echo " and the containers above")." always || die "aborted - nothing was changed"
  mkdir -p "$STATE_DIR"; mf="$STATE_DIR/docker-internal-$ts.volumes.jsonl"; vol_manifest docker > "$mf"
  # 'before' sizes are measured on the renamed original, which is where the data will be after the swap
  mf2="$mf.renamed"
  if $DRY_RUN; then cp "$mf" "$mf2"; else jq -c --arg a "$vdir/" --arg b "$vold/" 'if (.mp|startswith($a)) then .mp = $b + (.mp|ltrimstr($a)) else . end' "$mf" > "$mf2"; fi
  CRITICAL=docker
  stop_engine docker
  run_sudo install -d -m 0710 -o root -g root "$vols"
  if ! run_sudo rsync -aHAX --numeric-ids "$vdir"/ "$vols"/; then
    warn "copy failed - nothing was swapped; restarting Docker as it was"; start_engine docker; CRITICAL=""; die "volumes-internal aborted (partial copy in $vols, original untouched)"
  fi
  run_sudo mv "$vdir" "$vold"
  run_sudo ln -s "$vols" "$vdir"
  if ! start_engine docker; then
    warn "Docker did not come up with the symlinked volumes - rolling back"
    run_sudo rm -f "$vdir"; run_sudo mv "$vold" "$vdir"; start_engine docker || warn "could not restart Docker either: check 'journalctl -u docker -n 30'"
    CRITICAL=""; die "volumes-internal rolled back (original restored)"
  fi
  CRITICAL=""
  verify_volumes docker "$mf2" || warn "differences above: the original is intact at $vold; roll back with: sudo systemctl stop docker; sudo rm '$vdir'; sudo mv '$vold' '$vdir'; sudo systemctl start docker"
  echo
  ok "volumes now live on the internal disk ($vols); $vdir is a symlink to it"
  say "original kept: $vold  ($(human "$vbytes")). Free it when you have checked your databases:  sudo rm -rf --one-file-system '$vold'"
  say "your containers were stopped: bring them back with 'docker compose up -d' in each project (their volumes are unchanged)."
}

# ---- safe-eject: the only clean way to remove the drive ----------------------------------------
cmd_safe_eject() {
  local uuid dev mnt r e disk
  uuid="$(conf_get UUID)"; [[ -n "$uuid" ]] || die "no drive chosen yet - run '$0 select' first"
  dev="$(dev_for_uuid "$uuid")"; [[ -n "$dev" ]] || die "the chosen drive is not attached"
  mnt="$(mount_for_uuid "$uuid")"
  section "Safe eject"
  local -a users=()
  if [[ -n "$mnt" ]]; then
    for e in $(detect_engines); do eng_up "$e" || continue; r="$(eng_root_now "$e")"; [[ "$r" == "$mnt"/* ]] && users+=("$e"); done
  fi
  say "drive      $(uuid_desc "$uuid")   mounted: ${mnt:-no}"
  if ((${#users[@]})); then
    for e in "${users[@]}"; do say "in use     $(eng_label "$e") runs on the drive:"; eng_running "$e" | sed 's/^/                 - /'; done
    say "steps      stop those containers, stop the engine(s), sync, unmount, power the drive off"
    say "after      the engine starts on the system disk root when you start it without the drive (the guard does that); its data is on the drive again after you replug and restart"
  else say "steps      sync, unmount, power the drive off (no engine runs on it)"; fi
  echo
  confirm "Stop everything that uses the drive and eject it?" always || die "aborted - nothing was changed"
  need_root
  CRITICAL="${users[0]:-}"
  for e in "${users[@]}"; do
    case $e in
      docker) local ids; ids="$(docker ps -q 2>/dev/null)"; [[ -n "$ids" ]] && run docker stop $ids; run_sudo systemctl stop docker.socket docker ;;
      *)      run ecli "$e" stop -a -t 10 ;;
    esac
  done
  CRITICAL=""
  run sync
  if [[ -n "$mnt" ]]; then
    run_sudo umount "$mnt" || { warn "could not unmount $mnt (busy). Who uses it:  sudo fuser -vm '$mnt'   or   findmnt -R '$mnt'"; die "not ejected: the drive is still in use"; }
  fi
  disk="$(lsblk -no PKNAME "$dev" 2>/dev/null | head -1)"; disk="${disk:+/dev/$disk}"; disk="${disk:-$dev}"
  if have udisksctl; then run udisksctl power-off -b "$disk" || warn "power-off failed; the drive is unmounted, you can unplug it"
  else note "udisksctl not found: the drive is unmounted, you can unplug it"; fi
  $DRY_RUN || ok "drive ejected - safe to unplug"
}

# ---- recover-network: restart containers whose veth was severed by a USB disconnect -----------
# When the USB drive disappears the host network stack resets. The container keeps running
# but loses its eth0 (veth pair severed). Docker port-forward proxies are never activated,
# so the container is unreachable on every published port.  This command detects that state
# and restarts only the affected containers (stop+start, forcing Docker to re-create the
# veth). Run it after devc up/rebuild whenever you suspect a USB-disconnect left a container
# with a working process but no network.
#
# Usage:
#   docker-root-ctl.sh recover-network          restart every networkless running container
#   docker-root-ctl.sh recover-network --dry-run  show what would be restarted, change nothing
#   docker-root-ctl.sh check-network            exit 0 when all running containers have an IP
cmd_recover_network() {
  have docker || die "docker not found"
  local dry="${DRY_RUN:-false}"
  section "Network recovery"
  docker info >/dev/null 2>&1 || die "docker is not running - start it first"
  # Collect running containers that have NO IP on any network (empty IPAddress + empty
  # per-network IPAddress entries) - the veth was lost so Docker reports no network.
  local ids broken=() name id ip networks
  mapfile -t ids < <(docker ps -q 2>/dev/null)
  if ((${#ids[@]} == 0)); then note "no running containers"; return 0; fi
  for id in "${ids[@]}"; do
    name="$(docker inspect -f '{{.Name}}' "$id" 2>/dev/null | ltrimstr '/' 2>/dev/null || docker inspect -f '{{.Name}}' "$id" | sed 's|^/||')"
    ip="$(docker inspect -f '{{.NetworkSettings.IPAddress}}' "$id" 2>/dev/null)"
    if [[ -z "$ip" ]]; then
      # Also check per-network IPs (containers on custom networks)
      networks="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$id" 2>/dev/null)"
      if [[ -z "$networks" ]]; then
        broken+=("$id")
        warn "container $name ($id): no IP address - veth severed, needs restart"
      fi
    fi
  done
  if ((${#broken[@]} == 0)); then ok "all ${#ids[@]} running container(s) have network connectivity"; return 0; fi
  note "${#broken[@]} container(s) have no network."
  if $dry; then note "[dry-run] would restart: ${broken[*]}"; return 0; fi
  confirm "Restart ${#broken[@]} networkless container(s)?" always || { note "aborted - nothing was changed"; return 1; }
  local rc=0
  for id in "${broken[@]}"; do
    name="$(docker inspect -f '{{.Name}}' "$id" 2>/dev/null | sed 's|^/||')"
    say "restarting $name ($id)..."
    if docker restart "$id" >/dev/null 2>&1; then
      ip="$(docker inspect -f '{{.NetworkSettings.IPAddress}}' "$id" 2>/dev/null)"
      [[ -z "$ip" ]] && ip="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$id" 2>/dev/null)"
      if [[ -n "$ip" ]]; then ok "$name: back online ($ip)"
      else warn "$name: restarted but STILL has no IP - try 'devc down && devc up'"; rc=1; fi
    else warn "$name: docker restart failed"; rc=1; fi
  done
  local marker="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/docker-root-ctl/network-recovery-needed"
  rm -f "$marker" 2>/dev/null || true
  return $rc
}
cmd_check_network() {
  have docker || die "docker not found"
  docker info >/dev/null 2>&1 || { warn "docker is not running"; return 1; }
  local ids; mapfile -t ids < <(docker ps -q 2>/dev/null)
  ((${#ids[@]} == 0)) && { ok "no running containers"; return 0; }
  local bad=0 id ip networks name
  for id in "${ids[@]}"; do
    ip="$(docker inspect -f '{{.NetworkSettings.IPAddress}}' "$id" 2>/dev/null)"
    [[ -z "$ip" ]] && networks="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$id" 2>/dev/null)"
    if [[ -z "$ip" && -z "$networks" ]]; then
      name="$(docker inspect -f '{{.Name}}' "$id" 2>/dev/null | sed 's|^/||')"
      warn "$name ($id): no IP - network broken"
      bad=$((bad+1))
    fi
  done
  if ((bad > 0)); then
    say "run 'docker-root-ctl.sh recover-network' to fix, or 'devc down && devc up' for a full restart"
    return 1
  fi
  ok "all ${#ids[@]} running container(s) have network connectivity"
}

# ---- to-usb / to-system (also the wizard's actions) ------------------------------------------
do_to_usb() {
  have jq && have rsync && have python3 || die "need jq, rsync and python3"
  resolve_engines
  local uuid; uuid="$(conf_get UUID)"
  if [[ -n "$uuid" && -n "$(dev_for_uuid "$uuid")" ]] && confirm "Use the saved drive: $(uuid_desc "$uuid")?"; then SEL_UUID="$uuid"
  else select_drive || die "no drive selected - nothing was changed"; conf_set UUID "$SEL_UUID"; fi
  fs_ok "$(fstype_for_uuid "$SEL_UUID")" || die "that filesystem cannot hold a container root"
  ensure_mounted "$SEL_UUID"
  preflight_root_space
  need_root
  # Guard FIRST, then the switch: the guard runs at every engine start, so it has to be in
  # place (and the mode flag set - see switch_engine) before the first start on the USB root.
  local e need=() 
  for e in "${SEL_ENGINES[@]}"; do [[ "$(guard_state "$e")" == ok ]] || need+=("$e"); done
  echo
  for e in "${SEL_ENGINES[@]}"; do say "unplug-guard, $(eng_label "$e"): $(guard_line "$e")"; done
  if ((${#need[@]})); then
    warn "recommended: install/repair the guard as part of this switch - it checks the drive at every start (the engine falls back to the system disk instead of starting empty) and stops Docker if the drive disappears; a sudden yank cannot be made fully safe."
    if confirm_yes "Install/repair the unplug-guard for: $(printf '%s ' "${need[@]}")BEFORE switching?"; then
      GUARD_PRECONFIRMED=true install_guard_for "${need[@]}"
    else warn "Continuing WITHOUT a guard: unplugging the drive later leaves the engine without its data until you replug it."; fi
  else ok "unplug-guard already installed and active for every selected engine - nothing to do"; fi
  local rc=0
  for e in "${SEL_ENGINES[@]}"; do switch_engine "$e" usb || rc=1; done
  return $rc
}
do_to_system() {
  have jq && have rsync || die "need jq and rsync"
  resolve_engines
  preflight_root_space
  need_root
  local e rc=0
  for e in "${SEL_ENGINES[@]}"; do switch_engine "$e" system || rc=1; done
  return $rc
}
pick_engines() { # sets ENGINE_OPT from a menu when more than one engine exists
  local -a engs; mapfile -t engs < <(detect_engines)
  ((${#engs[@]})) || die "no docker / podman found"
  if ((${#engs[@]} == 1)); then ENGINE_OPT="${engs[0]}"; return 0; fi
  local -a args=(); local i=0 e
  for e in "${engs[@]}"; do i=$((i+1)); args+=("$i" "$(eng_label "$e") - now at $(eng_root_now "$e")"); done
  args+=("$((i+1))" "All of the above")
  local pick; pick=$(menu "Which engine?" "Docker and Podman are switched separately." "${args[@]}") || return 1
  if [[ "$pick" == "$((i+1))" ]]; then ENGINE_OPT="all"; else ENGINE_OPT="${engs[$((pick-1))]}"; fi
}
guard_menu_label() { # one label for the menu entry, from the state of every detected engine
  local e s missing=() stale=() n=0
  for e in $(detect_engines); do n=$((n+1)); s="$(guard_state "$e")"
    case $s in missing) missing+=("$(eng_label "$e")");; stale:*) stale+=("$(eng_label "$e")");; esac
  done
  if ((${#missing[@]})); then echo "Install the unplug-guard: checks the drive at every Docker start, stops Docker if the drive disappears (a sudden yank can't be made fully safe) - NOT installed for: ${missing[*]}"
  elif ((${#stale[@]})); then echo "Repair the unplug-guard (checks the drive at every start, stops Docker if it disappears) - stale for: ${stale[*]}"
  else echo "Reinstall / repair the unplug-guard (already installed and active; a sudden yank can't be made fully safe)"; fi
}
vols_menu_label() {
  if ! have docker; then echo "Keep the volumes on the internal disk (docker not installed)"; return; fi
  case "$(docker_volumes_state 2>/dev/null)" in
    usb)      echo "Move the Docker volumes (databases) to the INTERNAL disk - RECOMMENDED: they are on the USB now" ;;
    internal) echo "Keep the volumes on the internal disk (already the case)" ;;
    unknown)  echo "Move the Docker volumes to the internal disk (unknown whether needed - run 'sudo -v' first to check)" ;;
    *)        echo "Keep the volumes on the internal disk (Docker is on the system disk: nothing to do)" ;;
  esac
}
wizard() {
  section "container-storage switch (docker / podman <-> USB drive)"
  note "Nothing is formatted or deleted. Data goes into a folder on the drive; the old root stays as your rollback."
  cmd_status || true
  local a
  while true; do
    a=$(menu "What do you want to do?" "Pick a number. You are asked once before anything is stopped." \
        1 "Switch to the USB drive" 2 "Switch back to the system disk" 3 "Show status" 4 "$(guard_menu_label)" \
        5 "$(vols_menu_label)" 6 "Safe eject: stop the containers and Docker, unmount, power the drive off" 7 "Quit") || { note "bye"; return 0; }
    case "$a" in
      1) pick_engines && do_to_usb ;;
      2) pick_engines && do_to_system ;;
      3) cmd_status ;;
      4) pick_engines && cmd_install_guard ;;
      5) cmd_volumes_internal ;;
      6) cmd_safe_eject ;;
      7) return 0 ;;
    esac
    ENGINE_OPT=""
  done
}

# ---- arg parsing -----------------------------------------------------------------------------
while (($#)); do
  case "$1" in
    --dry-run|-n) DRY_RUN=true ;;
    --yes|-y)     ASSUME_YES=true ;;
    --fresh)      FRESH=true ;;
    --volumes-on-usb) VOLS_INTERNAL=false; VOLS_FLAG_SET=true ;;
    --podman)     ENGINE_OPT="all" ;;
    --engine)     shift; ENGINE_OPT="${1:-}" ;;
    --engine=*)   ENGINE_OPT="${1#--engine=}" ;;
    --help|-h|help) grep -E '^#( |$)' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) die "unknown option: $1 (try --help)" ;;
    *)  [[ -z "$CMD" ]] && CMD="$1" || die "one command at a time" ;;
  esac
  shift
done

case "${CMD:-wizard}" in
  wizard)        wizard ;;
  list)          cmd_list ;;
  select)        cmd_select ;;
  status)        cmd_status ;;
  to-usb)        do_to_usb ;;
  to-system)     do_to_system ;;
  install-guard) cmd_install_guard ;;
  guard)         cmd_guard ;;
  volumes-internal) cmd_volumes_internal ;;
  safe-eject)    cmd_safe_eject ;;
  recover-network) cmd_recover_network ;;
  check-network)  cmd_check_network ;;
  *) die "unknown command: $CMD (try --help)" ;;
esac
