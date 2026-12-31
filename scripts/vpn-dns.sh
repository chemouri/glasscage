#!/bin/bash
# OpenVPN --up / --down hook: swap /etc/resolv.conf for the duration of the
# tunnel. Runs as root, invoked by openvpn with --script-security 2.
#
# This is load-bearing, not polish. The container resolves via 169.254.254.53
# and the LAN router (e.g. 192.168.x.1). Neither has an explicit route, so
# `redirect-gateway` sends both into the tunnel - where the VPN provider cannot
# reach your private LAN. Without this hook, DNS dies the moment the VPN
# connects and every lookup times out.
#
# Swapping it also closes the obvious leak: with the tunnel up, name lookups
# stop going to your router.
#
# openvpn passes the pushed options as foreign_option_1..N, each of the form
# "dhcp-option DNS 10.41.0.1". `dev` and the rest of openvpn's env are ignored.
set -uo pipefail

RESOLV="/etc/resolv.conf"
BACKUP="${VPN_STATE_DIR:-/home/vscode/.riseup-vpn}/resolv.conf.orig"
# Fallback resolvers if the gateway pushes none. Quad9 unfiltered-but-private;
# only reached through the tunnel, so it never sees the container's real IP.
FALLBACK_DNS="${VPN_FALLBACK_DNS:-9.9.9.9 149.112.112.112}"

log() { echo "[vpn-dns] $*"; }

collect_pushed_dns() {
  local i=1 var val out=""
  while :; do
    var="foreign_option_$i"
    val="${!var:-}"
    [ -n "$val" ] || break
    # shellcheck disable=SC2086
    set -- $val
    [ "${1:-}" = "dhcp-option" ] && [ "${2:-}" = "DNS" ] && out="$out ${3:-}"
    i=$((i + 1))
  done
  echo "$out"
}

case "${script_type:-${1:-}}" in
  up)
    # Save the original once. If a previous run crashed without restoring, the
    # existing backup is the real original - don't overwrite it with the
    # tunnel's own resolv.conf.
    if [ ! -f "$BACKUP" ]; then
      mkdir -p "$(dirname "$BACKUP")" 2>/dev/null || true
      cp "$RESOLV" "$BACKUP" 2>/dev/null && log "saved original resolv.conf -> $BACKUP"
    fi
    dns="$(collect_pushed_dns)"
    combined=""
    count=0
    for s in $dns $FALLBACK_DNS; do
      case " $combined " in
        *" $s "*) ;;
        *)
          if [ "$count" -lt 3 ]; then
            combined="$combined $s"
            count=$((count + 1))
          fi
          ;;
      esac
    done
    dns="$combined"
    {
      echo "# Written by vpn-dns.sh while the VPN is up."
      echo "# The original is at $BACKUP and is restored on disconnect."
      for s in $dns; do echo "nameserver $s"; done
      echo "options edns0 trust-ad timeout:2 attempts:2"
    } > "$RESOLV" 2>/dev/null && log "resolv.conf now points at:$dns"
    if [ -x /usr/local/bin/sentinel ] && { iptables -L GLASSTAP_DNS >/dev/null 2>&1 || iptables -L GLASSGATE_DNS >/dev/null 2>&1; }; then
      /usr/local/bin/sentinel refresh-dns-guard >/dev/null 2>&1 || true
    fi
    ;;
  down)
    if [ -f "$BACKUP" ]; then
      cp "$BACKUP" "$RESOLV" 2>/dev/null && rm -f "$BACKUP" && log "restored original resolv.conf"
      if [ -x /usr/local/bin/sentinel ] && { iptables -L GLASSTAP_DNS >/dev/null 2>&1 || iptables -L GLASSGATE_DNS >/dev/null 2>&1; }; then
        /usr/local/bin/sentinel refresh-dns-guard >/dev/null 2>&1 || true
      fi
    else
      log "no saved resolv.conf to restore (already restored?)"
    fi
    ;;
  *)
    echo "Usage: vpn-dns.sh {up|down}   (normally invoked by openvpn)" >&2
    exit 1
    ;;
esac
exit 0
