#!/bin/bash
# Start every registered desktop app (scripts/desktop-apps/*.conf) that is
# enabled in .devcontainer/tools.env, on the virtual display (Xvfb :99 -
# drive them via noVNC http://127.0.0.1:7900/vnc.html or CDP). Idempotent -
# see scripts/desktop-ctl.sh.
[ -f /workspace/scripts/_tools.sh ] && . /workspace/scripts/_tools.sh
shopt -s nullglob
for conf in /workspace/scripts/desktop-apps/*.conf; do
  app="$(basename "$conf" .conf)"
  if tool_enabled "$app"; then
    /workspace/scripts/desktop-ctl.sh "$app" ensure
  else
    echo "[startup] desktop app $app disabled (INSTALL_$(printf '%s' "${app^^}" | tr '-' '_')=0 in .devcontainer/tools.env), skipping"
  fi
done
