#!/bin/bash
# Control script for RiseupVPN, the sandbox's egress VPN.
#
# Runs INSIDE the devcontainer (it's on the writable /workspace bind mount).
# Called on every container start by startup.d/40-vpn.sh, and by hand via
# `devc vpn <cmd>`. Everything here is idempotent - safe to re-run.
#
# WHY RISEUP: free, no account, open source (LEAP/bitmask-vpn), and run by an
# activist collective on donations since 1999 rather than by a company. The
# alternatives were surveyed: every decentralised VPN is crypto-paid with
# exits run by incentivised strangers; Lantern has no country selection, is
# US-government-funded, and turns free users into exit nodes; VPN Gate logs for
# three months; Mullvad and IVPN are good but paid. Tor is the one honest
# runner-up and loses only on fit (no tun device, and the LLM APIs block it).
#
# NO GUI CLIENT IS INVOLVED. Riseup's LEAP API hands out everything needed to
# drive plain openvpn, anonymously:
#
#   POST $API/cert                     -> client certificate + RSA key (~5 weeks)
#   GET  $API/config/eip-service.json  -> gateways, locations, openvpn settings
#   GET  $CA_URL                       -> the LEAP root CA
#
# Calyx runs the SAME API, so PROVIDER_API below is the only thing that would
# need to change to switch providers. LEAP is also self-hostable if you ever
# want a private exit on this same code path.
#
# HOW THIS COEXISTS WITH SENTINEL - it composes, nothing here fights it:
#
#   app (vscode) --REDIRECT--> glasstap (root, decrypts) --default route--> tun0
#   openvpn (root, UDP/1194) ----------------------------------------------------> direct
#
# The GLASSTAP nat chain matches `-p tcp` and RETURNs on `mark match 0x1337`
# (Glasstap's own outbound `SO_MARK`). Our tunnel is UDP, so it never enters
# the TCP redirect chain, while Glasstap's own upstream connections follow the
# default route into the tunnel. Net effect: the VPN changes the exit IP without
# blinding Glassgate - every prompt and reply is still visible in `devc inspect`.
set -uo pipefail

# NOT $HOME. sudo resets HOME to /root in this image, and both the docs and
# agents reach for `sudo /workspace/scripts/vpn-ctl.sh ...`, so the script could
# silently switch to a root-owned state dir with no .ovpn files and its own
# prefs. That is not cosmetic: the kill switch built its gateway allowlist from
# "$STATE_DIR"/*.ovpn, found nothing, and rejected every packet including the
# tunnel's own keepalives - while the panel read the *user's* prefs and showed
# the switch as off. Pin the state to the container's dev user instead.
DEV_HOME="${VPN_DEV_HOME:-/home/vscode}"
[ -d "$DEV_HOME" ] || DEV_HOME="$HOME"
STATE_DIR="${VPN_STATE_DIR:-$DEV_HOME/.riseup-vpn}"
SCRATCH_DIR="${VPN_SCRATCH_DIR:-/scratchpad/vpn}"
LOG_DIR="$SCRATCH_DIR/logs"
BACKUP_DIR="$SCRATCH_DIR/backup"
LOG_FILE="$LOG_DIR/openvpn.log"
PID_FILE="${VPN_PID_FILE:-/shared/logs/vpn.pid}"
WATCHDOG_PID_FILE="/shared/logs/vpn-watchdog.pid"

PREFS="$STATE_DIR/prefs"
CA_FILE="$STATE_DIR/ca.crt"
CERT_FILE="$STATE_DIR/client.pem"
EIP_FILE="$STATE_DIR/eip-service.json"
RESOLV_BACKUP="$STATE_DIR/resolv.conf.orig"
DNS_HOOK="${VPN_DNS_HOOK:-/workspace/scripts/vpn-dns.sh}"

# Swap these two for Calyx (api.calyx.net) - nothing else changes.
PROVIDER_NAME="${VPN_PROVIDER_NAME:-RiseupVPN}"
PROVIDER_API="${VPN_PROVIDER_API:-https://api.black.riseup.net/3}"
PROVIDER_CA_URL="${VPN_PROVIDER_CA_URL:-https://black.riseup.net/ca.crt}"

DEFAULT_LOCATION="${VPN_DEFAULT_LOCATION:-Amsterdam}"
# UDP on purpose: sentinel's redirect only matches TCP, so a UDP tunnel never
# even reaches glasstap. 1194 is the standard port; 53 and 80 are the
# provider's censorship-evasion alternatives.
# How many of a location's gateways to try before giving up. A gateway can
# complete the handshake and forward nothing (see do_up), so one is not enough;
# trying all nine of Paris's would take minutes, so three is the compromise.
VPN_MAX_GATEWAY_TRIES="${VPN_MAX_GATEWAY_TRIES:-3}"
VPN_PORT="${VPN_PORT:-1194}"
VPN_PROTO="${VPN_PROTO:-udp}"

# Renew the client certificate when it has less than this left. It is issued
# for roughly five weeks, so a week of slack is comfortable.
CERT_RENEW_DAYS="${VPN_CERT_RENEW_DAYS:-7}"
EIP_MAX_AGE_HOURS="${VPN_EIP_MAX_AGE_HOURS:-168}"
WATCHDOG_INTERVAL="${VPN_WATCHDOG_INTERVAL:-120}"
# Restart Glassgate after a route transition (eth0 <-> tun0) when running so its
# pooled upstream HTTP/1.1 & HTTP/2 sockets bound to the old interface IP do not
# silently blackhole previously visited hosts. Set to 0 to opt out.
VPN_REFRESH_SENTINEL="${VPN_REFRESH_SENTINEL:-1}"
SENTINEL_CTL="${VPN_SENTINEL_CTL:-/usr/local/bin/sentinel}"

KILLSWITCH_CHAIN="VPNKILL"
KILLSWITCH6_CHAIN="VPNKILL6"

info() { echo "[vpn] $*"; }
warn() { echo "[vpn] WARN: $*" >&2; }
err()  { echo "[vpn] ERROR: $*" >&2; }

ensure_dirs() {
  mkdir -p "$STATE_DIR" "$SCRATCH_DIR" "$LOG_DIR" "$BACKUP_DIR" 2>/dev/null || true
  # client.pem is a usable credential, short-lived and anonymous but still a key.
  chmod 700 "$STATE_DIR" "$BACKUP_DIR" 2>/dev/null || true

  # openvpn runs as root, so it creates its --log-append file 0600 root:root -
  # inside /scratchpad, which is a bind mount of the user's own directory. The
  # log is then unreadable from the host, and `tail scratchpad/vpn/logs/
  # openvpn.log` fails with permission denied on the one file you need when the
  # tunnel misbehaves. Own it before openvpn ever opens it; appending does not
  # change an existing file's mode.
  [ -e "$LOG_FILE" ] || : > "$LOG_FILE" 2>/dev/null || true
  if [ -e "$LOG_FILE" ] && [ ! -O "$LOG_FILE" ]; then
    sudo chown "$(id -u):$(id -g)" "$LOG_FILE" 2>/dev/null || true
  fi
  [ -O "$LOG_FILE" ] && chmod 644 "$LOG_FILE" 2>/dev/null || true
}

