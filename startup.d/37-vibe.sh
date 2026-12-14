#!/bin/bash
# Wire up the Mistral Vibe CLI on every container start: restore its API key
# into a fresh volume, reinstall the tool if it is missing, and start the
# background backup. Idempotent - see scripts/vibe-ctl.sh.
# Skipped when the tool is switched off in .devcontainer/tools.env.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled vibe
exec /workspace/scripts/vibe-ctl.sh ensure
