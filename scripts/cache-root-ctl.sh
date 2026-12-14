#!/usr/bin/env bash
# cache-root-ctl.sh - move the ~/.cache directory to an external USB drive and back.
#
# Run it with NO arguments: an interactive wizard lists the USB drives and walks
# the switch step by step.
#
# Commands:
#   list       - list available USB partitions
#   status     - show where ~/.cache currently is
#   provision  - select USB drive, mount it, and prepare the target directory
#   on         - switch ~/.cache to the USB drive (symlink)
#   off        - switch ~/.cache back to the internal disk (normal directory)

set -uo pipefail

CONF="${XDG_CONFIG_HOME:-$HOME/.config}/cache-root-ctl.conf"
CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}"
# Using a specific subdirectory on the USB to not clutter the root
USB_SUBDIR="cache-root-usb"

DRY_RUN=false
ASSUME_YES=false
[[ "${CRC_ASSUME:-}" =~ ^(1|yes|true)$ ]] && ASSUME_YES=true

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

run() {
  if $DRY_RUN; then printf '  %s[dry-run]%s %s\n' "$YLW" "$RST" "$*"; return 0; fi
  printf '  %s$ %s%s\n' "$DIM" "$*" "$RST"; "$@"
}
run_sudo() {
  if [[ $EUID -eq 0 ]]; then run "$@"; return; fi
  if $DRY_RUN; then printf '  %s[dry-run]%s sudo %s\n' "$YLW" "$RST" "$*"; return 0; fi
  printf '  %s$ sudo %s%s\n' "$DIM" "$*" "$RST"; sudo "$@"
}

confirm() {
  local q="$1" always="${2:-}" a
  if $DRY_RUN; then note "[dry-run] auto-confirm: $q"; return 0; fi
  if $ASSUME_YES && [[ -z "$always" ]]; then return 0; fi
  if have whiptail && [[ -t 0 && -t 1 ]]; then whiptail --title "cache-root-ctl" --yesno "$q" 16 76; return $?; fi
  read -r -p "  ? $q [y/N] " a || return 1
  [[ "$a" =~ ^[Yy]$ ]]
}
confirm_yes() {
  local q="$1" a
  if $DRY_RUN; then note "[dry-run] auto-confirm: $q"; return 0; fi
  if $ASSUME_YES; then return 0; fi
  if have whiptail && [[ -t 0 && -t 1 ]]; then whiptail --title "cache-root-ctl" --yesno "$q" 16 76; return $?; fi
  read -r -p "  ? $q [Y/n] " a || return 1
  [[ -z "$a" || "$a" =~ ^[Yy]$ ]]
}

menu() {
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

conf_get() { [[ -f "$CONF" ]] && sed -n "s/^$1=//p" "$CONF" | tail -1; }
conf_set() {
  $DRY_RUN && { note "[dry-run] would set $1=$2 in $CONF"; return 0; }
  mkdir -p "$(dirname "$CONF")"; touch "$CONF"
  grep -v "^$1=" "$CONF" > "$CONF.tmp" || true
  printf '%s=%s\n' "$1" "$2" >> "$CONF.tmp"; mv "$CONF.tmp" "$CONF"
}

path_fs() { local p="$1"; while [[ ! -e "$p" && "$p" != / ]]; do p="$(dirname "$p")"; done; findmnt -no FSTYPE -T "$p" 2>/dev/null | head -1; }
fs_ok()   { case "$1" in ext4|btrfs|xfs) return 0;; *) return 1;; esac; }
free_bytes() { local p="$1"; while [[ ! -e "$p" && "$p" != / ]]; do p="$(dirname "$p")"; done; df -B1 --output=avail "$p" 2>/dev/null | tail -1 | tr -d ' '; }
dir_bytes() { local n; n=$(du -sxb "$1" 2>/dev/null || true); echo "${n%%[[:space:]]*}"; }

