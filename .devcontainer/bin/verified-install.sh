#!/usr/bin/env bash
# Download, SHA-256 verify, optionally transform, and execute a remote installer.
# Usage:
#   verified-install.sh [--shell bash|sh] [--sed EXPR]... [--] <url> <sha256> [args...]
#
# Fails closed on download failure, invalid digest format, or checksum mismatch.
set -euo pipefail

shell_bin="bash"
sed_exprs=()

while [ $# -gt 0 ]; do
  case "$1" in
    --shell)
      [ $# -ge 2 ] || { echo "verified-install: missing value for --shell" >&2; exit 2; }
      shell_bin="$2"
      shift 2
      ;;
    --sed)
      [ $# -ge 2 ] || { echo "verified-install: missing value for --sed" >&2; exit 2; }
      sed_exprs+=("$2")
      shift 2
      ;;
    --)
      shift
      break
      ;;
    -*)
      echo "verified-install: unknown option: $1" >&2
      exit 2
      ;;
    *)
      break
      ;;
  esac
done

if [ $# -lt 2 ]; then
  echo "Usage: verified-install.sh [--shell bash|sh] [--sed EXPR]... [--] <url> <sha256> [args...]" >&2
  exit 2
fi
url="$1"
expected="$2"
shift 2

case "$shell_bin" in
  bash|sh) ;;
  *) echo "verified-install: unsupported shell '$shell_bin' (expected bash or sh)" >&2; exit 2 ;;
esac

if ! [[ "$expected" =~ ^[0-9a-f]{64}$ ]]; then
  echo "verified-install: invalid SHA-256 digest '$expected' for $url" >&2
  exit 2
fi

tmp_script="$(mktemp /tmp/verified-install.XXXXXX)"
tmp_patched=""
cleanup() {
  rm -f "$tmp_script" ${tmp_patched:+"$tmp_patched"}
}
trap cleanup EXIT

curl -fsSL --retry 5 --retry-all-errors --retry-delay 2 "$url" -o "$tmp_script"

actual="$(sha256sum "$tmp_script" | awk '{print $1}')"
if [ "$actual" != "$expected" ]; then
  echo "verified-install: SHA-256 mismatch for $url" >&2
  echo "  expected: $expected" >&2
  echo "  actual:   $actual" >&2
  echo "  Refusing to execute unverified installer. Inspect upstream changes and update .devcontainer/installer-sha256s.txt and .devcontainer/Dockerfile." >&2
  exit 1
fi

if [ "${#sed_exprs[@]}" -gt 0 ]; then
  tmp_patched="$(mktemp /tmp/verified-install-patched.XXXXXX)"
  sed_args=()
  for expr in "${sed_exprs[@]}"; do
    sed_args+=(-e "$expr")
  done
  sed "${sed_args[@]}" "$tmp_script" > "$tmp_patched"
  "$shell_bin" "$tmp_patched" "$@"
else
  "$shell_bin" "$tmp_script" "$@"
fi
