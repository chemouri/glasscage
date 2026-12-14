#!/bin/bash
# Start the CLIProxyAPI AI Gateway + Management Center WebUI on every container
# start (idempotent - the control script no-ops if it's already running, and
# prints the management URL + key either way). See scripts/cliproxy-ctl.sh.
# Skipped when the tool is switched off in .devcontainer/tools.env - otherwise
# `ensure`/`start` would happily bring a tool back that was left out of the image.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled cliproxy
exec /workspace/scripts/cliproxy-ctl.sh start
