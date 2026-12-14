#!/bin/bash
# Bring up RiseupVPN on every container start (idempotent). This is what makes
# the VPN come back by itself after `devc down` / `devc up`, and what applies
# the autostart preference after a rebuild.
#
# On a container built before the VPN was part of the image, `ensure` detects
# the missing /dev/net/tun device or openvpn binary, explains that in one
# paragraph and exits 0 - it can never block startup.
# See scripts/vpn-ctl.sh.
exec /workspace/scripts/vpn-ctl.sh ensure
