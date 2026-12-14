#!/bin/bash
# Wire up the Kiro CLI on every container start: restore its credentials into
# fresh volumes, reinstall the binary if it is missing, and start the
# background credential backup. Idempotent - see scripts/kiro-ctl.sh.
# Skipped when the tool is switched off in .devcontainer/tools.env - otherwise
# `ensure`/`start` would happily bring a tool back that was left out of the image.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled kiro
exec /workspace/scripts/kiro-ctl.sh ensure
