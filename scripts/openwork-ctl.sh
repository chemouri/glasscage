#!/bin/bash
# Per-app shim for OpenWork (different-ai/openwork), managed by the generic
# desktop-app controller (scripts/desktop-ctl.sh, definition in
# scripts/desktop-apps/openwork.conf). `devc openwork <cmd>` and
# `devc desktop openwork <cmd>` are identical.
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/desktop-ctl.sh" openwork "$@"
