#!/bin/sh
# Wrapper around Google Chrome / Chromium for gflow-cli inside Docker containers
# where Chrome's setuid/user-namespace sandbox cannot initialize (exit code 82).
set -eu
for candidate in \
  /opt/google/chrome/chrome \
  /usr/bin/google-chrome \
  /usr/bin/chromium \
  /usr/bin/chromium-browser; do
  if [ -x "$candidate" ]; then
    exec "$candidate" --no-sandbox --disable-dev-shm-usage "$@"
  fi
done
for candidate in "$HOME"/.cache/ms-playwright/chromium-*/chrome-*/chrome; do
  if [ -x "$candidate" ]; then
    exec "$candidate" --no-sandbox --disable-dev-shm-usage "$@"
  fi
done
echo "gflow-chrome-wrapper: no Chrome/Chromium binary found" >&2
exit 127
