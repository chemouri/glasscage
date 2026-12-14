#!/bin/bash
# Wire up the Grok CLI on every container start: keep its 160 MB binary payload
# out of $HOME, restore auth.json into a fresh data dir, reinstall the binary if
# it's missing, point its log directory at /scratchpad/grok/logs, and start the
# background credential backup. Idempotent - see scripts/grok-ctl.sh.
# Skipped when the tool is switched off in .devcontainer/tools.env - otherwise
# `ensure`/`start` would happily bring a tool back that was left out of the image.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled grok
exec /workspace/scripts/grok-ctl.sh ensure
