# Portable, standalone Virtual Desktop image (Ubuntu 26.04).
#
# Provides:
#   - TigerVNC (Xtigervnc) with dynamic XRandR browser resizing + UTF-8 clipboard
#     (automatic fallback to Xvfb + x11vnc)
#   - Openbox WM + tint2 clickable dock + sleek dark wallpaper (feh)
#   - xfce4-terminal (dark theme) + pcmanfm GUI file manager
#   - noVNC web desktop on :7900 with auto-connect, Firefox/Chrome/Safari
#     seamless clipboard bridge, and floating Control/View-only + Resize pill
#   - Computer-use CLI primitives (xdotool, wmctrl, xrandr, xclip, ffmpeg)
#   - Persistent user D-Bus + unlocked gnome-keyring-daemon for Electron safeStorage
#
# Standalone build:
#   docker build -t virtual-desktop -f virtual-desktop/Dockerfile virtual-desktop
# Compose:
#   docker compose -f virtual-desktop/docker-compose.yml up --build
FROM ubuntu:26.04

ARG DESKTOP_USER=desktop
ARG DESKTOP_UID=1000
ARG DESKTOP_GID=1000

COPY bin/install-packages.sh /tmp/install-packages.sh
RUN bash /tmp/install-packages.sh && rm -f /tmp/install-packages.sh

# Create non-root desktop user (reuse/rename existing UID 1000 if present on resolute)
RUN set -eu; \
    if getent passwd "$DESKTOP_UID" >/dev/null 2>&1; then \
      existing="$(getent passwd "$DESKTOP_UID" | cut -d: -f1)"; \
      if [ "$existing" != "$DESKTOP_USER" ]; then \
        usermod -l "$DESKTOP_USER" -d "/home/$DESKTOP_USER" -m "$existing"; \
        groupmod -n "$DESKTOP_USER" "$(getent group "$DESKTOP_GID" | cut -d: -f1)" 2>/dev/null || true; \
      fi; \
    else \
      groupadd -g "$DESKTOP_GID" "$DESKTOP_USER" 2>/dev/null || true; \
      useradd -m -u "$DESKTOP_UID" -g "$DESKTOP_GID" -s /bin/bash "$DESKTOP_USER"; \
    fi

# Install portable virtual-desktop module under /opt/virtual-desktop
COPY --chown=root:root assets/ /opt/virtual-desktop/assets/
COPY --chown=root:root bin/ /opt/virtual-desktop/bin/
COPY --chown=root:root web/ /opt/virtual-desktop/web/
RUN chmod 0755 /opt/virtual-desktop/bin/*.sh && \
    ln -sfn /opt/virtual-desktop/bin/display-ctl.sh /usr/local/bin/virtual-desktop && \
    ln -sfn /opt/virtual-desktop/bin/desktop-input.sh /usr/local/bin/desktop-input && \
    # Pre-wire noVNC web assets at image build time so the non-root runtime needs zero root privileges
    cp /opt/virtual-desktop/web/index.html /usr/share/novnc/index.html && \
    ln -sfn /opt/virtual-desktop/web/clipboard-bridge.js /usr/share/novnc/app/devc-clipboard.js && \
    ln -sfn /opt/virtual-desktop/web/desktop-overlay.js /usr/share/novnc/app/devc-overlay.js && \
    python3 - <<'PY'
p = "/usr/share/novnc/vnc.html"
html = open(p, "r", encoding="utf-8").read()
needle = '<script type="module" crossorigin="anonymous" src="app/ui.js"></script>'
inject = (
    needle
    + '\n    <script type="module" crossorigin="anonymous" src="app/devc-clipboard.js"></script>'
    + '\n    <script type="module" crossorigin="anonymous" src="app/devc-overlay.js"></script>'
)
if needle in html and 'app/devc-clipboard.js' not in html:
    open(p, "w", encoding="utf-8").write(html.replace(needle, inject, 1))
PY

ENV DISPLAY=:99 \
    DISPLAY_BACKEND=auto \
    DISPLAY_RESOLUTION=1920x1080x24 \
    DISPLAY_FPS=30 \
    DISPLAY_REQUIRE_AUTH=0 \
    NOVNC_PORT=7900 \
    VNC_PORT=5900

USER ${DESKTOP_USER}
WORKDIR /home/${DESKTOP_USER}

EXPOSE 7900

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
  CMD DISPLAY="${DISPLAY:-:99}" xdpyinfo >/dev/null 2>&1 && (echo >/dev/tcp/127.0.0.1/${NOVNC_PORT:-7900}) 2>/dev/null || exit 1

ENTRYPOINT ["/opt/virtual-desktop/bin/entrypoint.sh"]