# ---------------------------------------------------------------- preferences

write_prefs() {
  ensure_dirs
  cat > "$PREFS" <<EOF
# RiseupVPN preferences for this sandbox - edit or use 'devc vpn autostart|switch'.
LOCATION=${1:-$DEFAULT_LOCATION}
AUTOSTART=${2:-1}
KILLSWITCH=${3:-0}
EOF
  chmod 600 "$PREFS" 2>/dev/null || true
  # Mirror to the scratchpad immediately. $STATE_DIR is a named volume that does
  # not exist yet on a pre-rebuild container, so a preference set today would
  # otherwise live in the container layer and be destroyed by the very rebuild
  # it was meant to affect - `devc vpn autostart off` would silently not take.
  # $BACKUP_DIR is on the host bind mount, and ensure restores from it.
  do_backup >/dev/null 2>&1 || true
}

load_prefs() {
  LOCATION="$DEFAULT_LOCATION"; AUTOSTART=1; KILLSWITCH=0
  [ -f "$PREFS" ] || write_prefs
  # shellcheck disable=SC1090
  . "$PREFS" 2>/dev/null || true
  LOCATION="${LOCATION:-$DEFAULT_LOCATION}"
  AUTOSTART="${AUTOSTART:-1}"
  KILLSWITCH="${KILLSWITCH:-0}"
}

set_pref() {
  load_prefs
  case "$1" in
    LOCATION)   write_prefs "$2" "$AUTOSTART" "$KILLSWITCH" ;;
    AUTOSTART)  write_prefs "$LOCATION" "$2" "$KILLSWITCH" ;;
    KILLSWITCH) write_prefs "$LOCATION" "$AUTOSTART" "$2" ;;
  esac
}

# ------------------------------------------------------------------ prereqs

# /dev/net/tun is a create-time device mapping (runArgs), so it cannot be added
# to a running container. Everything that needs it checks here first and says
# so plainly rather than failing with an openvpn error nobody can read.
have_tun() { [ -c /dev/net/tun ]; }

have_openvpn() { command -v openvpn >/dev/null 2>&1; }

# An IPv4-only chain leaks: anything holding a global v6 address reaches the
# internet around it. Mirrored for v6 below, but only where the stack exists -
# detected rather than assumed, because a container with no global v6 address
# and no v6 default route has nothing to block and does not need the noise.
have_ipv6_egress() {
  command -v ip6tables >/dev/null 2>&1 || return 1
  grep -q . < <(ip -6 route show default 2>/dev/null) && return 0
  grep -q 'inet6' < <(ip -6 -o addr show scope global 2>/dev/null)
}

