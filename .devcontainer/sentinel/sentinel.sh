#!/bin/bash
# Sentinel control CLI (pure-Rust Glasstap single-binary engine).
# /usr/local/bin/sentinel is a symlink to this file, so edits take effect
# immediately. BASH_SOURCE would resolve to the symlink rather than here,
# so sibling scripts are referenced by absolute path.
set -uo pipefail

SHARED_ROOT="${SENTINEL_SHARED_ROOT:-/shared}"
SENTINEL_SRC_DIR="${SENTINEL_SRC_DIR:-/workspace/.devcontainer/sentinel}"
TOOLS_SH="/workspace/scripts/_tools.sh"

CONFIG_DIR="${SENTINEL_CONFIG_DIR:-/var/lib/sentinel}"
CREDS_DIR="${SENTINEL_CREDS_DIR:-$CONFIG_DIR/creds}"
ENV_FILE="${SENTINEL_ENV_FILE:-$CONFIG_DIR/sentinel.env}"
POLICY_FILE="${SENTINEL_POLICY_FILE:-$SHARED_ROOT/egress.yaml}"
REWRITES_FILE="${SENTINEL_REWRITES_FILE:-$SHARED_ROOT/rewrites.yaml}"
CAPTURE_DIR="$SHARED_ROOT/captures"
LOG_DIR="$SHARED_ROOT/logs"
DAEMON_LOG="$LOG_DIR/daemon.log"
TOKEN_FILE="$CREDS_DIR/ui.token"
UI_PORT="${SENTINEL_UI_PORT:-8090}"
UI_HOST_PORT="${SENTINEL_UI_HOST_PORT:-8090}"
HTTP_PORT="${SENTINEL_HTTP_PORT:-8080}"
SOCKS_PORT="${SENTINEL_SOCKS_PORT:-1080}"
TRANSPARENT_PORT="${SENTINEL_TRANSPARENT_PORT:-8443}"
INTERCEPT_PORTS="${SENTINEL_INTERCEPT_PORTS:-}"
ALL_PORTS="${SENTINEL_ALL_PORTS:-1}"

# Load tool_enabled() helper if present (handles INSTALL_SENTINEL=0 cleanly).
if [ -f "$TOOLS_SH" ]; then
    # shellcheck source=/workspace/scripts/_tools.sh
    . "$TOOLS_SH"
fi
type tool_enabled >/dev/null 2>&1 || tool_enabled() { return 0; }

version_gt() {
    local a="${1#v}" b="${2#v}"
    [ -n "$a" ] && [ -n "$b" ] || return 1
    [ "$a" != "$b" ] || return 1
    [ "$(printf '%s\n%s\n' "$a" "$b" | sort -V | tail -n 1)" = "$a" ]
}

bin_version_of() {
    "$1" --no-banner --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n 1 || true
}

resolve_rust_bin() {
    if [ -n "${GLASSTAP_BIN:-}" ] && [ -x "$GLASSTAP_BIN" ]; then
        echo "$GLASSTAP_BIN"
        return 0
    fi
    if [ -n "${GLASSGATE_BIN:-}" ] && [ -x "$GLASSGATE_BIN" ]; then
        echo "$GLASSGATE_BIN"
        return 0
    fi
    local installed=""
    for cand in "${SENTINEL_INSTALLED_BIN:-}" /usr/local/bin/glasstap /usr/local/bin/glassgate; do
        if [ -n "$cand" ] && [ -x "$cand" ]; then
            installed="$cand"
            break
        fi
    done
    local arch
    arch="$(dpkg --print-architecture 2>/dev/null || uname -m)"
    [ "$arch" = "x86_64" ] && arch="amd64"
    [ "$arch" = "aarch64" ] && arch="arm64"
    local vendored="$SENTINEL_SRC_DIR/bin/glasstap-linux-${arch}"
    [ -x "$vendored" ] || vendored="$SENTINEL_SRC_DIR/bin/glassgate-linux-${arch}"
    if [ -x "$installed" ] && [ -x "$vendored" ]; then
        local iv vv
        iv="$(bin_version_of "$installed")"
        vv=""
        [ -f "$SENTINEL_SRC_DIR/bin/VERSION" ] && vv="$(tr -d '[:space:]' < "$SENTINEL_SRC_DIR/bin/VERSION")"
        [ -n "$vv" ] || vv="$(bin_version_of "$vendored")"
        if version_gt "$vv" "$iv"; then
            echo "$vendored"
            return 0
        fi
        echo "$installed"
        return 0
    fi
    if [ -x "$installed" ]; then
        echo "$installed"
        return 0
    fi
    if [ -x "$vendored" ]; then
        echo "$vendored"
        return 0
    fi
    return 1
}

