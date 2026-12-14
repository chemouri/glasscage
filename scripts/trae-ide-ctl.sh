#!/bin/bash
# Backward-compatible shim: trae-ide is the first app managed by the generic
# desktop controller (scripts/desktop-ctl.sh, app definition in
# scripts/desktop-apps/trae-ide.conf). `devc trae-ide <cmd>` keeps working
# through this shim - new desktop apps should NOT copy a ctl script, they add
# one conf file instead. See docs/references/desktop-apps.md.
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/desktop-ctl.sh" trae-ide "$@"
