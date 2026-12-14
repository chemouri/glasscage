#!/bin/bash
# Wire up Strix on every container start: restore its auth into a fresh
# volume, reinstall the tool if it is missing, and start the background
# backup. Idempotent - see scripts/strix-ctl.sh.
# Skipped when the tool is switched off in .devcontainer/tools.env.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled strix
exec /workspace/scripts/strix-ctl.sh ensure