rust_daemon_pid() {
    local pid_file="$SHARED_ROOT/daemon.pid"
    if [ -f "$pid_file" ]; then
        local pid
        pid="$(jq -r '.pid // empty' "$pid_file" 2>/dev/null || true)"
        if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
            local comm
            comm="$(ps -p "$pid" -o comm= 2>/dev/null | tr -d ' ' || true)"
            if [ "$comm" = "glasstap" ] || [ "$comm" = "glassgate" ]; then
                echo "$pid"
                return 0
            fi
        fi
    fi
    local pg
    pg="$(pgrep -x glasstap 2>/dev/null | head -1 || pgrep -x glassgate 2>/dev/null | head -1 || true)"
    if [ -n "$pg" ]; then
        echo "$pg"
        return 0
    fi
    return 1
}

rust_daemon_active() {
    rust_daemon_pid >/dev/null 2>&1
}

if ! tool_enabled sentinel; then
    case "${1:-status}" in
        status|ui|url|token|start|restart|logs|log|stream)
            echo "[*] In-container Sentinel is disabled (INSTALL_SENTINEL=0 in .devcontainer/tools.env)."
            echo "    Enable: ./scripts/gcage tools enable sentinel && ./scripts/gcage rebuild"
            echo "    (Or inspect via host-side Glasstap Transparent+Containers mode.)"
            [ "${1:-status}" = "status" ] && exit 0
            exit 1
            ;;
    esac
fi

RUST_BIN="$(resolve_rust_bin || true)"
if [ -z "$RUST_BIN" ]; then
    echo "[!] glasstap binary not found (expected /usr/local/bin/glasstap)." >&2
    exit 1
fi

is_glasstap_bin() {
    case "$(basename "$RUST_BIN")" in
        glasstap*|gtap*) return 0 ;;
    esac
    local ver
    ver="$(bin_version_of "$RUST_BIN")"
    [ -n "$ver" ] && ! version_gt "0.6.0" "$ver"
}