# One place that explains the pre-rebuild state, used by ensure and status.
print_inactive_reason() {
  # Read prefs fresh. Callers reach here through set_pref, which leaves the
  # globals holding the *previous* values - printing those told you the VPN
  # would come up in the country you just switched away from.
  load_prefs
  local missing=()
  have_tun     || missing+=("/dev/net/tun (needs --device in runArgs)")
  have_openvpn || missing+=("the openvpn binary")
  [ ${#missing[@]} -eq 0 ] && return 1
  info "$PROVIDER_NAME is wired but INACTIVE in this container."
  local m; for m in "${missing[@]}"; do info "  missing: $m"; done
  info "  Both arrive with the image, and a device mapping cannot be added to a"
  info "  running container - so this turns on at your next 'devc rebuild'."
  info "  Autostart is currently: $( [ "${AUTOSTART:-1}" = "1" ] && echo 'ON (will connect to '"${LOCATION:-$DEFAULT_LOCATION}"' after the rebuild)' || echo 'OFF' )"
  info "  Don't want that on the next rebuild?  devc vpn autostart off"
  return 0
}

# ------------------------------------------------------- provider API / certs

fetch_eip() {
  ensure_dirs
  local tmp; tmp="$(mktemp)"
  if curl -fsSL --max-time 30 "$PROVIDER_API/config/eip-service.json" -o "$tmp" 2>/dev/null \
     && jq -e '.gateways and .locations' "$tmp" >/dev/null 2>&1; then
    mv "$tmp" "$EIP_FILE"; chmod 600 "$EIP_FILE" 2>/dev/null || true
    return 0
  fi
  rm -f "$tmp"
  err "could not fetch the gateway list from $PROVIDER_API"
  return 1
}

fetch_ca() {
  ensure_dirs
  local tmp; tmp="$(mktemp)"
  if curl -fsSL --max-time 30 "$PROVIDER_CA_URL" -o "$tmp" 2>/dev/null \
     && openssl x509 -in "$tmp" -noout >/dev/null 2>&1; then
    mv "$tmp" "$CA_FILE"; chmod 600 "$CA_FILE" 2>/dev/null || true
    return 0
  fi
  rm -f "$tmp"
  err "could not fetch the CA certificate from $PROVIDER_CA_URL"
  return 1
}

# Anonymous: no account, no credentials, no login. The provider hands out a
# short-lived client certificate to anyone who asks.
fetch_cert() {
  ensure_dirs
  local tmp; tmp="$(mktemp)"
  if curl -fsSL --max-time 30 -X POST "$PROVIDER_API/cert" -o "$tmp" 2>/dev/null \
     && grep -q "BEGIN CERTIFICATE" "$tmp" && grep -q "PRIVATE KEY" "$tmp"; then
    mv "$tmp" "$CERT_FILE"; chmod 600 "$CERT_FILE" 2>/dev/null || true
    return 0
  fi
  rm -f "$tmp"
  err "could not fetch a client certificate from $PROVIDER_API/cert"
  return 1
}

cert_expiry_epoch() {
  [ -f "$CERT_FILE" ] || { echo 0; return; }
  local d; d="$(openssl x509 -in "$CERT_FILE" -noout -enddate 2>/dev/null | cut -d= -f2)"
  [ -n "$d" ] && date -d "$d" +%s 2>/dev/null || echo 0
}

cert_expiry_human() {
  local e; e="$(cert_expiry_epoch)"
  [ "$e" -gt 0 ] && date -d "@$e" +%Y-%m-%d 2>/dev/null || echo "unknown"
}

cert_needs_renewal() {
  local e now
  e="$(cert_expiry_epoch)"; now="$(date +%s)"
  [ "$e" -le 0 ] && return 0
  [ $(( (e - now) / 86400 )) -lt "$CERT_RENEW_DAYS" ]
}

ca_expiry_epoch() {
  [ -f "$CA_FILE" ] || { echo 0; return; }
  local d; d="$(openssl x509 -in "$CA_FILE" -noout -enddate 2>/dev/null | cut -d= -f2)"
  [ -n "$d" ] && date -d "$d" +%s 2>/dev/null || echo 0
}

ca_needs_renewal() {
  local e now
  e="$(ca_expiry_epoch)"; now="$(date +%s)"
  [ "$e" -le 0 ] && return 0
  [ $(( (e - now) / 86400 )) -lt "$CERT_RENEW_DAYS" ]
}

eip_is_stale() {
  [ -f "$EIP_FILE" ] || return 0
  local age; age=$(( ( $(date +%s) - $(stat -c %Y "$EIP_FILE" 2>/dev/null || echo 0) ) / 3600 ))
  [ "$age" -ge "$EIP_MAX_AGE_HOURS" ]
}

# True when any provider artifact (gateway list, CA, client cert) is missing or
# due for renewal and actually needs network access to refresh.
material_needs_refresh() {
  [ ! -f "$EIP_FILE" ] || eip_is_stale \
    || [ ! -f "$CA_FILE" ] || ca_needs_renewal \
    || cert_needs_renewal
}

# Refresh whatever is missing or stale. Quiet when there's nothing to do, so it
# is safe on every container start.
refresh_material() {
  local force="${1:-0}" did=0
  if [ "$force" = "1" ] || [ ! -f "$EIP_FILE" ] || eip_is_stale; then
    fetch_eip && { info "gateway list updated ($(location_count) locations)"; did=1; }
  fi
  if [ "$force" = "1" ] || [ ! -f "$CA_FILE" ] || ca_needs_renewal; then
    fetch_ca && { info "CA certificate updated"; did=1; }
  fi
  if [ "$force" = "1" ] || cert_needs_renewal; then
    fetch_cert && { info "client certificate renewed - valid until $(cert_expiry_human)"; did=1; }
  fi
  [ "$did" = "1" ] && do_backup >/dev/null
  return 0
}

# ------------------------------------------------------------- gateway lookup

location_count() { jq -r '.locations | length' "$EIP_FILE" 2>/dev/null || echo 0; }

# Locations are free text ("New York City"), so match case-insensitively and
# accept a unique prefix - typing `devc vpn switch ams` should work.
resolve_location() {
  local want="${1:-}" exact
  [ -f "$EIP_FILE" ] || return 1
  exact="$(jq -r --arg w "$want" '.locations | keys[] | select(ascii_downcase == ($w|ascii_downcase))' "$EIP_FILE" 2>/dev/null | head -1)"
  [ -n "$exact" ] && { echo "$exact"; return 0; }
  local matches; matches="$(jq -r --arg w "$want" '.locations | keys[] | select(ascii_downcase | startswith($w|ascii_downcase))' "$EIP_FILE" 2>/dev/null)"
  [ "$(echo "$matches" | grep -c .)" = "1" ] && { echo "$matches"; return 0; }
  return 1
}

# Pick one gateway for a location. Rotates by day so a long-lived sandbox does
# not hammer the same volunteer-run box forever.
gateway_count() {
  jq -r --arg l "$1" '[.gateways[] | select(.location == $l)] | length' "$EIP_FILE" 2>/dev/null || echo 0
}

# $2 is the attempt number. Attempt 0 keeps the original day-rotating choice so
# load stays spread across a location's gateways; each retry steps to the next.
pick_gateway() {
  local loc="$1" attempt="${2:-0}" n idx
  n="$(gateway_count "$loc")"
  [ "${n:-0}" -gt 0 ] || return 1
  idx=$(( ( $(date +%j) + attempt ) % n ))
  jq -r --arg l "$loc" --argjson i "$idx" \
    '[.gateways[] | select(.location == $l)] | .[$i] | "\(.ip_address)\t\(.host)"' "$EIP_FILE" 2>/dev/null
}

# --------------------------------------------------------------- config build

# Build the .ovpn from the provider's OWN openvpn_configuration block plus the
# chosen gateway, rather than hand-writing directives that quietly rot when the
# provider changes cipher. key-direction is dropped deliberately: it only means
# something alongside a tls-auth/tls-crypt static key, and LEAP does not issue
# one - passing it would make openvpn refuse to start.

# Proof that traffic actually reaches the internet through the tunnel.
#
# A tun device with an address is NOT proof. Riseup's Amsterdam gateway
# completed the TLS handshake, assigned 10.42.0.x, installed the redirect
# routes and even answered DNS on 10.42.0.1 - while forwarding no packet past
# itself. `openvpn` logged "Initialization Sequence Completed" and was, by its
# own lights, connected. So ask the question the user actually cares about:
# does an external host see us, and from a different address than before?
tunnel_works() {
  local before="${1:-}" now
  now="$(egress_ip)"
  if [ -n "$now" ] && [ "$now" != "unknown" ]; then
    # Same address as before the tunnel means we are not going through it.
    [ "$before" = "unknown" ] || [ -z "$before" ] || [ "$now" != "$before" ]
    return
  fi
  # No echo service answered. That happens when they are wedged for this exit,
  # not only when the tunnel is dead, so ask the weaker question rather than
  # tearing down a gateway that may be carrying traffic fine.
  curl -fsS --max-time 10 -o /dev/null https://example.com 2>/dev/null
}

# Flush Glasstap's upstream connection pool after a route change (eth0 <-> tun0).
# Pooled keep-alive / HTTP/2 sockets remain bound to the previous interface's IP
# and silently stall until TCP timeout when the default route switches.
refresh_sentinel_pool() {
  [ "$VPN_REFRESH_SENTINEL" = "1" ] || return 0
  [ -x "$SENTINEL_CTL" ] || return 0
  pgrep -x glasstap >/dev/null 2>&1 || pgrep -x glassgate >/dev/null 2>&1 || return 0
  sudo "$SENTINEL_CTL" restart >/dev/null 2>&1 || true
}

# Drop a failed attempt without disturbing anything a retry needs.
#
# Deliberately NOT do_down: that calls stop_watchdog, and the watchdog is one
# of do_up's callers - a reconnect would kill the process doing the
# reconnecting. This only undoes what one attempt set up.
teardown_attempt() {
  sudo pkill -f "openvpn --config $STATE_DIR" 2>/dev/null || true
  local _i
  for _i in $(seq 1 10); do [ -z "$(tunnel_ip)" ] && break; sleep 1; done
  sudo rm -f "$PID_FILE" 2>/dev/null || true
  # Only restore DNS once the tunnel is really gone: restoring it while a tun
  # is still up leaves lookups pointed at a resolver the tunnel cannot reach.
  [ -f "$RESOLV_BACKUP" ] && [ -z "$(tunnel_ip)" ] \
    && sudo VPN_STATE_DIR="$STATE_DIR" "$DNS_HOOK" down >/dev/null 2>&1
  return 0
}

build_config() {
  local loc="$1" attempt="${2:-0}" ip host cfg
  IFS=$'\t' read -r ip host <<<"$(pick_gateway "$loc" "$attempt")"
  [ -n "${ip:-}" ] || { err "no gateway found for location '$loc'"; return 1; }
  cfg="$STATE_DIR/${loc// /_}.ovpn"

  {
    echo "# Generated by vpn-ctl.sh for $PROVIDER_NAME - $loc ($host)."
    echo "# Regenerated on every connect; edit prefs, not this file."
    echo "client"
    echo "remote $ip $VPN_PORT $VPN_PROTO"
    echo "remote-cert-tls server"
    echo "resolv-retry infinite"
    echo "persist-tun"
    echo "redirect-gateway def1"
    # Provider-supplied settings, verbatim.
    jq -r '.openvpn_configuration | to_entries[]
           | select(.key != "key-direction")
           | if (.value == true) then .key
             elif (.value == "" or .value == null) then .key
             else "\(.key) \(.value)" end' "$EIP_FILE" 2>/dev/null
    echo "script-security 2"
    echo "up $DNS_HOOK"
    echo "down $DNS_HOOK"
    echo "up-restart"
    echo "down-pre"
    echo "<ca>"; cat "$CA_FILE"; echo "</ca>"
    echo "<cert>"; openssl x509 -in "$CERT_FILE" 2>/dev/null; echo "</cert>"
    echo "<key>"; openssl rsa -in "$CERT_FILE" 2>/dev/null; echo "</key>"
  } > "$cfg" 2>/dev/null
  chmod 600 "$cfg" 2>/dev/null || true
  echo "$cfg"
}

# ------------------------------------------------------------------ lifecycle

# Is our openvpn actually running?
#
# NOT `kill -0`. openvpn runs as root, this script runs as vscode, and kill(2)
# fails with EPERM on a live process you do not own - so this returned false
# the entire time the tunnel was up. Everything downstream inherited that lie:
# `status` and `check` printed "tunnel: down" while connected, `up` skipped its
# "already connected" guard and launched a SECOND daemon, and the watchdog -
# which reconnects whenever this says down - did the same on every tick. Each
# one adds a tun device claiming the same 10.42.0.0/21, so return traffic goes
# to whichever route wins and egress stops working. That is the "connects but
# nothing loads", and the earlier "VPN dropped by itself".
#
# /proc/<pid>/comm is world-readable and needs no privilege, and naming the
# expected command rules out pid reuse as a bonus. is_watchdog_running() below
# already reads /proc for exactly this reason.
is_up() {
  local pid
  pid="$(cat "$PID_FILE" 2>/dev/null)" || return 1
  [ -n "$pid" ] || return 1
  [ "$(cat "/proc/$pid/comm" 2>/dev/null)" = "openvpn" ]
}

tunnel_ip() { ip -4 -o addr show dev tun0 2>/dev/null | awk '{print $4}' | cut -d/ -f1; }

# Which public address does the internet see us from?
#
# Several services, on purpose. Cloudflare-fronted endpoints (api.ipify.org,
# ifconfig.me) stall for some Riseup exits: the connection opens and then not a
# byte comes back. With only those two, `up` reported "connected but forwards no
# traffic" and tore down three perfectly healthy gateways - a wedged echo
# service is not a broken tunnel.
egress_ip() {
  local url out
  for url in https://icanhazip.com https://api.ident.me \
             https://checkip.amazonaws.com https://api.ipify.org https://ifconfig.me/ip; do
    out="$(curl -fsS --max-time 6 "$url" 2>/dev/null | tr -d '[:space:]')"
    case "$out" in
      ""|*[!0-9a-fA-F:.]*) continue ;;
    esac
    echo "$out"; return 0
  done
  echo "unknown"
}

current_location() { cat "$STATE_DIR/.connected-location" 2>/dev/null || echo "?"; }

do_up() {
  local want="${1:-}"
  load_prefs
  ensure_dirs
  [ -n "$want" ] || want="$LOCATION"

  have_tun || { print_inactive_reason; return 0; }
  have_openvpn || { print_inactive_reason; return 0; }

  # Check live tunnel state BEFORE touching iptables or refreshing material:
  # calling `up` while already connected must never disarm an active kill switch.
  if is_up; then
    local target="$want"
    local resolved; resolved="$(resolve_location "$want" 2>/dev/null)" && target="$resolved"
    info "already connected to $(current_location) - use 'switch $target' to move"
    return 0
  fi

  # Only disarm an already-armed chain when provider material is actually
  # missing/stale and needs network access. During normal `switch` and watchdog
  # reconnects material is fresh, so the kill switch stays continuously armed
  # with zero plaintext leak gap.
  local disarmed_for_refresh=0
  if material_needs_refresh; then
    if killswitch_active; then
      killswitch_clear
      disarmed_for_refresh=1
    fi
    refresh_material
  fi
  if [ ! -f "$EIP_FILE" ] || [ ! -f "$CA_FILE" ] || [ ! -f "$CERT_FILE" ]; then
    [ "$disarmed_for_refresh" = "1" ] && [ "$KILLSWITCH" = "1" ] && killswitch_apply "$want"
    err "missing provider material - try 'devc vpn update'"
    return 1
  fi

  local loc
  if ! loc="$(resolve_location "$want")"; then
    [ "$disarmed_for_refresh" = "1" ] && [ "$KILLSWITCH" = "1" ] && killswitch_apply "$LOCATION"
    err "unknown location '$want' - see 'devc vpn list'"
    return 1
  fi

  # is_up() said no. If openvpn is nevertheless running against our config the
  # pidfile is stale, or something started outside this script - either way,
  # clear it rather than adding a second tunnel on the same /21.
  if pgrep -f "openvpn --config $STATE_DIR" >/dev/null 2>&1; then
    warn "openvpn is already running for this config but the pidfile is stale - clearing it"
    sudo pkill -f "openvpn --config $STATE_DIR" 2>/dev/null || true
    sleep 1
  fi

  # Never probe plaintext egress_ip() while the kill switch is already armed
  # (e.g. during `switch` or a watchdog reconnect): reuse the saved direct IP.
  local before
  if killswitch_active; then
    before="$(cat "$STATE_DIR/.egress-before" 2>/dev/null || echo unknown)"
  else
    before="$(egress_ip)"
    echo "$before" > "$STATE_DIR/.egress-before"
  fi

  # Arm the chain BEFORE the first dial. With the switch on and the tunnel
  # down, the handshake is itself "non-tunnel outbound traffic" - so arming
  # only after a successful connect deadlocks every reconnect: the attempt is
  # REJECTed by our own rule before it can succeed, forever.
  [ "$KILLSWITCH" = "1" ] && killswitch_apply "$loc"

  # A location has several gateways and any one of them can be dead in a way
  # that still looks connected, so walk them until one actually carries
  # traffic. Attempt 0 is the same gateway the old single-shot code would have
  # picked, so the common case is unchanged and costs nothing extra.
  local n tries attempt cfg gw ok=0
  n="$(gateway_count "$loc")"
  tries="$VPN_MAX_GATEWAY_TRIES"
  [ "$tries" -gt "$n" ] && tries="$n"

  for attempt in $(seq 0 $((tries - 1))); do
    cfg="$(build_config "$loc" "$attempt")" || return 1
    gw="$(sed -n '1s/.*(\(.*\))\.$/\1/p' "$cfg")"
    [ "$attempt" -gt 0 ] && info "trying the next $loc gateway: ${gw:-?} ($((attempt + 1))/$tries)"

    sudo openvpn --config "$cfg" --daemon --writepid "$PID_FILE" \
         --log-append "$LOG_FILE" --verb 3 >/dev/null 2>&1
    # openvpn --daemon forks immediately; wait for the tunnel, don't guess.
    for _i in $(seq 1 30); do
      [ -n "$(tunnel_ip)" ] && break
      sleep 1
    done
    if [ -z "$(tunnel_ip)" ]; then
      warn "${gw:-gateway} brought up no tunnel within 30s"
      teardown_attempt
      continue
    fi

    refresh_sentinel_pool
    if tunnel_works "$before"; then ok=1; break; fi
    warn "${gw:-gateway} connected but forwards no traffic - no egress"
    teardown_attempt
  done

  if [ "$ok" -ne 1 ]; then
    err "no working gateway in $loc after $tries attempt(s)"
    err "try another location: devc vpn list, then devc vpn switch <location>"
    err "details: devc vpn logs tail"
    return 1
  fi
  echo "$loc" > "$STATE_DIR/.connected-location"
  # Which gateway carried it, so the banner can name the real one.
  echo "${gw:-}" > "$STATE_DIR/.connected-gateway"
  # Re-point the allowlist at the gateway that actually carried it (failover
  # may have moved on) and leave it armed for the rest of the session.
  [ "$KILLSWITCH" = "1" ] && killswitch_apply "$loc" >/dev/null 2>&1
  dns_assert
  start_watchdog
  print_banner
}

# $1 = keep: a switch/reconnect rather than a disconnect. Enforcement then
# stays armed across the move (do_up re-points it) so no plaintext packet
# escapes in the gap, but the KILLSWITCH preference is never rewritten here -
# clearing it is what made `devc vpn switch Paris` silently cancel protection.
do_down() {
  local keep="${1:-}"
  stop_watchdog
  [ "$keep" = "keep" ] || killswitch_clear
  if is_up; then
    sudo kill "$(cat "$PID_FILE" 2>/dev/null)" 2>/dev/null
    local _i; for _i in $(seq 1 10); do is_up || break; sleep 1; done
  fi
  sudo pkill -f "openvpn --config $STATE_DIR" 2>/dev/null || true
  sudo rm -f "$PID_FILE" 2>/dev/null || true
  rm -f "$STATE_DIR/.connected-location" "$STATE_DIR/.connected-gateway" 2>/dev/null || true
  # openvpn runs --down on a clean exit, but not if it was killed hard. Make
  # sure DNS is never left pointing into a tunnel that no longer exists - and
  # never restored while one still does, which is how the LAN resolver got
  # restored under a live tunnel and every lookup began to hang.
  [ -f "$RESOLV_BACKUP" ] && [ -z "$(tunnel_ip)" ] \
    && sudo VPN_STATE_DIR="$STATE_DIR" "$DNS_HOOK" down >/dev/null 2>&1
  [ "$keep" = "keep" ] || refresh_sentinel_pool
  return 0
}

# ------------------------------------------------------------------ killswitch
#
# Two things are deliberately kept apart here:
#
#   KILLSWITCH_CHAIN     enforcement - the chain that is blocking egress in the
#                        kernel right now, read back by killswitch_active()
#   KILLSWITCH pref      intent - the user's promise, which outlives a teardown
#
# Conflating them is how the switch once came back "off": do_down called
# killswitch_off, which rewrote the preference, so `switch`, `update` and every
# watchdog reconnect silently cancelled protection - and readers that trusted
# the preference reported "off" while the kernel was rejecting packets.

# Every address this tunnel may legitimately dial, and nothing else.
#
# The allowlist used to be the first `remote` of the alphabetically-first
# profile in the state dir. `switch` leaves the old profile behind, so with
# Amsterdam.ovpn and Paris.ovpn both cached that permitted Amsterdam while the
# session ran on Paris: the rule guarded an address nobody was using, the
# REJECT ate the live gateway's keepalives, and the tunnel died seconds after
# the switch was armed. Permitting every cached profile is the other wrong
# answer - it opens plaintext egress to countries you are not using, which is
# the exact hole this chain exists to close.
gateway_allowlist() {
  local loc="${1:-}" cfg
  [ -n "$loc" ] || loc="$(current_location)"
  if [ "$loc" = "?" ]; then load_prefs; loc="$LOCATION"; fi
  # 1. The profile openvpn is actually running with, read from its own argv -
  #    the one source that cannot go stale while a session is up. Match comm
  #    literally so full paths (/usr/sbin/openvpn) and arbitrary flag order
  #    work while helper processes (grep/sed/awk) can never match.
  cfg="$(ps -eo comm=,args= 2>/dev/null | awk '$1 == "openvpn" { for (i=2; i<=NF; i++) if ($i == "--config" && i < NF) { print $(i+1); exit } }')"
  if [ -n "$cfg" ] && [ -f "$cfg" ]; then awk '/^remote /{print $2}' "$cfg"; fi
  # 2. The profile for the location we believe we are on.
  awk '/^remote /{print $2}' "$STATE_DIR/${loc// /_}.ovpn" 2>/dev/null
  # 3. Every gateway of that location: a reconnect rotates by day and fails
  #    over to a sibling, and that dial happens while the chain is armed.
  jq -r --arg l "$loc" '.gateways[] | select(.location == $l) | .ip_address' "$EIP_FILE" 2>/dev/null
  return 0
}

killswitch_apply() {
  local loc="${1:-}" gw
  # Nothing to protect before the rebuild that adds /dev/net/tun: there is no
  # tunnel to permit, so arming would just block the sandbox outright.
  have_tun || return 0
  sudo iptables -N "$KILLSWITCH_CHAIN" 2>/dev/null || true
  sudo iptables -F "$KILLSWITCH_CHAIN"
  sudo iptables -A "$KILLSWITCH_CHAIN" -o lo -j RETURN
  sudo iptables -A "$KILLSWITCH_CHAIN" -o tun+ -j RETURN
  # The docker bridge stays open, or the published ports and every `devc
  # forward` relay would die along with the tunnel.
  sudo iptables -A "$KILLSWITCH_CHAIN" -d 172.16.0.0/12 -j RETURN
  # Scope gateway exemptions strictly to OpenVPN's transport/port (UDP 1194)
  # so non-tunnel TCP/UDP traffic to gateway IPs cannot leak in plaintext.
  for gw in $(gateway_allowlist "$loc" | sort -u); do
    sudo iptables -A "$KILLSWITCH_CHAIN" -d "$gw" -p "$VPN_PROTO" --dport "$VPN_PORT" -j RETURN
  done
  sudo iptables -A "$KILLSWITCH_CHAIN" -j REJECT --reject-with icmp-net-unreachable
  sudo iptables -C OUTPUT -j "$KILLSWITCH_CHAIN" 2>/dev/null \
    || sudo iptables -A OUTPUT -j "$KILLSWITCH_CHAIN"
  killswitch_apply6 "$loc"
}

killswitch_apply6() {
  have_ipv6_egress || { killswitch_clear6; return 0; }
  sudo ip6tables -N "$KILLSWITCH6_CHAIN" 2>/dev/null || true
  sudo ip6tables -F "$KILLSWITCH6_CHAIN"
  sudo ip6tables -A "$KILLSWITCH6_CHAIN" -o lo -j RETURN
  sudo ip6tables -A "$KILLSWITCH6_CHAIN" -o tun+ -j RETURN
  # A v6 uplink normally carries an fd00::/8 bridge subnet rather than docker's
  # 172.16/12, so keep the unique-local and link-local ranges reachable - the
  # same bridge exemption as above, in the other stack. Multicast stays open
  # too: neighbour discovery and router solicitation use ff02::/16, and
  # blocking them costs the interface its v6 connectivity rather than a leak.
  sudo ip6tables -A "$KILLSWITCH6_CHAIN" -d fc00::/7 -j RETURN
  sudo ip6tables -A "$KILLSWITCH6_CHAIN" -d fe80::/10 -j RETURN
  sudo ip6tables -A "$KILLSWITCH6_CHAIN" -d ff00::/8 -j RETURN
  sudo ip6tables -A "$KILLSWITCH6_CHAIN" -j REJECT --reject-with icmp6-adm-prohibited
  sudo ip6tables -C OUTPUT -j "$KILLSWITCH6_CHAIN" 2>/dev/null \
    || sudo ip6tables -A OUTPUT -j "$KILLSWITCH6_CHAIN"
}

killswitch_clear() {
  sudo iptables -D OUTPUT -j "$KILLSWITCH_CHAIN" 2>/dev/null || true
  sudo iptables -F "$KILLSWITCH_CHAIN" 2>/dev/null || true
  sudo iptables -X "$KILLSWITCH_CHAIN" 2>/dev/null || true
  killswitch_clear6
  return 0
}

killswitch_clear6() {
  sudo ip6tables -D OUTPUT -j "$KILLSWITCH6_CHAIN" 2>/dev/null || true
  sudo ip6tables -F "$KILLSWITCH6_CHAIN" 2>/dev/null || true
  sudo ip6tables -X "$KILLSWITCH6_CHAIN" 2>/dev/null || true
  return 0
}

killswitch_on() {
  set_pref KILLSWITCH 1
  if ! have_tun; then
    info "nothing to protect - the VPN is inactive in this container"
    return 0
  fi
  killswitch_apply "${1:-}"
  info "kill switch ON - egress is blocked whenever the tunnel is down"
}

killswitch_off() {
  killswitch_clear
  set_pref KILLSWITCH 0
  info "kill switch OFF - egress follows the normal route again"
}

killswitch_active() { sudo iptables -C OUTPUT -j "$KILLSWITCH_CHAIN" 2>/dev/null; }

# ----------------------------------------------------------------------- dns

# Is /etc/resolv.conf pointing somewhere the tunnel can actually reach?
dns_points_into_tunnel() {
  local ns
  for ns in $(awk '/^nameserver/{print $2}' /etc/resolv.conf 2>/dev/null); do
    case "$(ip route get "$ns" 2>/dev/null | head -1)" in
      *" dev tun"*) return 0 ;;
    esac
  done
  return 1
}

