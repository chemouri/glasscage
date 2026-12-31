#!/usr/bin/env bash
set -euo pipefail

# shellcheck disable=SC1091
source dev-container-features-test-lib

check "glasstap binary installed" command -v glasstap
check "gtap alias installed" command -v gtap
check "glasstap version output" glasstap --no-banner --version
check "feature starter installed" test -x /usr/local/bin/glasstap-feature-start
check "no bundled glassgate CA" bash -c '! test -f /usr/local/share/ca-certificates/glassgate-ca.crt'
check "runtime CA generated and trusted" test -f /usr/local/share/ca-certificates/glasstap-ca.crt

reportResults