usb_partitions() {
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
    note "A brand-new drive needs a filesystem first (ext4/xfs/btrfs recommended)."
    return 1
  fi
  printf '  %-14s %-7s %-8s %-9s %-14s %-38s %s\n' DEVICE FS SIZE FREE LABEL UUID MOUNT
  local n f s l u m fr
  while IFS='|' read -r n f s l u m; do
    fr="-"; [[ "$m" != "-" ]] && fr="$(human "$(free_bytes "$m")")"
    printf '  %-14s %-7s %-8s %-9s %-14s %-38s %s%s\n' "$n" "$f" "$s" "$fr" "$l" "$u" "$m" "$(fs_ok "$f" || echo "   <- NOT ideal: Linux fs recommended")"
  done <<<"$out"
}

select_drive() {
  SEL_UUID=""
  local out; out="$(usb_partitions)"
  if [[ -z "$out" ]]; then cmd_list; return 1; fi
  local -a args=() uuids=() fss=() devs=(); local i=0 n f s l u m fr
  while IFS='|' read -r n f s l u m; do
    i=$((i+1)); uuids+=("$u"); fss+=("$f"); devs+=("$n")
    fr=""; [[ "$m" != "-" ]] && fr="  free $(human "$(free_bytes "$m")")"
    args+=("$i" "$n  $f  $s  label=$l$fr  $(fs_ok "$f" || echo '[warning: not a Linux fs]')")
  done <<<"$out"
  local pick; pick=$(menu "Pick the USB drive for ~/.cache" "Kept by UUID." "${args[@]}") || return 1
  [[ "$pick" =~ ^[0-9]+$ && "$pick" -ge 1 && "$pick" -le ${#uuids[@]} ]] || return 1
  if ! fs_ok "${fss[$((pick-1))]}"; then
    warn "'${fss[$((pick-1))]}' is not a native Linux filesystem."
    note "It might still work for ~/.cache, but ext4/btrfs/xfs is recommended."
    confirm "Continue anyway?" || return 1
  fi
  SEL_UUID="${uuids[$((pick-1))]}"
  return 0
}

ensure_mounted() {
  local uuid="$1" dev; dev="$(dev_for_uuid "$uuid")"
  [[ -n "$dev" ]] || die "drive $uuid is not attached - plug it in"
  MNT="$(mount_for_uuid "$uuid")"
  if [[ -z "$MNT" ]]; then
    note "$dev is attached but not mounted."
    confirm "Mount it now?" || die "aborted - nothing was changed"
    if $DRY_RUN; then MNT="/mnt/cache-root-usb"; note "[dry-run] would mount $dev"; return 0; fi
    udisksctl mount -b "$dev" >/dev/null 2>&1 || { run_sudo mkdir -p /mnt/cache-root-usb && run_sudo mount "$dev" /mnt/cache-root-usb; }
    MNT="$(mount_for_uuid "$uuid")"; [[ -n "$MNT" ]] || die "mount failed"
  fi
  return 0
}

cmd_status() {
  section "Status of ~/.cache"
  if [[ -L "$CACHE_DIR" ]]; then
    local target; target="$(readlink -f "$CACHE_DIR")"
    if [[ -d "$target" ]]; then
      ok "$CACHE_DIR is a symlink to $target (directory exists)"
    else
      warn "$CACHE_DIR is a BROKEN symlink to $target (directory missing/drive unplugged)"
    fi
  elif [[ -d "$CACHE_DIR" ]]; then
    ok "$CACHE_DIR is a regular directory on $(path_fs "$CACHE_DIR")"
  else
    warn "$CACHE_DIR does not exist"
  fi

  local uuid; uuid="$(conf_get UUID)"
  if [[ -n "$uuid" ]]; then
    local m; m="$(mount_for_uuid "$uuid")"
    if [[ -n "$m" ]]; then
      ok "Saved USB drive is attached and mounted at $m"
    else
      warn "Saved USB drive (UUID=$uuid) is NOT currently mounted"
    fi
  else
    note "No USB drive provisioned yet"
  fi
}

cmd_provision() {
  section "Provision USB drive"
  select_drive || die "no drive selected"
  conf_set UUID "$SEL_UUID"
  ok "stored UUID=$SEL_UUID"
  
  ensure_mounted "$SEL_UUID"
  local usb_dir="$MNT/$USB_SUBDIR"
  if [[ ! -d "$usb_dir" ]]; then
    if $DRY_RUN; then
      note "[dry-run] would create directory $usb_dir"
    else
      if ! mkdir -p "$usb_dir" 2>/dev/null; then
        say "Needs sudo to create the directory on the USB drive..."
        run_sudo mkdir -p "$usb_dir" || die "failed to create $usb_dir"
        run_sudo chown -R "$USER":"$(id -gn)" "$usb_dir" || warn "could not change ownership"
      fi
      ok "created $usb_dir on the USB drive"
    fi
  else
    if [[ ! -w "$usb_dir" ]]; then
      say "Needs sudo to take ownership of the USB directory..."
      run_sudo chown -R "$USER":"$(id -gn)" "$usb_dir" || warn "could not change ownership"
    fi
    ok "$usb_dir already exists on the USB drive"
  fi
}

cmd_on() {
  section "Turn ON USB cache"
  local uuid; uuid="$(conf_get UUID)"
  if [[ -z "$uuid" ]]; then
    warn "No USB drive provisioned yet. Running provision step first."
    cmd_provision
    uuid="$(conf_get UUID)"
  fi

  ensure_mounted "$uuid"
  local usb_dir="$MNT/$USB_SUBDIR"
  
  if [[ ! -d "$usb_dir" ]]; then
    warn "Directory $usb_dir not found on USB. Creating it..."
    if ! mkdir -p "$usb_dir" 2>/dev/null; then
      say "Needs sudo to create the directory on the USB drive..."
      run_sudo mkdir -p "$usb_dir" || die "failed to create $usb_dir"
      run_sudo chown -R "$USER":"$(id -gn)" "$usb_dir" || warn "could not change ownership"
    fi
  else
    if [[ ! -w "$usb_dir" ]]; then
      say "Needs sudo to take ownership of the USB directory..."
      run_sudo chown -R "$USER":"$(id -gn)" "$usb_dir" || warn "could not change ownership"
    fi
  fi

  if [[ -L "$CACHE_DIR" ]]; then
    local t; t="$(readlink -f "$CACHE_DIR")"
    [[ "$t" == "$usb_dir" ]] && { ok "already switched ON (symlink points to $usb_dir)"; return 0; }
    warn "$CACHE_DIR is already a symlink to $t"
    confirm "Overwrite it and point to $usb_dir?" || die "aborted"
  fi

  local action="1" # default action is to delete to save space
  if [[ -d "$CACHE_DIR" && ! -L "$CACHE_DIR" ]]; then
    local size; size="$(dir_bytes "$CACHE_DIR")"
    [[ -z "$size" ]] && size=0
    say "Current local ~/.cache size: $(human "$size")"
    say "What do you want to do with the existing local cache?"
    local pick; pick=$(menu "Existing Cache Action" "" \
      "1" "Permanently delete it to free up $(human "$size") on the internal disk (recommended)" \
      "2" "Move it: Copy to USB -> Ask to delete local -> Ask to switch" \
      "3" "Keep it: Rename it to ~/.cache.old.<date> (uses extra space locally)") || die "aborted"
    action="$pick"
  fi

  if $DRY_RUN; then
    if [[ "$action" == "1" ]]; then note "[dry-run] would rm -rf $CACHE_DIR"; fi
    if [[ "$action" == "2" ]]; then note "[dry-run] would rsync $CACHE_DIR to $usb_dir, ask to delete, ask to switch"; fi
    if [[ "$action" == "3" ]]; then note "[dry-run] would rename $CACHE_DIR to $CACHE_DIR.old"; fi
    note "[dry-run] would symlink $CACHE_DIR to $usb_dir"
    return 0
  fi

  if [[ -d "$CACHE_DIR" && ! -L "$CACHE_DIR" ]]; then
    case "$action" in
      2)
        say "Copying cache data to USB... (this might take a while)"
        rsync -aHAX --info=progress2 "$CACHE_DIR"/ "$usb_dir"/ || warn "rsync had some errors (some files might be in use), but proceeding anyway"
        if confirm_yes "Copy finished. Delete the original local cache to free up space?"; then
          say "Deleting local cache data to free up space..."
          rm -rf "$CACHE_DIR"
        else
          say "Renaming local cache to .cache.old instead..."
          mv "$CACHE_DIR" "${CACHE_DIR}.old.$(date +%Y%m%d%H%M%S)"
        fi
        if ! confirm_yes "Ready to switch ~/.cache to point to the USB drive now?"; then
          die "Aborted before switching. Your data is on the USB, and the old cache was deleted/renamed."
        fi
        ;;
      1)
        say "Deleting local cache data to free up space..."
        rm -rf "$CACHE_DIR"
        ;;
      3)
        mv "$CACHE_DIR" "${CACHE_DIR}.old.$(date +%Y%m%d%H%M%S)"
        ;;
    esac
  fi

  if [[ -L "$CACHE_DIR" ]]; then
    rm -f "$CACHE_DIR"
  fi

  ln -s "$usb_dir" "$CACHE_DIR"
  ok "Done! ~/.cache is now ON the USB drive ($usb_dir)"
}