# Safe, eval-free KEY=VALUE env loader (never sources or evals untrusted lines).
# Exports each valid key only when unset in the current environment so explicit
# caller overrides still win.
_SENTINEL_ENV_LOADER='
_load_env_file() {
    local f="$1" line k v
    [ -f "$f" ] && [ -r "$f" ] || return 0
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\''\r'\''}"
        line="${line#"${line%%[![:space:]]*}"}"
        [ -z "$line" ] && continue
        case "$line" in \#*) continue ;; esac
        case "$line" in export\ *) line="${line#export }"; line="${line#"${line%%[![:space:]]*}"}" ;; esac
        case "$line" in *=*) ;; *) continue ;; esac
        k="${line%%=*}"
        v="${line#*=}"
        k="${k%"${k##*[![:space:]]}"}"
        [[ "$k" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
        v="${v#"${v%%[![:space:]]*}"}"
        v="${v%"${v##*[![:space:]]}"}"
        if [[ "$v" == \'\''*\'\'' && ${#v} -ge 2 ]]; then
            v="${v:1:${#v}-2}"
            v="${v//\'\''\\\'\'''\''/\'\''}"
        elif [[ "$v" == \"*\" && ${#v} -ge 2 ]]; then
            v="${v:1:${#v}-2}"
            v="${v//\\\"/\"}"
            v="${v//\\\$/\$}"
            v="${v//\\\\/\\}"
        fi
        if [ -z "${!k:-}" ] && [ -n "$v" ]; then
            export "$k=$v"
        fi
    done < "$f"
}
'

load_sentinel_env_file() {
    local f="$1" line k v
    [ -f "$f" ] && [ -r "$f" ] || return 0
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        line="${line#"${line%%[![:space:]]*}"}"
        [ -z "$line" ] && continue
        case "$line" in \#*) continue ;; esac
        case "$line" in export\ *) line="${line#export }"; line="${line#"${line%%[![:space:]]*}"}" ;; esac
        case "$line" in *=*) ;; *) continue ;; esac
        k="${line%%=*}"
        v="${line#*=}"
        k="${k%"${k##*[![:space:]]}"}"
        [[ "$k" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
        v="${v#"${v%%[![:space:]]*}"}"
        v="${v%"${v##*[![:space:]]}"}"
        if [[ "$v" == \'*\' && ${#v} -ge 2 ]]; then
            v="${v:1:${#v}-2}"
            v="${v//\'\\\'\'/\'}"
        elif [[ "$v" == \"*\" && ${#v} -ge 2 ]]; then
            v="${v:1:${#v}-2}"
            v="${v//\\\"/\"}"
            v="${v//\\\$/\$}"
            v="${v//\\\\/\\}"
        fi
        if [ -z "${!k:-}" ] && [ -n "$v" ]; then
            export "$k=$v"
        fi
    done < "$f"
}

# Invoke glasstap as root with isolated root-only credentials dir
# (/var/lib/sentinel/creds, mode 0700/0600) and shared editable policy/cache
# under /shared so host operators & `gcage egress` see live state while vscode
# agents cannot read ui.token or ca.key.
run_sentinel_root() {
    local -a cmd=(
        env
        "GLASSTAP_CONTAINER=1"
        "GLASSTAP_CONFIG_DIR=$CONFIG_DIR"
        "GLASSTAP_CREDS_DIR=$CREDS_DIR"
        "GLASSTAP_CACHE_DIR=$SHARED_ROOT"
        "GLASSTAP_POLICY_FILE=$POLICY_FILE"
        "GLASSTAP_REWRITES_FILE=$REWRITES_FILE"
        "GLASSGATE_CONTAINER=1"
        "GLASSGATE_CONFIG_DIR=$CONFIG_DIR"
        "GLASSGATE_CREDS_DIR=$CREDS_DIR"
        "GLASSGATE_CACHE_DIR=$SHARED_ROOT"
        "GLASSGATE_POLICY_FILE=$POLICY_FILE"
        "GLASSGATE_REWRITES_FILE=$REWRITES_FILE"
        "SENTINEL_CONTAINER=1"
        "SENTINEL_CONFIG_DIR=$CONFIG_DIR"
        "SENTINEL_CREDS_DIR=$CREDS_DIR"
        "SENTINEL_CACHE_DIR=$SHARED_ROOT"
        "SENTINEL_POLICY_FILE=$POLICY_FILE"
        "SENTINEL_REWRITES_FILE=$REWRITES_FILE"
        "$RUST_BIN"
        "--no-banner"
        "$@"
    )
    if [ "$(id -u)" -eq 0 ]; then
        (
            load_sentinel_env_file "$ENV_FILE"
            exec "${cmd[@]}"
        )
    else
        sudo bash -c "${_SENTINEL_ENV_LOADER}"'_load_env_file "$1"; shift; exec "$@"' _ "$ENV_FILE" "${cmd[@]}"
    fi
}

migrate_policy_dns_lockdown() {
    [ -f "$POLICY_FILE" ] || return 0
    # Respect any explicit user choice (true or false).
    if grep -Eq '^[[:space:]]*block_dns_tunneling:' "$POLICY_FILE"; then
        return 0
    fi
    local -a py=(python3)
    if [ "$(id -u)" -ne 0 ] && [ ! -w "$POLICY_FILE" ]; then
        py=(sudo python3)
    fi
    "${py[@]}" - "$POLICY_FILE" <<'PY'
import os, re, sys, tempfile

path = sys.argv[1]
with open(path, "r", encoding="utf-8") as fh:
    text = fh.read()

if re.search(r"^[ \t]*block_dns_tunneling:", text, re.M):
    sys.exit(0)

line = "  block_dns_tunneling: true     # Restricts outbound UDP/TCP:53 to configured nameservers\n"
m = re.search(r"^mitigations:[ \t]*(?:#.*)?\r?\n", text, re.M)
if m:
    updated = text[:m.end()] + line + text[m.end():]
else:
    sep = "" if (not text or text.endswith("\n")) else "\n"
    updated = f"{text}{sep}\nmitigations:\n{line}"

st = os.stat(path)
d = os.path.dirname(os.path.abspath(path))
fd, tmp = tempfile.mkstemp(prefix=".egress-", dir=d)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(updated)
    os.chmod(tmp, st.st_mode & 0o777)
    try:
        os.chown(tmp, st.st_uid, st.st_gid)
    except PermissionError:
        pass
    os.replace(tmp, path)
finally:
    if os.path.exists(tmp):
        os.unlink(tmp)
PY
    echo "[*] Added default block_dns_tunneling: true to $POLICY_FILE (set false to opt out)."
}

ensure_shared_files() {
    local had_capture=0 had_log=0 had_policy=0 had_rewrites=0
    [ -d "$CAPTURE_DIR" ] && had_capture=1
    [ -d "$LOG_DIR" ] && had_log=1
    [ -f "$POLICY_FILE" ] && had_policy=1
    [ -f "$REWRITES_FILE" ] && had_rewrites=1

    mkdir -p "$CAPTURE_DIR" "$LOG_DIR"
    if [ ! -f "$POLICY_FILE" ] && [ -f "$SENTINEL_SRC_DIR/egress.yaml" ]; then
        cp "$SENTINEL_SRC_DIR/egress.yaml" "$POLICY_FILE" 2>/dev/null || true
    fi
    migrate_policy_dns_lockdown || true
    if [ ! -f "$REWRITES_FILE" ] && [ -f "$SENTINEL_SRC_DIR/rewrites.yaml" ]; then
        cp "$SENTINEL_SRC_DIR/rewrites.yaml" "$REWRITES_FILE" 2>/dev/null || true
    fi

    if [ "$(id -u)" -eq 0 ]; then
        local shared_root owner
        shared_root="$(dirname "$LOG_DIR")"
        owner=""
        if [ -d "$shared_root" ]; then
            owner="$(stat -c '%u:%g' "$shared_root" 2>/dev/null || true)"
        fi
        if [ -n "$owner" ] && [ "$owner" != "0:0" ]; then
            if [ "$had_log" -eq 0 ] && [ -d "$LOG_DIR" ]; then
                chown "$owner" "$LOG_DIR" 2>/dev/null || true
                chmod 0755 "$LOG_DIR" 2>/dev/null || true
            fi
            if [ "$had_capture" -eq 0 ] && [ -d "$CAPTURE_DIR" ]; then
                chown "$owner" "$CAPTURE_DIR" 2>/dev/null || true
            fi
            if [ "$had_policy" -eq 0 ] && [ -f "$POLICY_FILE" ]; then
                chown "$owner" "$POLICY_FILE" 2>/dev/null || true
            fi
            if [ "$had_rewrites" -eq 0 ] && [ -f "$REWRITES_FILE" ]; then
                chown "$owner" "$REWRITES_FILE" 2>/dev/null || true
            fi
        fi
    fi
}

ensure_ca_trusted() {
    local ca_target="/usr/local/share/ca-certificates/glasstap-ca.crt"
    if ! is_glasstap_bin; then
        ca_target="/usr/local/share/ca-certificates/glassgate-ca.crt"
    fi
    if [ ! -f "$ca_target" ]; then
        run_sentinel_root ca install >/dev/null 2>&1 || true
    fi
    local removed=0
    local -a legacy_list=(
        "/usr/local/share/ca-certificates/mitmproxy.crt"
        "/usr/local/share/ca-certificates/egress-sentinel-ca.crt"
        "/usr/local/share/ca-certificates/egress-sentinel-host-ca.crt"
    )
    if is_glasstap_bin && [ -f "/usr/local/share/ca-certificates/glasstap-ca.crt" ]; then
        legacy_list+=("/usr/local/share/ca-certificates/glassgate-ca.crt")
    fi
    for legacy_target in "${legacy_list[@]}"; do
        if [ -f "$legacy_target" ]; then
            if [ "$(id -u)" -eq 0 ]; then
                rm -f "$legacy_target" || true
            else
                sudo rm -f "$legacy_target" || true
            fi
            removed=1
        fi
    done
    if [ "$removed" -eq 1 ]; then
        if [ "$(id -u)" -eq 0 ]; then
            update-ca-certificates --fresh >/dev/null 2>&1 || true
        else
            sudo update-ca-certificates --fresh >/dev/null 2>&1 || true
        fi
    fi
}

stale_clients() {
    local sentinel_age
    sentinel_age=$({ pgrep -x glasstap 2>/dev/null || pgrep -x glassgate 2>/dev/null || true; } | head -1 \
        | xargs -r -I{} ps -o etimes= -p {} 2>/dev/null | tr -d " ")
    [ -z "$sentinel_age" ] && return 0
    ss -tnHp state established 2>/dev/null \
        | grep -v "127\.0\.0\.1" \
        | grep -oE 'pid=[0-9]+' | cut -d= -f2 | sort -u \
        | while read -r pid; do
            local age name
            age=$(ps -o etimes= -p "$pid" 2>/dev/null | tr -d " ")
            [ -z "$age" ] && continue
            if [ "$age" -gt "$sentinel_age" ]; then
                name=$(ps -o comm= -p "$pid" 2>/dev/null | tr -d " ")
                echo "  - $name (pid $pid, connected $((age - sentinel_age))s before capture started)"
            fi
        done
}

apply_ipv6_egress_guard() {
    command -v ip6tables >/dev/null 2>&1 || return 0
    local -a ip6=(ip6tables)
    [ "$(id -u)" -ne 0 ] && ip6=(sudo ip6tables)
    "${ip6[@]}" -N GLASSTAP_V6 2>/dev/null || "${ip6[@]}" -F GLASSTAP_V6 2>/dev/null || return 0
    "${ip6[@]}" -A GLASSTAP_V6 -o lo -j RETURN 2>/dev/null || true
    "${ip6[@]}" -A GLASSTAP_V6 -m mark --mark 0x1337 -j RETURN 2>/dev/null || true
    "${ip6[@]}" -A GLASSTAP_V6 -d ::1/128 -j RETURN 2>/dev/null || true
    "${ip6[@]}" -A GLASSTAP_V6 -d fe80::/10 -j RETURN 2>/dev/null || true
    "${ip6[@]}" -A GLASSTAP_V6 -j REJECT 2>/dev/null || true
    "${ip6[@]}" -C OUTPUT -j GLASSTAP_V6 2>/dev/null || "${ip6[@]}" -A OUTPUT -j GLASSTAP_V6 2>/dev/null || true
}

remove_ipv6_egress_guard() {
    command -v ip6tables >/dev/null 2>&1 || return 0
    local -a ip6=(ip6tables)
    [ "$(id -u)" -ne 0 ] && ip6=(sudo ip6tables)
    local ch
    for ch in GLASSTAP_V6 GLASSGATE_V6; do
        while "${ip6[@]}" -D OUTPUT -j "$ch" 2>/dev/null; do :; done
        "${ip6[@]}" -F "$ch" 2>/dev/null || true
        "${ip6[@]}" -X "$ch" 2>/dev/null || true
    done
}

dns_lockdown_enabled() {
    [ -f "$POLICY_FILE" ] || return 1
    grep -Eq '^[[:space:]]*block_dns_tunneling:[[:space:]]*true([[:space:]]|$|#)' "$POLICY_FILE"
}

apply_dns_egress_guard() {
    dns_lockdown_enabled || return 0
    command -v iptables >/dev/null 2>&1 || return 0
    local -a ipt=(iptables)
    [ "$(id -u)" -ne 0 ] && ipt=(sudo iptables)
    "${ipt[@]}" -N GLASSTAP_DNS 2>/dev/null || "${ipt[@]}" -F GLASSTAP_DNS 2>/dev/null || return 0
    "${ipt[@]}" -A GLASSTAP_DNS -o lo -j RETURN 2>/dev/null || true
    "${ipt[@]}" -A GLASSTAP_DNS -m mark --mark 0x1337 -j RETURN 2>/dev/null || true
    "${ipt[@]}" -A GLASSTAP_DNS -d 127.0.0.0/8 -j RETURN 2>/dev/null || true
    local ns
    while read -r ns; do
        if [[ "$ns" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
            "${ipt[@]}" -A GLASSTAP_DNS -d "${ns}/32" -j RETURN 2>/dev/null || true
        fi
    done < <(awk '$1 == "nameserver" {print $2}' /etc/resolv.conf 2>/dev/null || true)
    "${ipt[@]}" -A GLASSTAP_DNS -p udp --dport 53 -j REJECT --reject-with icmp-port-unreachable 2>/dev/null || true
    "${ipt[@]}" -A GLASSTAP_DNS -p tcp --dport 53 -j REJECT --reject-with tcp-reset 2>/dev/null || true
    "${ipt[@]}" -C OUTPUT -p udp --dport 53 -j GLASSTAP_DNS 2>/dev/null || "${ipt[@]}" -A OUTPUT -p udp --dport 53 -j GLASSTAP_DNS 2>/dev/null || true
    "${ipt[@]}" -C OUTPUT -p tcp --dport 53 -j GLASSTAP_DNS 2>/dev/null || "${ipt[@]}" -A OUTPUT -p tcp --dport 53 -j GLASSTAP_DNS 2>/dev/null || true
}

remove_dns_egress_guard() {
    command -v iptables >/dev/null 2>&1 || return 0
    local -a ipt=(iptables)
    [ "$(id -u)" -ne 0 ] && ipt=(sudo iptables)
    local ch
    for ch in GLASSTAP_DNS GLASSGATE_DNS; do
        while "${ipt[@]}" -D OUTPUT -p udp --dport 53 -j "$ch" 2>/dev/null; do :; done
        while "${ipt[@]}" -D OUTPUT -p tcp --dport 53 -j "$ch" 2>/dev/null; do :; done
        "${ipt[@]}" -F "$ch" 2>/dev/null || true
        "${ipt[@]}" -X "$ch" 2>/dev/null || true
    done
}

scope_nat_proxy_port_returns() {
    # Legacy workaround for Glassgate < 0.5.9, which emitted unscoped
    # `-p tcp --dport <proxy_port> -j RETURN` rules in NAT GLASSGATE.
    # Glassgate/Glasstap >= 0.5.9 scopes those rules with `-m addrtype --dst-type LOCAL`.
    command -v iptables >/dev/null 2>&1 || return 0
    local ver=""
    if [ -f "$SENTINEL_SRC_DIR/bin/VERSION" ]; then
        ver="$(tr -d '[:space:]' < "$SENTINEL_SRC_DIR/bin/VERSION" 2>/dev/null || true)"
    fi
    if [ -n "$ver" ] && ! version_gt "0.5.9" "$ver"; then
        return 0
    fi
    local -a ipt=(iptables)
    [ "$(id -u)" -ne 0 ] && ipt=(sudo iptables)
    local p
    for p in "$SOCKS_PORT" "$HTTP_PORT" "$UI_PORT" "$TRANSPARENT_PORT"; do
        while "${ipt[@]}" -t nat -D GLASSGATE -p tcp -m tcp --dport "$p" -j RETURN 2>/dev/null; do :; done
    done
}

resolve_ui_bind() {
    if [ -n "${SENTINEL_UI_BIND:-}" ]; then
        printf '%s\n' "$SENTINEL_UI_BIND"
        return 0
    fi
    local ip=""
    if command -v ip >/dev/null 2>&1; then
        # Prefer the default-gateway interface (eth0 on Docker bridge), NOT tun0/wg0
        # when a VPN is connected. `ip -4 route show default` survives OpenVPN's
        # 0.0.0.0/1 + 128.0.0.0/1 split routes.
        local gw_dev
        gw_dev="$(ip -4 route show default 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev"){print $(i+1); exit}}' || true)"
        if [ -n "$gw_dev" ]; then
            ip="$(ip -o -4 addr show dev "$gw_dev" scope global 2>/dev/null | awk '{split($4,a,"/"); print a[1]; exit}' || true)"
        fi
        if [ -z "$ip" ]; then
            ip="$(ip -o -4 addr show scope global 2>/dev/null | awk '$2 !~ /^(tun|tap|wg|lo)/ {split($4,a,"/"); print a[1]; exit}' || true)"
        fi
    fi
    if [ -z "$ip" ] && command -v hostname >/dev/null 2>&1; then
        ip="$(hostname -I 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i ~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/ && $i !~ /^127\./){print $i; exit}}' || true)"
    fi
    printf '%s\n' "${ip:-127.0.0.1}"
}

apply_ui_ingress_guard() {
    command -v iptables >/dev/null 2>&1 || return 0
    local ui_bind="${1:-}"
    local -a ipt=(iptables)
    [ "$(id -u)" -ne 0 ] && ipt=(sudo iptables)
    "${ipt[@]}" -N GLASSTAP_UI 2>/dev/null || "${ipt[@]}" -F GLASSTAP_UI 2>/dev/null || return 0
    "${ipt[@]}" -A GLASSTAP_UI -i lo -j RETURN 2>/dev/null || true
    "${ipt[@]}" -A GLASSTAP_UI -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN 2>/dev/null || true
    if [ -n "$ui_bind" ] && [[ "$ui_bind" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        "${ipt[@]}" -A GLASSTAP_UI -s "${ui_bind}/32" -j RETURN 2>/dev/null || true
    fi
    local gw=""
    if command -v ip >/dev/null 2>&1; then
        gw="$(ip -4 route show default 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="via"){print $(i+1); exit}}' || true)"
    fi
    if [ -n "$gw" ] && [[ "$gw" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        "${ipt[@]}" -A GLASSTAP_UI -s "${gw}/32" -j RETURN 2>/dev/null || true
    fi
    "${ipt[@]}" -A GLASSTAP_UI -j DROP 2>/dev/null || true
    "${ipt[@]}" -C INPUT -p tcp --dport "$UI_PORT" -j GLASSTAP_UI 2>/dev/null || \
        "${ipt[@]}" -I INPUT 1 -p tcp --dport "$UI_PORT" -j GLASSTAP_UI 2>/dev/null || true
}

remove_ui_ingress_guard() {
    command -v iptables >/dev/null 2>&1 || return 0
    local -a ipt=(iptables)
    [ "$(id -u)" -ne 0 ] && ipt=(sudo iptables)
    local ch
    for ch in GLASSTAP_UI GLASSGATE_UI; do
        while "${ipt[@]}" -D INPUT -p tcp --dport "$UI_PORT" -j "$ch" 2>/dev/null; do :; done
        "${ipt[@]}" -F "$ch" 2>/dev/null || true
        "${ipt[@]}" -X "$ch" 2>/dev/null || true
    done
}

start_daemon() {
    if ! tool_enabled sentinel; then
        echo "[*] Sentinel disabled (INSTALL_SENTINEL=0 in .devcontainer/tools.env), skipping."
        return 0
    fi
    local running_pid
    if running_pid="$(rust_daemon_pid 2>/dev/null)"; then
        echo "[*] Glasstap already running (pid $running_pid)."
        return 0
    fi
    ensure_shared_files
    ensure_ca_trusted
    local ui_bind
    ui_bind="$(resolve_ui_bind)"
    echo "[*] Starting Glasstap (pure-Rust transparent L7 proxy + Web UI ${ui_bind}:$UI_PORT)..."
    local -a extra_args=()
    if [ -n "$INTERCEPT_PORTS" ]; then
        extra_args+=(--intercept-ports "$INTERCEPT_PORTS")
    fi
    if [ "$ALL_PORTS" = "1" ] || [ "$ALL_PORTS" = "true" ]; then
        extra_args+=(--all-ports)
    fi
    run_sentinel_root start -d \
        --ui-bind "$ui_bind" \
        --ui-port "$UI_PORT" \
        --http-port "$HTTP_PORT" \
        --socks-port "$SOCKS_PORT" \
        --transparent-port "$TRANSPARENT_PORT" \
        --transparent \
        --strict-ports \
        "${extra_args[@]}"
    local rc=$?
    if [ $rc -ne 0 ]; then
        return $rc
    fi
    if [ "$(id -u)" -eq 0 ]; then
        printf '%s\n' "$ui_bind" > /run/glasstap-ui.bind
        printf '%s\n' "$ui_bind" > /run/glassgate-ui.bind
        chmod 644 /run/glasstap-ui.bind /run/glassgate-ui.bind 2>/dev/null || true
    else
        printf '%s\n' "$ui_bind" | sudo tee /run/glasstap-ui.bind /run/glassgate-ui.bind >/dev/null 2>&1 || true
        sudo chmod 644 /run/glasstap-ui.bind /run/glassgate-ui.bind 2>/dev/null || true
    fi
    scope_nat_proxy_port_returns
    apply_ui_ingress_guard "$ui_bind"
    apply_dns_egress_guard
    apply_ipv6_egress_guard
    local stale
    stale=$(stale_clients)
    if [ -n "$stale" ]; then
        echo
        echo "[!] These already had connections open, so their existing TLS sessions"
        echo "    cannot be decrypted (the keys predate this capture):"
        echo "$stale"
        echo "    Run 'sentinel reconnect' to bounce them through the proxy."
    fi
}

stop_daemon() {
    echo "[*] Stopping Glasstap..."
    remove_ipv6_egress_guard
    remove_dns_egress_guard
    remove_ui_ingress_guard
    rm -f /run/glasstap-ui.bind /run/glassgate-ui.bind 2>/dev/null || sudo rm -f /run/glasstap-ui.bind /run/glassgate-ui.bind 2>/dev/null || true
    run_sentinel_root stop || true
    run_sentinel_root mode off >/dev/null 2>&1 || true
    echo "[+] Glasstap stopped."
}

case "${1:-status}" in
    start)
        start_daemon
        ;;
    stop)
        stop_daemon
        ;;
    restart)
        stop_daemon
        sleep 0.5
        start_daemon
        ;;
    status)
        run_sentinel_root status
        STALE=$(stale_clients)
        if [ -n "$STALE" ]; then
            echo
            echo "Clients whose existing TLS sessions predate Sentinel:"
            echo "$STALE"
            echo "  Run 'sentinel reconnect' to bounce them."
        fi
        ;;
    doctor)
        shift
        run_sentinel_root doctor "$@"
        ;;
    version)
        shift
        run_sentinel_root version "$@"
        ;;
    logs|log)
        shift
        if [ $# -eq 0 ]; then
            if [ -f "$DAEMON_LOG" ]; then
                tail -f -n 50 "$DAEMON_LOG"
            else
                echo "No daemon log yet at $DAEMON_LOG."
            fi
        else
            run_sentinel_root logs "$@"
        fi
        ;;
    token)
        if [ "$(id -u)" -ne 0 ]; then
            echo "Error: sentinel token is root-only; run from host via 'gcage sentinel token'." >&2
            exit 1
        fi
        if [ "${2:-}" = "rotate" ] || [ "${2:-}" = "--rotate" ]; then
            run_sentinel_root token rotate >/dev/null
            if rust_daemon_active; then
                stop_daemon >/dev/null
                sleep 0.5
                start_daemon >/dev/null
            fi
        fi
        if [ ! -f "$TOKEN_FILE" ]; then
            run_sentinel_root token show >/dev/null 2>&1 || true
        fi
        cat "$TOKEN_FILE"
        ;;
    url)
        if [ "$(id -u)" -ne 0 ]; then
            echo "http://127.0.0.1:${UI_HOST_PORT}/  (run 'gcage sentinel url' on host for tokenized URL)"
            exit 0
        fi
        if [ ! -f "$TOKEN_FILE" ]; then
            run_sentinel_root token show >/dev/null 2>&1 || true
        fi
        TOK="$(tr -d '\r\n' < "$TOKEN_FILE" 2>/dev/null || true)"
        if [ -n "$TOK" ]; then
            echo "http://127.0.0.1:${UI_HOST_PORT}/?token=${TOK}"
        else
            echo "No token file at $TOKEN_FILE" >&2
            exit 1
        fi
        ;;
    ui)
        case "${2:-status}" in
            start)   start_daemon ;;
            stop)    stop_daemon ;;
            restart) stop_daemon; sleep 0.5; start_daemon ;;
            status)
                if ui_pid="$(rust_daemon_pid 2>/dev/null)"; then
                    echo "Glasstap Web UI: running (glasstap pid $ui_pid, port :$UI_PORT, host :$UI_HOST_PORT)"
                else
                    echo "Glasstap Web UI: stopped"
                fi
                ;;
            logs)
                [ -f "$DAEMON_LOG" ] && tail -f -n 50 "$DAEMON_LOG" || echo "No daemon log yet."
                ;;
            token)
                shift 2
                exec "$0" token "$@"
                ;;
            url)
                exec "$0" url
                ;;
            *)
                echo "Usage: sentinel ui {start|stop|restart|status|logs|url|token}" >&2
                exit 1
                ;;
        esac
        ;;
    reconnect)
        echo "[*] Reconnecting long-lived clients so their TLS goes through Glasstap..."
        if command -v multica >/dev/null 2>&1; then
            multica daemon restart 2>&1 | sed "s/^/    /"
        fi
        echo "[+] Done. Anything else holding an old connection needs its own restart."
        ;;
    mode|ca|cache|manifest|rollback|rewrites|rewrite|rules|rule|fixtures|fixture|templates|template|dissectors|dissector|ai|about)
        run_sentinel_root "$@"
        ;;
    refresh-dns-guard)
        apply_dns_egress_guard
        ;;
    env|run)
        if [ -r "$ENV_FILE" ]; then
            load_sentinel_env_file "$ENV_FILE"
        fi
        env GLASSTAP_CONTAINER=1 \
            GLASSTAP_CONFIG_DIR="$CONFIG_DIR" \
            GLASSTAP_CACHE_DIR="$SHARED_ROOT" \
            GLASSTAP_POLICY_FILE="$POLICY_FILE" \
            GLASSTAP_REWRITES_FILE="$REWRITES_FILE" \
            GLASSGATE_CONTAINER=1 \
            GLASSGATE_CONFIG_DIR="$CONFIG_DIR" \
            GLASSGATE_CACHE_DIR="$SHARED_ROOT" \
            GLASSGATE_POLICY_FILE="$POLICY_FILE" \
            GLASSGATE_REWRITES_FILE="$REWRITES_FILE" \
            SENTINEL_CONTAINER=1 \
            SENTINEL_CONFIG_DIR="$CONFIG_DIR" \
            SENTINEL_CACHE_DIR="$SHARED_ROOT" \
            "$RUST_BIN" --no-banner "$@"
        ;;
    stream)
        shift
        if [ "$(id -u)" -eq 0 ] && [ -f /workspace/scripts/inspect-glassgate.py ]; then
            exec python3 /workspace/scripts/inspect-glassgate.py --local stream "$@"
        fi
        echo "[*] Live flow streaming requires the root-only Glasstap UI token."
        echo "[*] Run 'gcage sentinel stream' (or 'gcage inspect --stdout') on the host."
        ;;
    *)
        echo "Usage: sentinel {start|stop|restart|status|doctor|version|reconnect|ui <cmd>|url|token|logs|stream|mode|ca|cache|manifest|rollback|rewrites|fixtures|dissectors|ai|about|env|run}"
        exit 1
        ;;
esac
