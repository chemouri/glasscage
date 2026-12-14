#!/usr/bin/env python3
"""Inject the devc clipboard bridge + control-pill overlay into noVNC's vnc.html.

Called by display-ctl.sh (ensure_novnc_web) on every display start. Idempotent:
exit 0 = injected, 3 = nothing to do, 2 = no known anchor (noVNC changed its
page structure again and this needs a new anchor).

Anchors, one per noVNC page generation:
- noVNC < 1.5:  <script type="module" crossorigin="anonymous" src="app/ui.js"></script>
- noVNC >= 1.5: the inline <script type="module"> block that starts with
  `import UI from "./app/ui.js";` - our scripts go right after its </script>.
Both bridge and overlay are ES modules importing UI from './ui.js', so any
module-script placement after the DOM works; they are simply kept adjacent to
the UI loader they hook into.
"""
import re
import sys

CLIP_TAG = '<script type="module" crossorigin="anonymous" src="app/devc-clipboard.js"></script>'
OVL_TAG = '<script type="module" crossorigin="anonymous" src="app/devc-overlay.js"></script>'
OLD_ANCHOR = '<script type="module" crossorigin="anonymous" src="app/ui.js"></script>'
NEW_ANCHOR_RE = re.compile(
    r'<script type="module">\s*\n\s*import UI from ["\']\./app/ui\.js["\'];'
)


def find_anchor(html):
    if OLD_ANCHOR in html:
        return OLD_ANCHOR
    match = NEW_ANCHOR_RE.search(html)
    if not match:
        return None
    end = html.find("</script>", match.end())
    if end == -1:
        return None
    return html[match.start():end + len("</script>")]


def inject(html):
    """Return (patched_html, changed)."""
    anchor = find_anchor(html)
    if anchor is None:
        return None, False
    changed = False
    if "app/devc-clipboard.js" not in html:
        html = html.replace(anchor, anchor + "\n    " + CLIP_TAG, 1)
        changed = True
    if "app/devc-overlay.js" not in html:
        base = CLIP_TAG if CLIP_TAG in html else anchor
        html = html.replace(base, base + "\n    " + OVL_TAG, 1)
        changed = True
    return html, changed


def main(argv):
    if len(argv) != 3:
        sys.stderr.write("usage: novnc-inject.py <vnc.html> <out.html>\n")
        return 1
    src, dst = argv[1], argv[2]
    with open(src, "r", encoding="utf-8") as f:
        html = f.read()
    patched, changed = inject(html)
    if patched is None:
        return 2
    if not changed:
        return 3
    with open(dst, "w", encoding="utf-8") as f:
        f.write(patched)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
