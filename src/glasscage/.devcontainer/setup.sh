#!/usr/bin/env bash
set -euo pipefail

DESKTOP="${GLASSCAGE_DESKTOP:-true}"
FIREWALL_PROFILE="${GLASSCAGE_FIREWALL_PROFILE:-enforce}"
AGENTS="${GLASSCAGE_AGENTS:-claude}"

# Block accidental `git push` inside the container by default (matches Glasscage C-3).
for scheme in "https://" "http://" "ssh://" "git+ssh://" "git://" "git@"; do
  sudo -n git config --system --add url."nopush://".pushInsteadOf "$scheme" || true
done

if [[ "$DESKTOP" == "true" || "$DESKTOP" == "1" ]]; then
  sudo -n apt-get update -qq
  sudo -n DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    tigervnc-standalone-server novnc openbox xterm || true
  sudo -n apt-get clean
  sudo -n rm -rf /var/lib/apt/lists/*
fi

sudo -n mkdir -p /shared/glasstap/logs /shared/glasstap/captures
mode="enforce"
default_action="allow"
case "$FIREWALL_PROFILE" in
  audit) mode="audit"; default_action="allow" ;;
  strict) mode="enforce"; default_action="block" ;;
  *) mode="enforce"; default_action="allow" ;;
esac

sudo -n sh -c "cat > /shared/glasstap/egress.yaml <<'YAML'
version: \"1.0\"
enabled: true
mode: \"${mode}\"
default_action: \"${default_action}\"
log_file: \"/shared/glasstap/logs/egress-violations.log\"
mitigations:
  block_dns_tunneling: true
  block_direct_ip: true
  enforce_sni_host_match: true
YAML"

echo "[glasscage-template] Ready (desktop=${DESKTOP}, firewall=${FIREWALL_PROFILE}, agents=${AGENTS})."
