#!/bin/bash
# Start the OmniRoute AI Gateway + dashboard on every container start
# (idempotent - the control script no-ops if it's already running, and prints
# the dashboard URL, password and client key either way). This is what makes
# the gateway come back by itself after `devc down` / `devc up`.
# See scripts/omniroute-ctl.sh.
# Skipped when the tool is switched off in .devcontainer/tools.env - otherwise
# `ensure`/`start` would happily bring a tool back that was left out of the image.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled omniroute
exec /workspace/scripts/omniroute-ctl.sh start
