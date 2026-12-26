#!/bin/bash
# Wire up REA (rea-agents) on every container start: restore persisted
# ~/.config/rea settings and keep provider paths aligned. Idempotent — never
# downloads packages or Hopper on boot. Skipped when INSTALL_REA=0 in
# .devcontainer/tools.env.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled rea
exec /workspace/scripts/rea-ctl.sh ensure
