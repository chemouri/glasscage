#!/usr/bin/env bash
# Portable Ubuntu 26.04 (Resolute) package installer for the Virtual Desktop stack.
# Shared by virtual-desktop/Dockerfile (standalone) and .devcontainer/Dockerfile.
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive

apt-get update
apt-get install -y --no-install-recommends \
  tigervnc-standalone-server \
  tigervnc-tools \
  xvfb \
  x11vnc \
  novnc \
  websockify \
  openbox \
  tint2 \
  feh \
  pcmanfm \
  xfce4-terminal \
  xterm \
  adwaita-icon-theme \
  hicolor-icon-theme \
  fonts-dejavu-core \
  fontconfig \
  xdotool \
  wmctrl \
  x11-xserver-utils \
  x11-utils \
  xauth \
  xclip \
  autocutsel \
  ffmpeg \
  xdg-utils \
  desktop-file-utils \
  dbus-x11 \
  at-spi2-core \
  gir1.2-atspi-2.0 \
  python3-gi \
  libsecret-1-0 \
  gnome-keyring \
  libgtk-3-0t64 \
  libasound2t64 \
  libx11-xcb1 \
  libxcomposite1 \
  libxdamage1 \
  libxfixes3 \
  libxrandr2 \
  libxtst6 \
  python3

apt-get clean
rm -rf /var/lib/apt/lists/*