# Re-assert tunnel DNS when the tunnel is up but resolv.conf is not.
#
# The up hook swaps resolv.conf, but a teardown that ran while a tunnel was
# still up restored the container's own resolvers - the LAN router - and
# nothing put the tunnel's back on the next connect. Lookups then hang with the
# tunnel perfectly healthy, which is what "the VPN is up but I have no egress"
# looks like from the inside; with the switch armed they are rejected as well.
dns_assert() {
  local peer dns
  [ -n "$(tunnel_ip)" ] || return 0
  dns_points_into_tunnel && return 0
  # The gateway's own tun address answers DNS; the fallbacks cover a gateway
  # that pushes none (see vpn-dns.sh).
  peer="$(ip route get 1.1.1.1 2>/dev/null | sed -n 's/.* via \([0-9.]*\) .*/\1/p' | head -1)"
  dns="${peer:+$peer }9.9.9.9 149.112.112.112"
  sudo VPN_STATE_DIR="$STATE_DIR" VPN_FALLBACK_DNS="$dns" "$DNS_HOOK" up >/dev/null 2>&1
  info "DNS re-pointed into the tunnel: $dns"
}

# ------------------------------------------------------------------- watchdog

watchdog_running() {
  local pid
  [ -f "$WATCHDOG_PID_FILE" ] || return 1
  pid="$(cat "$WATCHDOG_PID_FILE" 2>/dev/null)"; [ -n "$pid" ] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  grep -qa -- "__watchdog" "/proc/$pid/cmdline" 2>/dev/null
}

