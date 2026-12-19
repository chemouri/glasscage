#!/bin/bash
# Wire up OpenHack on every container start: restore the PATH stub if it is
# missing and print where the operator-container dashboard lives. Idempotent -
# see scripts/openhack-ctl.sh. Skipped when the tool is switched off in
# .devcontainer/tools.env.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled openhack
exec /workspace/scripts/openhack-ctl.sh ensure
