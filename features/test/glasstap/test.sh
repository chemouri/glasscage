#!/usr/bin/env bash
set -euo pipefail

# shellcheck disable=SC1091
source dev-container-features-test-lib

check "glasstap binary installed" command -v glasstap
check "gtap alias installed" command -v gtap
check "glasstap version output" glasstap --no-banner --version
check "feature starter installed" test -x /usr/local/bin/glasstap-feature-start
check "no bundled ca shipped in /usr/local/share/ca-certificates prior to start" bash -c '! test -f /usr/local/share/ca-certificates/glassgate-ca.crt'
check "runtime CA generation works" bash -c '
  tmp="$(mktemp -d)"
  trap "rm -rf $tmp" EXIT
  ca="$(GLASSTAP_CONFIG_DIR="$tmp/cfg" GLASSTAP_CREDS_DIR="$tmp/creds" GLASSTAP_CACHE_DIR="$tmp/cache" glasstap --no-banner ca path)"
  test -f "$ca"
  openssl x509 -in "$ca" -noout -subject | grep -q "Glasstap"
'

reportResults