start_watchdog() {
  watchdog_running && return 0
  if command -v setsid >/dev/null 2>&1; then
    setsid "$0" __watchdog >/dev/null 2>&1 &
  else
    nohup "$0" __watchdog >/dev/null 2>&1 &
  fi
}

stop_watchdog() {
  watchdog_running && kill "$(cat "$WATCHDOG_PID_FILE" 2>/dev/null)" 2>/dev/null
  rm -f "$WATCHDOG_PID_FILE"
  return 0
}

cmd_watchdog() {
  ensure_dirs
  echo $$ > "$WATCHDOG_PID_FILE"
  trap 'rm -f "$WATCHDOG_PID_FILE"' EXIT
  while sleep "$WATCHDOG_INTERVAL"; do
    load_prefs
    do_backup >/dev/null 2>&1 || true
    cert_needs_renewal && fetch_cert >/dev/null 2>&1
    # The preference is the promise, the chain is the enforcement. If they have
    # drifted apart - a rebuild, a `killswitch off` from another shell, a
    # container restart - put the chain back.
    if [ "$KILLSWITCH" = "1" ] && ! killswitch_active; then
      killswitch_apply "$(current_location)" >/dev/null 2>&1 || true
    fi
    # Reconnect only if we believe we should be connected: a deliberate
    # `devc vpn down` clears .connected-location, and must stay down.
    if [ -f "$STATE_DIR/.connected-location" ] && ! is_up; then
      echo "[$(date -Is)] tunnel down - reconnecting" >> "$LOG_FILE"
      do_up "$(current_location)" >/dev/null 2>&1 || true
    elif is_up; then
      dns_assert >/dev/null 2>&1 || true
    fi
  done
}

