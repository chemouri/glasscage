#!/usr/bin/env bash
# Backward-compatibility wrapper for update-glasstap-bin.sh
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$SCRIPT_DIR/update-glasstap-bin.sh" "$@"
