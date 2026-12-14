#!/bin/bash
# Start the AIStudio2API AI Gateway + WebUI on every container start
# (idempotent - the control script no-ops if it's already running, and prints
# the WebUI URL, admin password and client API key either way). This is what
# makes the gateway come back by itself after `devc down` / `devc up`.
# See scripts/aistudio2api-ctl.sh.
# Skipped when the tool is switched off in .devcontainer/tools.env - otherwise
# `ensure`/`start` would happily bring a tool back that was left out of the image.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh && tool_skip_if_disabled aistudio2api
exec /workspace/scripts/aistudio2api-ctl.sh start
