#!/bin/bash
# T3 Code shim; generic desktop controller owns lifecycle and backups.
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/desktop-ctl.sh" t3-code "$@"
