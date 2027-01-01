"""Offline UI asset hygiene, modal accessibility, and keyboard shortcut regression tests (#23).

Runs purely with Python stdlib `unittest` (no browser or Node.js required).
"""
from __future__ import annotations

import http.client
import pathlib
import re
import sys
import unittest

PANEL_ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS_DIR = PANEL_ROOT / "assets"
sys.path.insert(0, str(PANEL_ROOT))

from backend.security import COOKIE_NAME, PANEL_CSP  # noqa: E402
from devc_panel import ControlPanelServer  # noqa: E402

REPO_ROOT = PANEL_ROOT.parent


class ControlPanelUiAssetTests(unittest.TestCase):
    def test_offline_asset_hygiene_zero_external_urls(self) -> None:
        html = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
        css = (ASSETS_DIR / "app.css").read_text(encoding="utf-8")
        js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")

        # index.html must not load external scripts, stylesheets, fonts, or images.
        self.assertNotRegex(html, re.compile(r'<script[^>]+src=["\'](?:https?:|//)', re.I))
        self.assertNotRegex(html, re.compile(r'<link[^>]+href=["\'](?:https?:|//)', re.I))
        self.assertNotRegex(html, re.compile(r'<img[^>]+src=["\'](?:https?:|//)', re.I))
        self.assertIn('href="/assets/app.css"', html)
        self.assertIn('src="/assets/app.js"', html)

        # app.css must never import external fonts or stylesheets (no @import url(http...), etc.).
        self.assertNotRegex(css, re.compile(r"@import\s+[^;]*https?:", re.I))
        self.assertNotRegex(css, re.compile(r"url\([\"']?(?:https?:|//)", re.I))

        # app.js must not issue fetch() or inject asset URLs pointing at external origins.
        self.assertNotRegex(js, re.compile(r"""fetch\(\s*['"](?:https?:|//)""", re.I))
        self.assertNotRegex(js, re.compile(r"""<(?:script|link|img)[^>]+(?:src|href)=['"](?:https?:|//)""", re.I))

        # Strict CSP enforces offline-only asset policy.
        self.assertIn("default-src 'none'", PANEL_CSP)
        self.assertIn("script-src 'self'", PANEL_CSP)
        self.assertIn("connect-src 'self'", PANEL_CSP)
        self.assertIn("frame-ancestors 'none'", PANEL_CSP)

    def test_all_modal_kinds_render_accessible_dialog_attributes_and_dismiss(self) -> None:
        js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")
        start = js.index("function renderModal()")
        end = js.index("function renderToasts()", start)
        render_modal_body = js[start:end]

        expected_kinds = ("confirm", "profile", "update", "security", "shortcuts")
        for kind in expected_kinds:
            marker = f"state.modal.kind === '{kind}'"
            self.assertIn(marker, render_modal_body, f"Missing modal branch for kind={kind!r}")
            branch = render_modal_body.split(marker, 1)[1].split("} else if", 1)[0]
            self.assertIn('class="modal"', branch, f"Modal {kind!r} missing .modal container")
            self.assertIn('role="dialog"', branch, f"Modal {kind!r} missing role=\"dialog\"")
            self.assertIn('aria-modal="true"', branch, f"Modal {kind!r} missing aria-modal=\"true\"")
            self.assertIn('id="modal-cancel"', branch, f"Modal {kind!r} missing #modal-cancel button")

        # Shortcuts modal carries explicit aria-labelledby matching heading id.
        self.assertIn('aria-labelledby="shortcuts-modal-title"', render_modal_body)
        self.assertIn('id="shortcuts-modal-title"', render_modal_body)

        # Backdrop click, cancel button, and topbar ? button handlers exist.
        self.assertIn("ev.target.id === 'modal-backdrop'", js)
        self.assertIn("target.id === 'modal-cancel'", js)
        self.assertIn("id=\"shortcuts-btn\"", js)
        self.assertIn("target.id === 'shortcuts-btn'", js)

    def test_keyboard_shortcuts_handler_and_cheatsheet_cover_all_bindings(self) -> None:
        js = (ASSETS_DIR / "app.js").read_text(encoding="utf-8")

        # Navigation keys '1'..'7' in NAV_ITEMS
        nav_block = js.split("const NAV_ITEMS = [", 1)[1].split("];", 1)[0]
        nav_keys = re.findall(r"key:\s*'([1-7])'", nav_block)
        self.assertEqual(nav_keys, ["1", "2", "3", "4", "5", "6", "7"])

        # Keydown handler section
        kd_start = js.index("document.addEventListener('keydown'")
        kd_end = js.index("render();", kd_start)
        kd_body = js[kd_start:kd_end]

        # Must ignore keystrokes inside editable inputs (except Escape)
        self.assertIn("['INPUT', 'TEXTAREA', 'SELECT']", kd_body)
        self.assertIn("isContentEditable", kd_body)
        self.assertIn("ev.metaKey || ev.ctrlKey || ev.altKey", kd_body)

        for expected_snippet in (
            "ev.key === 'Escape'",
            "ev.key === '?'",
            "ev.key === '['",
            "NAV_ITEMS.find((n) => n.key === ev.key)",
            "ev.key === 'r'",
            "ev.key === 'j'",
            "ev.key === 'd'",
        ):
            self.assertIn(expected_snippet, kd_body, f"Missing keydown handler for {expected_snippet}")

        # Cheatsheet modal documents all non-numeric shortcuts as well as 1..7 via navRows
        shortcuts_branch = js.split("state.modal.kind === 'shortcuts'", 1)[1].split("function renderToasts()", 1)[0]
        self.assertIn("${navRows}", shortcuts_branch)
        for key_label in ("r", "j", "d", "[", "?", "Esc"):
            self.assertIn(f'<kbd class="kbd">{key_label}</kbd>', shortcuts_branch)

    def test_real_assets_served_with_csp_and_csrf_token(self) -> None:
        srv = ControlPanelServer(REPO_ROOT, port=0, tls=False, assets_dir=ASSETS_DIR)
        srv.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
            try:
                host_hdr = {"Host": f"127.0.0.1:{srv.port}"}
                conn.request("GET", f"/open?token={srv.secrets.capability_token}", headers=host_hdr)
                open_resp = conn.getresponse()
                open_resp.read()
                self.assertEqual(open_resp.status, 302)
                cookie = open_resp.getheader("Set-Cookie", "").split(";", 1)[0]
                self.assertIn(f"{COOKIE_NAME}=", cookie)

                auth_hdrs = {**host_hdr, "Cookie": cookie}
                for path, ctype in (
                    ("/", "text/html"),
                    ("/assets/app.css", "text/css"),
                    ("/assets/app.js", "application/javascript"),
                    ("/assets/favicon.svg", "image/svg+xml"),
                ):
                    conn.request("GET", path, headers=auth_hdrs)
                    resp = conn.getresponse()
                    body = resp.read()
                    self.assertEqual(resp.status, 200, f"GET {path} failed")
                    self.assertIn(ctype, resp.getheader("Content-Type", ""))
                    self.assertEqual(resp.getheader("Content-Security-Policy"), PANEL_CSP)
                    if path == "/":
                        self.assertIn(srv.secrets.csrf_token.encode("utf-8"), body)
                        self.assertNotIn(b"{{CSRF_TOKEN}}", body)
            finally:
                conn.close()
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
