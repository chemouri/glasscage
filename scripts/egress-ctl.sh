#!/bin/bash
# Control script for Sentinel Egress Whitelisting & Guard.
#
# Runs INSIDE the devcontainer or via `devc egress <cmd>`.
# Reads /shared/egress.yaml (bind-mounted to shared/egress.yaml on host).
set -uo pipefail

POLICY_FILE="${SENTINEL_EGRESS_CONFIG:-/shared/egress.yaml}"
FALLBACK_POLICY="/workspace/.devcontainer/sentinel/egress.yaml"
VIOLATIONS_LOG="/shared/logs/egress-violations.log"
PYTHON3="${PYTHON3:-/usr/bin/python3}"

info() { echo "[egress] $*"; }
warn() { echo "[egress] WARN: $*" >&2; }
err()  { echo "[egress] ERROR: $*" >&2; }

ensure_policy() {
  if [ ! -f "$POLICY_FILE" ] && [ -f "$FALLBACK_POLICY" ]; then
    mkdir -p "$(dirname "$POLICY_FILE")"
    cp "$FALLBACK_POLICY" "$POLICY_FILE"
    info "seeded policy template to $POLICY_FILE"
  fi
}

cmd_status() {
  ensure_policy
  if [ ! -f "$POLICY_FILE" ]; then
    err "no policy file found at $POLICY_FILE"
    return 1
  fi

  local enabled mode def_action
  enabled="$(grep -E "^enabled:" "$POLICY_FILE" | head -1 | awk '{print $2}' | tr -d '\"' || echo "unknown")"
  mode="$(grep -E "^mode:" "$POLICY_FILE" | head -1 | awk '{print $2}' | tr -d '\"' || echo "enforce")"
  def_action="$(grep -E "^default_action:" "$POLICY_FILE" | head -1 | awk '{print $2}' | tr -d '\"' || echo "allow")"

  info "policy file    : $POLICY_FILE"
  info "guard enabled  : $enabled"
  info "policy mode    : $mode"
  info "default action : $def_action"

  local v_count=0
  if [ -f "$VIOLATIONS_LOG" ]; then
    if [ -r "$VIOLATIONS_LOG" ]; then
      v_count="$(wc -l < "$VIOLATIONS_LOG")"
    else
      v_count="$(sudo wc -l "$VIOLATIONS_LOG" 2>/dev/null | awk '{print $1}')"
      v_count="${v_count:-0}"
    fi
  fi
  info "violations log : $VIOLATIONS_LOG ($v_count incident(s))"

  echo
  info "Configured service rules:"
  "$PYTHON3" -c "
import yaml
try:
    with open('$POLICY_FILE') as f:
        data = yaml.safe_load(f)
    for svc in data.get('services', []):
        name = svc.get('name', 'unnamed')
        status = 'enabled' if svc.get('enabled', True) else 'disabled'
        allowed = len(svc.get('allowed_domains', []))
        blocked = len(svc.get('blocked_domains', []))
        print(f'  - {name:16} [{status}] ({allowed} allowed domains, {blocked} blocked)')
except Exception as e:
    print('  (error parsing services:', e, ')')
" 2>/dev/null || true
}

cmd_enforce() {
  ensure_policy
  sed -i -E 's/^[[:space:]]*mode:[[:space:]]*.*/mode: "enforce"/' "$POLICY_FILE"
  info "switched policy mode to 'enforce' (blocking violations)"
}

cmd_audit() {
  ensure_policy
  sed -i -E 's/^[[:space:]]*mode:[[:space:]]*.*/mode: "audit"/' "$POLICY_FILE"
  info "switched policy mode to 'audit' (log violations without blocking)"
}

