#!/bin/bash
# Wire up Decepticon on every container start: restore its .env into a fresh
# volume, reinstall the launcher if it is missing, and start the background
# backup. Idempotent - see scripts/decepticon-ctl.sh.
# Skipped when the tool is switched off in .devcontainer/tools.env.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled decepticon
exec /workspace/scripts/decepticon-ctl.sh ensure
