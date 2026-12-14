"""Regression tests for the noVNC web-asset wiring.

The clipboard bridge (app/devc-clipboard.js) and the control pill
(app/devc-overlay.js - "In control"/"View only") are injected into the stock
noVNC vnc.html by virtual-desktop/bin/novnc-inject.py. noVNC 1.5.0 changed the
page structure (script tag -> inline import module), which silently broke the
old needle: the pill and clipboard sync stopped loading after an image
rebuild. These tests pin the injector against both page generations, and pin
the single-seam rule: the interactive view-only control is the in-page pill,
not a second URL variant.
"""

import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
INJECTOR = ROOT / "virtual-desktop" / "bin" / "novnc-inject.py"
CLIP = "app/devc-clipboard.js"
OVL = "app/devc-overlay.js"

OLD_FORMAT = """<!DOCTYPE html>
<html>
  <head>
    <script type="module" crossorigin="anonymous" src="app/error-handler.js"></script>
    <script type="module" crossorigin="anonymous" src="app/ui.js"></script>
  </head>
  <body></body>
</html>
"""

# noVNC >= 1.5.0 loads UI from an inline ES module, not a script tag.
NEW_FORMAT = """<!DOCTYPE html>
<html>
  <head>
    <script type="module" crossorigin="anonymous" src="app/error-handler.js"></script>

    <script type="module">
        import UI from "./app/ui.js";
        import * as Log from './core/util/logging.js';

        let defaults = {};
        UI.start({ settings: defaults });
    </script>
  </head>
  <body></body>
</html>
"""


def run_injector(fixture_text):
    with tempfile.TemporaryDirectory() as tmp:
        src = pathlib.Path(tmp) / "vnc.html"
        dst = pathlib.Path(tmp) / "out.html"
        src.write_text(fixture_text)
        result = subprocess.run(
            ["python3", str(INJECTOR), str(src), str(dst)],
            capture_output=True, text=True,
        )
        return result, (dst.read_text() if dst.exists() else None)


class NovncInjectTests(unittest.TestCase):
    def test_injects_old_script_tag_format(self):
        result, out = run_injector(OLD_FORMAT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'src="{CLIP}"', out)
        self.assertIn(f'src="{OVL}"', out)
        self.assertLess(out.index('src="app/ui.js"'), out.index(f'src="{CLIP}"'))
        self.assertLess(out.index(f'src="{CLIP}"'), out.index(f'src="{OVL}"'))

    def test_injects_new_inline_module_format(self):
        result, out = run_injector(NEW_FORMAT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'src="{CLIP}"', out)
        self.assertIn(f'src="{OVL}"', out)
        # Both land after the inline module block that imports UI.
        module_end = out.index("</script>", out.index('import UI from "./app/ui.js";'))
        self.assertGreater(out.index(f'src="{CLIP}"'), module_end)

    def test_idempotent_second_run_is_a_no_op(self):
        first, out = run_injector(NEW_FORMAT)
        self.assertEqual(first.returncode, 0)
        second, out2 = run_injector(out)
        self.assertEqual(second.returncode, 3)
        self.assertIsNone(out2)
        self.assertEqual(out.count(f'src="{CLIP}"'), 1)
        self.assertEqual(out.count(f'src="{OVL}"'), 1)

    def test_unknown_page_structure_is_reported_not_crash(self):
        result, _ = run_injector("<html><body>nothing here</body></html>")
        self.assertEqual(result.returncode, 2)


class DesktopSeamTests(unittest.TestCase):
    def test_panel_has_single_desktop_seam(self):
        """View-only is the in-page control pill, not a second panel URL."""
        app_js = (ROOT / "control-panel" / "assets" / "app.js").read_text()
        self.assertNotIn("view_only", app_js)
        self.assertNotIn("View-Only", app_js)
        self.assertIn("Open Desktop", app_js)

    def test_overlay_ships_the_control_pill(self):
        overlay = (ROOT / "virtual-desktop" / "web" / "desktop-overlay.js").read_text()
        self.assertIn("devc_vd_ctrl", overlay)
        self.assertIn("viewOnly", overlay)
        # The view-only flip must go through noVNC's settings write path
        # (checkbox change -> saveSetting -> updateViewOnly); a bare
        # rfb.viewOnly flip is reset by the next updateViewOnly() call.
        self.assertIn("checkbox.dispatchEvent(new Event('change'))", overlay)
        self.assertNotIn("UI.updateViewOnly()", overlay)
        bridge = (ROOT / "virtual-desktop" / "web" / "clipboard-bridge.js").read_text()
        self.assertIn("viewOnly", bridge)

    def test_standalone_dockerfile_uses_shared_injector(self):
        dockerfile = (ROOT / "virtual-desktop" / "Dockerfile").read_text()
        self.assertIn("/opt/virtual-desktop/bin/novnc-inject.py", dockerfile)
        self.assertNotIn('needle = \'<script type="module"', dockerfile)

    def test_desktop_ctl_never_prints_unauthenticated_vnc_html(self):
        ctl = (ROOT / "scripts" / "desktop-ctl.sh").read_text()
        self.assertNotIn("/vnc.html", ctl)
        self.assertIn("display url", ctl)


if __name__ == "__main__":
    unittest.main()
