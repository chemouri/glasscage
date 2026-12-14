#!/bin/bash
# Wire up the Cursor CLI on every container start: restore its login into a
# fresh volume, reinstall the binary if it is missing, and start the
# background backup. Idempotent - see scripts/cursor-ctl.sh.
# Skipped when the tool is switched off in .devcontainer/tools.env.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled cursor
exec /workspace/scripts/cursor-ctl.sh ensure