# --------------------------------------------------------------------- backup

do_backup() {
  ensure_dirs
  local f copied=0
  for f in prefs client.pem ca.crt eip-service.json; do
    [ -f "$STATE_DIR/$f" ] || continue
    cmp -s "$STATE_DIR/$f" "$BACKUP_DIR/$f" 2>/dev/null && continue
    cp -p "$STATE_DIR/$f" "$BACKUP_DIR/$f" 2>/dev/null || continue
    chmod 600 "$BACKUP_DIR/$f" 2>/dev/null || true
    copied=$((copied + 1))
  done
  echo "$copied"
}

do_restore() {
  local force="${1:-0}" f restored=0
  ensure_dirs
  for f in prefs client.pem ca.crt eip-service.json; do
    [ -f "$BACKUP_DIR/$f" ] || continue
    [ -f "$STATE_DIR/$f" ] && [ "$force" != "1" ] && continue
    cp -p "$BACKUP_DIR/$f" "$STATE_DIR/$f" 2>/dev/null || continue
    chmod 600 "$STATE_DIR/$f" 2>/dev/null || true
    restored=$((restored + 1))
  done
  echo "$restored"
}

# --------------------------------------------------------------------- output

print_banner() {
  load_prefs
  local loc host before
  loc="$(current_location)"
  # The gateway we actually connected to, not `.[0]`. Taking the first in the
  # list was wrong every time failover moved on, and wrong even without it -
  # pick_gateway rotates by day, so the banner happily named vpn04-ams while
  # the session was on vpn06-ams. Misleading precisely when you are trying to
  # work out which gateway is misbehaving.
  host="$(cat "$STATE_DIR/.connected-gateway" 2>/dev/null)"
  [ -n "$host" ] || host="$(jq -r --arg l "$loc" \
    '[.gateways[] | select(.location == $l)] | .[0].host' "$EIP_FILE" 2>/dev/null)"
  before="$(cat "$STATE_DIR/.egress-before" 2>/dev/null || echo '?')"
  local cc; cc="$(jq -r --arg l "$loc" '.locations[$l].country_code // "?"' "$EIP_FILE" 2>/dev/null)"
  info "$PROVIDER_NAME connected - $loc ($cc) via ${host:-gateway}"
  info "egress IP : $(egress_ip)   (was $before)"
  info "tunnel    : tun0  $(tunnel_ip)        cert renews: $(cert_expiry_human)"
  info "logs      : $LOG_FILE"
  info ""
  info "Change country : devc vpn switch Paris        (all six: devc vpn list)"
  info "Disconnect     : devc vpn down"
  info "Stop autostart : devc vpn autostart off"
  info "Agent CLI failing? The exit IP is the first suspect: devc vpn check"
}

