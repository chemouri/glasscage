#!/bin/sh
# Non-SUID Polkit pkexec(1) compatibility shim for headless containers.
#
# Glasscage containers have no systemd, logind, system D-Bus, or polkitd;
# privilege elevation is passwordless sudo. Real pkexec fails without an auth
# authority (and SUID pkexec widens attack surface). This shim bridges callers
# that hardcode `pkexec` (e.g. REA/Hopper, npm sudo-prompt, GUI installers) to
# `sudo -n`, preserving PKEXEC_UID and the target program's exact exit code.
#
# Installed at /usr/local/bin/pkexec (0755, non-SUID) and symlinked at
# /usr/bin/pkexec via dpkg-divert so PATH and hardcoded callers both work.
set -u

usage() {
  cat <<'EOF'
pkexec --version |
       --help |
       --disable-internal-agent |
       [--keep-cwd] [--user username] [PROGRAM] [ARGUMENTS...]
EOF
}

die_shim() {
  printf 'pkexec: %s\n' "$1" >&2
  exit 127
}

target_user=""
target_user_set=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --version)
      printf 'pkexec version 124 (glasscage shim)\n'
      exit 0
      ;;
    --help)
      usage
      exit 0
      ;;
    --disable-internal-agent|--keep-cwd)
      shift
      ;;
    --user)
      if [ "$target_user_set" -eq 1 ]; then
        die_shim "--user may only be specified once"
      fi
      if [ "$#" -lt 2 ] || [ -z "$2" ]; then
        die_shim "--user requires a non-empty username"
      fi
      target_user="$2"
      target_user_set=1
      shift 2
      ;;
    --user=*)
      if [ "$target_user_set" -eq 1 ]; then
        die_shim "--user may only be specified once"
      fi
      val="${1#--user=}"
      if [ -z "$val" ]; then
        die_shim "--user requires a non-empty username"
      fi
      target_user="$val"
      target_user_set=1
      shift
      ;;
    --)
      shift
      break
      ;;
    -*)
      die_shim "unknown option: $1"
      ;;
    *)
      break
      ;;
  esac
done

caller_uid="$(id -u)"

# Per pkexec(1), when no PROGRAM is given, run the target user's default shell.
if [ "$#" -eq 0 ]; then
  lookup_user="${target_user:-root}"
  user_shell=""
  if command -v getent >/dev/null 2>&1; then
    user_shell="$(getent passwd "$lookup_user" 2>/dev/null | cut -d: -f7)"
  fi
  set -- "${user_shell:-/bin/sh}"
fi

# True when the effective target account is root (uid 0 or username root).
is_root_target() {
  [ -z "$target_user" ] || [ "$target_user" = "root" ] || [ "$target_user" = "0" ]
}

# True when /var/lib/apt/lists already contains at least one *_Packages* index.
apt_lists_populated() {
  lists_dir="${GLASSCAGE_APT_LISTS_DIR:-/var/lib/apt/lists}"
  for f in "$lists_dir"/*_Packages*; do
    if [ -e "$f" ]; then
      return 0
    fi
  done
  return 1
}

# True when invoking apt-get/apt `install` with at least one repo package name
# (not exclusively local .deb paths) while APT lists are empty.
needs_apt_update() {
  prog_base="$(basename "$1")"
  case "$prog_base" in
    apt-get|apt) ;;
    *) return 1 ;;
  esac

  is_root_target || return 1
  apt_lists_populated && return 1

  shift
  subcmd=""
  skip_next=0
  end_opts=0
  has_repo_pkg=0

  for arg in "$@"; do
    if [ "$skip_next" -eq 1 ]; then
      skip_next=0
      continue
    fi
    if [ "$end_opts" -eq 0 ]; then
      case "$arg" in
        --)
          end_opts=1
          continue
          ;;
        -o|--option|-t|--target-release|--default-release|-c|--config-file|-a|--host-architecture|--dpkg-options)
          skip_next=1
          continue
          ;;
        -*)
          continue
          ;;
      esac
    fi

    if [ -z "$subcmd" ]; then
      subcmd="$arg"
      if [ "$subcmd" != "install" ]; then
        return 1
      fi
      continue
    fi

    # Skip local .deb paths (relative or absolute); only repo package names
    # require populated APT index files.
    case "$arg" in
      /*|./*|../*|*.deb) ;;
      *) has_repo_pkg=1 ;;
    esac
  done

  [ "$subcmd" = "install" ] && [ "$has_repo_pkg" -eq 1 ]
}

prog="$1"

# Verify non-interactive sudo works before handing off, so auth failure maps to
# pkexec's exit code 127 while any real command failure preserves its exact code.
if [ "$caller_uid" -eq 0 ] && is_root_target; then
  if needs_apt_update "$@"; then
    printf 'pkexec: APT lists are empty; running %s update first...\n' "$(basename "$prog")" >&2
    if ! env DEBIAN_FRONTEND=noninteractive "$prog" update >&2; then
      printf 'pkexec: warning: %s update failed; continuing with requested command\n' "$(basename "$prog")" >&2
    fi
  fi
  exec env "PKEXEC_UID=$caller_uid" "$@"
fi

if [ "$caller_uid" -eq 0 ]; then
  exec sudo -n -u "$target_user" env "PKEXEC_UID=$caller_uid" "$@"
fi

if ! command -v sudo >/dev/null 2>&1; then
  die_shim "sudo is not available for privilege elevation"
fi

if ! sudo -n true >/dev/null 2>&1; then
  die_shim "non-interactive sudo authorization failed"
fi

if needs_apt_update "$@"; then
  printf 'pkexec: APT lists are empty; running %s update first...\n' "$(basename "$prog")" >&2
  if ! sudo -n env DEBIAN_FRONTEND=noninteractive "$prog" update >&2; then
    printf 'pkexec: warning: %s update failed; continuing with requested command\n' "$(basename "$prog")" >&2
  fi
fi

if is_root_target; then
  exec sudo -n env "PKEXEC_UID=$caller_uid" "$@"
else
  # Many container sudoers rules grant `(root) NOPASSWD: ALL` rather than
  # `(ALL) NOPASSWD: ALL`, so hop through root before dropping to target_user.
  exec sudo -n sudo -n -u "$target_user" env "PKEXEC_UID=$caller_uid" "$@"
fi
