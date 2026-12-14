#!/usr/bin/env python3
"""websockify with `Cache-Control: no-cache` on every static noVNC response.

Plain `websockify --web` sends only Last-Modified, so browsers heuristically
cache app/ui.js & friends. After a noVNC upgrade they then run a stale ui.js
against the new vnc.html and crash in UI.start() (e.g. "Cannot read properties
of null (reading 'addEventListener')" in addClipboardHandlers). no-cache forces
revalidation (cheap 304s) so the page and its modules always match.

Same CLI as websockify; display-ctl.sh falls back to plain websockify if the
python module is not importable.
"""
import sys

from websockify import websocketproxy


def _patch(cls):
    orig = cls.end_headers

    def end_headers(self):
        # WebSocket upgrades (101) don't need it, but the header is harmless.
        self.send_header("Cache-Control", "no-cache")
        orig(self)

    cls.end_headers = end_headers


_patch(websocketproxy.ProxyRequestHandler)

if __name__ == "__main__":
    sys.argv[0] = "websockify"
    sys.exit(websocketproxy.websockify_init())
