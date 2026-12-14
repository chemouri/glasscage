#!/usr/bin/env bash
# Backward-compatibility wrapper for update-glassgate-bin.sh
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$SCRIPT_DIR/update-glassgate-bin.sh" "$@"
