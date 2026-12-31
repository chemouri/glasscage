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
  "$PYTHON3" - "$POLICY_FILE" 2>/dev/null <<'PY' || true
import sys, yaml
try:
    with open(sys.argv[1], encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    for svc in data.get('services', []):
        name = svc.get('name', 'unnamed')
        status = 'enabled' if svc.get('enabled', True) else 'disabled'
        allowed = len(svc.get('allowed_domains', []))
        blocked = len(svc.get('blocked_domains', []))
        print(f'  - {name:16} [{status}] ({allowed} allowed domains, {blocked} blocked)')
except Exception as e:
    print('  (error parsing services:', e, ')')
PY
}

_set_policy_mode() {
  local new_mode="$1"
  ensure_policy
  if [ ! -f "$POLICY_FILE" ]; then
    err "no policy file found at $POLICY_FILE"
    return 1
  fi
  "$PYTHON3" - "$POLICY_FILE" "$new_mode" <<'PY'
import os, re, stat, sys, tempfile
policy_path, new_mode = sys.argv[1], sys.argv[2]
with open(policy_path, encoding='utf-8') as f:
    text = f.read()
updated, count = re.subn(
    r'^[ 	]*mode:[ 	]*.*$',
    f'mode: "{new_mode}"',
    text,
    count=1,
    flags=re.MULTILINE,
)
if count == 0:
    sep = '' if (not text or text.endswith('\n')) else '\n'
    updated = f'{text}{sep}mode: "{new_mode}"\n'
st = os.stat(policy_path)
dir_name = os.path.dirname(os.path.abspath(policy_path)) or '.'
fd, tmp_path = tempfile.mkstemp(prefix='.egress-', dir=dir_name)
try:
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(updated)
    os.chmod(tmp_path, stat.S_IMODE(st.st_mode))
    os.replace(tmp_path, policy_path)
except BaseException:
    if os.path.exists(tmp_path):
        os.unlink(tmp_path)
    raise
PY
}

cmd_enforce() {
  _set_policy_mode enforce || return 1
  info "switched policy mode to 'enforce' (blocking violations)"
}

cmd_audit() {
  _set_policy_mode audit || return 1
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
  "$PYTHON3" - "$POLICY_FILE" "$target" "$proc" <<'PY'
import sys, yaml

def matches_domain(host, pattern):
    host = host.lower().strip()
    pattern = pattern.lower().strip()
    if pattern.startswith('*.'):
        suffix = pattern[2:]
        return host == suffix or host.endswith('.' + suffix)
    return host == pattern

policy_file, target, proc = sys.argv[1], sys.argv[2], sys.argv[3]

with open(policy_file, encoding='utf-8') as f:
    cfg = yaml.safe_load(f) or {}

matched = None
for svc in cfg.get('services', []):
    procs = [p.lower() for p in svc.get('match', {}).get('processes', [])]
    if any(p in proc.lower() for p in procs):
        matched = svc
        break

if not matched:
    default_action = str(cfg.get('default_action', 'allow')).lower().strip()
    print(f'[egress] Process "{proc}" does not match any service rules. Default: {default_action}')
    sys.exit(1 if default_action in ('block', 'deny') else 0)

rule_name = matched.get('name')
for b in matched.get('blocked_domains', []):
    if matches_domain(target, b):
        print(f'[egress] BLOCKED: "{target}" matches blocked_domains rule in service "{rule_name}" ({b})')
        sys.exit(1)

for a in matched.get('allowed_domains', []):
    if matches_domain(target, a):
        print(f'[egress] ALLOWED: "{target}" matches allowed_domains rule in service "{rule_name}" ({a})')
        sys.exit(0)

print(f'[egress] BLOCKED: "{target}" is NOT in allowed_domains for service "{rule_name}"')
sys.exit(1)
PY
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
