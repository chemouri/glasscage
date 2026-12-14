#!/usr/bin/env bash
# Standalone container entrypoint for virtual-desktop/Dockerfile.
set -euo pipefail

/opt/virtual-desktop/bin/display-ctl.sh start

# Keep container alive while forwarding SIGTERM/SIGINT cleanly.
trap '/opt/virtual-desktop/bin/display-ctl.sh stop; exit 0' TERM INT
if [ "$#" -gt 0 ]; then
  exec "$@"
fi
while true; do
  sleep 3600 &
  wait $!
done