cmd_off() {
  section "Turn OFF USB cache"
  
  if [[ ! -L "$CACHE_DIR" ]]; then
    die "$CACHE_DIR is not a symlink. It's already OFF."
  fi

  local t; t="$(readlink -f "$CACHE_DIR")"
  
  local action="empty"
  if [[ -d "$t" ]]; then
    local size; size="$(dir_bytes "$t")"
    [[ -z "$size" ]] && size=0
    say "Current USB cache size: $(human "$size")"
    if confirm "Do you want to copy the cache data from the USB back to your internal disk? (Usually no, just let it regenerate)" always; then
      action="copy"
    fi
  else
    warn "The target $t is missing (USB not mounted?). We will just remove the symlink."
  fi

  if $DRY_RUN; then
    if [[ "$action" == "copy" ]]; then note "[dry-run] would copy contents from $t to new $CACHE_DIR"; fi
    note "[dry-run] would remove symlink $CACHE_DIR"
    note "[dry-run] would create new $CACHE_DIR directory"
    return 0
  fi

  rm -f "$CACHE_DIR"
  mkdir -p "$CACHE_DIR"

  if [[ "$action" == "copy" && -d "$t" ]]; then
    say "Copying cache data back to system... (this might take a while)"
    rsync -aHAX --info=progress2 "$t"/ "$CACHE_DIR"/ || warn "rsync had some errors, but proceeding anyway"
  fi

  ok "Done! ~/.cache is now OFF the USB drive (regular local directory)."
}

wizard() {
  local choices=()
  choices+=(1 "Status")
  choices+=(2 "Provision (select and init USB drive)")
  choices+=(3 "Turn ON  (move ~/.cache to USB)")
  choices+=(4 "Turn OFF (restore ~/.cache to internal disk)")

  local act; act="$(menu "Cache Root Control" "What do you want to do?" "${choices[@]}")" || return 0
  case "$act" in
    1) cmd_status ;;
    2) cmd_provision ;;
    3) cmd_on ;;
    4) cmd_off ;;
  esac
}

case "${1:-}" in
  "")            wizard ;;
  list)          cmd_list ;;
  status)        cmd_status ;;
  provision)     cmd_provision ;;
  on)            cmd_on ;;
  off)           cmd_off ;;
  --help|-h)     grep '^#' "$0" | cut -c3- ;;
  *)             die "unknown command: $1" ;;
esac
