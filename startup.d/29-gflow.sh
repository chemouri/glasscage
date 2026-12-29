#!/bin/bash
# Start the gflow-cli Google Flow MCP & OpenAI-compatible image gateway on
# every container start (idempotent - the control script no-ops if it is
# already running and probes upward from port 8008 if the container port is
# busy). See scripts/gflow-ctl.sh.
# Skipped when the tool is switched off in .devcontainer/tools.env.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled gflow
exec /workspace/scripts/gflow-ctl.sh start
