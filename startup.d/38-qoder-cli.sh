#!/bin/bash
# Qoder CLI is independently opt-in.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled qoder-cli
exec /workspace/scripts/qoder-cli-ctl.sh ensure
