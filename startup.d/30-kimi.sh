#!/bin/bash
# Wire up Kimi Code on every container start: restore its credentials into a
# fresh data dir, reinstall the binary if it's missing, point its log directory
# at /scratchpad/kimi/logs, and start the background credential backup.
# Idempotent - see scripts/kimi-ctl.sh.
# Skipped when the tool is switched off in .devcontainer/tools.env - otherwise
# `ensure`/`start` would happily bring a tool back that was left out of the image.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled kimi
exec /workspace/scripts/kimi-ctl.sh ensure