# ------------------------------------------------------------------- commands

cmd_ensure() {
  ensure_dirs
  load_prefs
  local restored; restored="$(do_restore 0)"
  [ "${restored:-0}" -gt 0 ] && info "restored $restored file(s) from $BACKUP_DIR"

  # Never block container startup, whatever happens below.
  if ! have_tun || ! have_openvpn; then
    print_inactive_reason
    return 0
  fi
  refresh_material
  if [ "$AUTOSTART" = "1" ]; then
    do_up "$LOCATION" || warn "autostart failed - see 'devc vpn logs tail'"
  else
    info "$PROVIDER_NAME ready but autostart is OFF - connect with: devc vpn up"
  fi
  return 0
}

cmd_status() {
  load_prefs
  if ! have_tun || ! have_openvpn; then
    print_inactive_reason
    info "prefs    : $PREFS"
    info "backup   : $BACKUP_DIR ($(ls -1 "$BACKUP_DIR" 2>/dev/null | wc -l) file(s))"
    return 0
  fi
  if is_up; then
    info "connected: $(current_location) via tun0 $(tunnel_ip)"
    info "egress IP: $(egress_ip)   (direct was $(cat "$STATE_DIR/.egress-before" 2>/dev/null || echo '?'))"
  else
    info "not connected  (connect with: devc vpn up)"
  fi
  info "provider : $PROVIDER_NAME  <$PROVIDER_API>"
  info "default  : $LOCATION      autostart: $([ "$AUTOSTART" = 1 ] && echo ON || echo OFF)   kill switch: $(killswitch_active && echo ACTIVE || echo off)"
  # Enforcement and intent are printed apart on purpose: a teardown disarms the
  # chain but keeps the promise, so the next connect re-arms it. Reporting only
  # one of them is how a blocking chain once read as "off".
  if [ "$KILLSWITCH" = "1" ]; then
    info "kill switch pref: ON - re-armed on the next connect   gateway allowlist: $(gateway_allowlist | sort -u | tr '\n' ' ')"
  fi
  info "cert     : valid until $(cert_expiry_human) (auto-renews under ${CERT_RENEW_DAYS}d)"
  info "gateways : $(location_count) locations cached in $EIP_FILE"
  info "logs     : $LOG_FILE"
  info "backup   : $BACKUP_DIR$(watchdog_running && echo '   [watchdog running]')"
}

cmd_list() {
  [ -f "$EIP_FILE" ] || refresh_material
  [ -f "$EIP_FILE" ] || { err "no gateway list yet - run 'devc vpn update'"; return 1; }
  load_prefs
  info "$PROVIDER_NAME locations (default: $LOCATION):"
  jq -r '.locations | to_entries[] | "\(.key)\t\(.value.country_code)"' "$EIP_FILE" 2>/dev/null \
  | while IFS=$'\t' read -r loc cc; do
      local_n="$(jq -r --arg l "$loc" '[.gateways[] | select(.location == $l)] | length' "$EIP_FILE")"
      marker=" "; [ "$loc" = "$LOCATION" ] && marker="*"
      printf '[vpn] %s %-16s %-3s %s gateway(s)\n' "$marker" "$loc" "$cc" "$local_n"
    done
  info ""
  info "Switch with: devc vpn switch <location>   (a unique prefix works: 'ams')"
}

cmd_switch() {
  local want="${1:-}"
  [ -n "$want" ] || { err "usage: switch <location>  (see 'devc vpn list')"; return 1; }
  [ -f "$EIP_FILE" ] || refresh_material
  local loc; loc="$(resolve_location "$want")" \
    || { err "unknown location '$want' - see 'devc vpn list'"; return 1; }
  set_pref LOCATION "$loc"
  info "default location is now $loc"
  have_tun && have_openvpn || { print_inactive_reason; return 0; }
  # Re-point the armed chain at the target's gateways before the old tunnel
  # goes down: do_up then dials the new gateway through a chain that already
  # permits it, and no plaintext packet slips out in the gap between them.
  load_prefs
  [ "$KILLSWITCH" = "1" ] && killswitch_apply "$loc"
  do_down keep
  do_up "$loc"
}

