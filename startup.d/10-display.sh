#!/bin/bash
# Start the virtual X11 display (Xvfb :99) + x11vnc + noVNC WebUI on :7900
# on every container start (idempotent - no-ops if already running).
# Provides a working GUI display for headless browsers (Camoufox, Playwright, Chromium).
exec /workspace/scripts/display-ctl.sh start