cmd_logs() {
  local sub="${1:-tail}"
  if [ ! -f "$VIOLATIONS_LOG" ]; then
    info "no violations recorded yet ($VIOLATIONS_LOG is empty)"
    return 0
  fi
  case "$sub" in
    tail)
      if [ ! -r "$VIOLATIONS_LOG" ] && [ "$(id -u)" -ne 0 ]; then
        sudo tail -f -n 50 "$VIOLATIONS_LOG"
      else
        tail -f -n 50 "$VIOLATIONS_LOG"
      fi
      ;;
    last|dump)
      if [ ! -r "$VIOLATIONS_LOG" ] && [ "$(id -u)" -ne 0 ]; then
        sudo cat "$VIOLATIONS_LOG"
      else
        cat "$VIOLATIONS_LOG"
      fi
      ;;
    clean)
      if [ ! -w "$VIOLATIONS_LOG" ] && [ ! -w "$(dirname "$VIOLATIONS_LOG")" ] && [ "$(id -u)" -ne 0 ]; then
        sudo rm -f "$VIOLATIONS_LOG"
      else
        rm -f "$VIOLATIONS_LOG"
      fi
      info "cleared $VIOLATIONS_LOG"
      ;;
    *)
      err "unknown logs subcommand: $sub (tail|last|clean)"
      return 1
      ;;
  esac
}

cmd_test() {
  local target="${1:-}" proc="${2:-aistudio2api}"
  if [ -z "$target" ]; then
    err "Usage: devc egress test <hostname> [process_name]"
    return 1
  fi
  ensure_policy
  info "Checking policy rule for domain '$target' against service rule '$proc'..."
  "$PYTHON3" -c "
import sys, yaml

def matches_domain(host, pattern):
    host = host.lower().strip()
    pattern = pattern.lower().strip()
    if pattern.startswith('*.'):
        suffix = pattern[2:]
        return host == suffix or host.endswith('.' + suffix)
    return host == pattern

target = '$target'
proc = '$proc'
policy_file = '$POLICY_FILE'

with open(policy_file) as f:
    cfg = yaml.safe_load(f)

matched = None
for svc in cfg.get('services', []):
    procs = [p.lower() for p in svc.get('match', {}).get('processes', [])]
    if any(p in proc.lower() for p in procs):
        matched = svc
        break

if not matched:
    print(f'[egress] Process \"{proc}\" does not match any service rules. Default: {cfg.get(\"default_action\", \"allow\")}')
    sys.exit(0)

rule_name = matched.get('name')
for b in matched.get('blocked_domains', []):
    if matches_domain(target, b):
        print(f'[egress] BLOCKED: \"{target}\" matches blocked_domains rule in service \"{rule_name}\" ({b})')
        sys.exit(1)

for a in matched.get('allowed_domains', []):
    if matches_domain(target, a):
        print(f'[egress] ALLOWED: \"{target}\" matches allowed_domains rule in service \"{rule_name}\" ({a})')
        sys.exit(0)

print(f'[egress] BLOCKED: \"{target}\" is NOT in allowed_domains for service \"{rule_name}\"')
sys.exit(1)
"
}

case "${1:-}" in
  status)   cmd_status ;;
  enforce)  cmd_enforce ;;
  audit)    cmd_audit ;;
  log|logs) shift; cmd_logs "$@" ;;
  test)     shift; cmd_test "$@" ;;
  help|-h|--help)
    echo "Usage: egress-ctl.sh <status|enforce|audit|logs|test <domain> [process]>"
    echo
    echo "Commands:"
    echo "  status               Show policy mode, active rules, and violation stats"
    echo "  enforce              Switch policy to enforce mode (actively block violations)"
    echo "  audit                Switch policy to audit mode (log violations without blocking)"
    echo "  logs [tail|dump|clean] View or clear the violations log (/shared/logs/egress-violations.log)"
    echo "  test <domain> [proc] Check whether a domain matches allowed/blocked rules in policy"
    exit 0
    ;;
  "")       cmd_status ;;
  *)
    err "unknown command: $1"
    echo "Usage: egress-ctl.sh <status|enforce|audit|logs|test <domain> [process]>"
    exit 1
    ;;
esac