cmd_logs() {
  local sub="${1:-list}"; shift 2>/dev/null || true
  case "$sub" in
    dir|path) echo "$LOG_DIR" ;;
    last|cat) [ -f "$LOG_FILE" ] && cat "$LOG_FILE" || err "no log yet at $LOG_FILE" ;;
    tail)     [ -f "$LOG_FILE" ] && tail -n "${1:-50}" -F "$LOG_FILE" || err "no log yet at $LOG_FILE" ;;
    clean)    rm -f "$LOG_DIR"/*.log 2>/dev/null; info "cleared $LOG_DIR" ;;
    list|"")  info "log file: $LOG_FILE"; ls -lt "$LOG_DIR" 2>/dev/null | sed 's/^/[vpn]   /' ;;
    *)        err "unknown logs subcommand: $sub"; return 1 ;;
  esac
}

# The one command to run when an agent CLI starts failing after the VPN is up.
cmd_check() {
  load_prefs
  info "=== $PROVIDER_NAME diagnostics ==="
  info "tun device      : $(have_tun && echo present || echo 'MISSING - rebuild needed')"
  info "openvpn binary  : $(have_openvpn && echo present || echo 'MISSING - rebuild needed')"
  info "tunnel          : $(is_up && echo "up (tun0 $(tunnel_ip))" || echo down)"
  # `ip route show default` is the wrong question here and reads alarmingly:
  # redirect-gateway does not replace the default route, it installs 0.0.0.0/1
  # and 128.0.0.0/1, which are more specific and win. So the default line still
  # says eth0 while every packet goes out tun0. Ask the kernel what it would
  # actually do instead.
  info "default route   : $(ip route show default 2>/dev/null | head -1)"
  info "actual path out : $(ip route get 1.1.1.1 2>/dev/null | head -1)"
  info "egress IP       : $(egress_ip)"
  info "DNS             : $(getent hosts example.com >/dev/null 2>&1 && echo working || echo 'FAILING - check resolv.conf')"
  info "resolv.conf     : $(awk '/^nameserver/{printf "%s ", $2}' /etc/resolv.conf 2>/dev/null)"
  info ""
  info "Can the agent CLIs still reach their APIs from this exit IP?"
  local ep code
  for ep in https://api.anthropic.com/v1/models https://api.x.ai/v1/models https://api.kimi.com/coding/v1/models https://generativelanguage.googleapis.com/; do
    # `-w %{http_code}` already prints 000 when curl fails, so the old
    # `|| echo 000` fallback concatenated a second one: the code became
    # "000000", which is not "000", and a dead endpoint got reported as
    # "ok (reached)". Exactly backwards, on the one line you read when the
    # tunnel has broken your egress.
    code="$(curl -o /dev/null -sS -m 12 -w '%{http_code}' "$ep" 2>/dev/null)" || true
    [ -n "$code" ] || code=000
    # 401/403 means reached-and-refused-auth, which is a healthy answer here.
    info "  $(printf '%-52s' "$ep") $code $([ "$code" = "000" ] && echo '  <- UNREACHABLE' || echo '  ok (reached)')"
  done
  info ""
  info "A 000 above with the VPN up usually means the exit IP is blocked."
  info "Immediate fix: devc vpn down     Permanent: devc vpn autostart off"
}

cmd_update() {
  info "refreshing gateway list, CA and client certificate from $PROVIDER_API ..."
  refresh_material 1
  info "cert valid until $(cert_expiry_human); $(location_count) locations cached"
  is_up && { info "reconnecting so the new material is used"; local l; l="$(current_location)"; do_down keep; do_up "$l"; }
  return 0
}

usage() {
  cat <<EOF
Usage: vpn-ctl.sh <command>

  ensure          Startup entry point (startup.d/40-vpn.sh): restore backup,
                  refresh stale certs, connect if autostart is on. No-ops with
                  an explanation when /dev/net/tun or openvpn is missing, so it
                  is safe before the rebuild that adds them. Always exits 0.
  up [location]   Connect (default: the LOCATION pref, i.e. $DEFAULT_LOCATION).
  down            Disconnect and restore DNS.
  switch <loc>    Make <loc> the default and reconnect there. Prefixes work.
  status          Connection, egress IP, default, autostart, cert expiry.
  list            The provider's locations and gateway counts.
  update          Re-fetch gateway list + CA + client certificate now.
  check           Diagnose, including whether the LLM APIs still answer from
                  this exit IP - run this first if an agent CLI starts failing.
  logs [sub]      list | tail [n] | last | dir | clean
  autostart on|off
  killswitch on|off|status
                  Block non-tunnel egress. The setting is remembered through
                  'down' and 'switch' and re-armed on the next connect; only
                  an explicit 'killswitch off' turns it off for good.
  ip              Print the current egress IP.
  backup|restore  Snapshot prefs + certs to $BACKUP_DIR, or push them back.

Provider is $PROVIDER_NAME. Calyx uses the same API - set VPN_PROVIDER_API and
VPN_PROVIDER_CA_URL to switch.
EOF
}

case "${1:-status}" in
  ensure)  cmd_ensure ;;
  up|start) shift 2>/dev/null || true; do_up "${1:-}" ;;
  down|stop) do_down; info "disconnected" ;;
  switch)  shift 2>/dev/null || true; cmd_switch "${1:-}" ;;
  status)  cmd_status ;;
  list|countries) cmd_list ;;
  update)  cmd_update ;;
  check)   cmd_check ;;
  logs)    shift 2>/dev/null || true; cmd_logs "$@" ;;
  ip)      egress_ip ;;
  autostart)
    case "${2:-status}" in
      on)  set_pref AUTOSTART 1; info "autostart ON - connects to $(load_prefs; echo "$LOCATION") on container start" ;;
      off) set_pref AUTOSTART 0; info "autostart OFF - the VPN stays down until 'devc vpn up'" ;;
      *)   load_prefs; info "autostart is $([ "$AUTOSTART" = 1 ] && echo ON || echo OFF)" ;;
    esac ;;
  killswitch)
    case "${2:-status}" in
      on)  killswitch_on ;;
      off) killswitch_off ;;
      *)   load_prefs
           info "kill switch is $(killswitch_active && echo ACTIVE || echo off)   pref: $([ "$KILLSWITCH" = 1 ] && echo on || echo off)"
           killswitch_active && info "allowed: lo tun+ 172.16.0.0/12 $(gateway_allowlist | sort -u | tr '\n' ' ')" ;;
    esac ;;
  backup)  info "backed up $(do_backup) changed file(s) to $BACKUP_DIR" ;;
  restore) info "restored $(do_restore 1) file(s) from $BACKUP_DIR" ;;
  __watchdog) cmd_watchdog ;;
  # Internal: what the chain would permit, for debugging and for the guard test
  # that keeps the retired alphabetical-glob allowlist from coming back.
  __allowlist) shift 2>/dev/null || true; gateway_allowlist "${1:-}" | sort -u ;;
  -h|--help|help) usage ;;
  *) err "unknown command: $1"; usage; exit 1 ;;
esac
