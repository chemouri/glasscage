"""Offline Qoder seams and privacy-hook regression tests."""
import importlib.util
import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class QoderTests(unittest.TestCase):
    def test_mounts_and_switches(self):
        spec = importlib.util.spec_from_file_location("links", ROOT / "scripts/link-folder.py")
        links = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(links)
        config = (ROOT / ".devcontainer/devcontainer.json").read_text()
        for mount in links.CORE_MOUNTS:
            if "-qoder-" in mount:
                self.assertIn(mount, config)
        for slug in ("qoder-cli", "qoder-ide"):
            key = "INSTALL_" + slug.upper().replace("-", "_")
            self.assertIn(f'"{key}": "${{localEnv:{key}:0}}"', config)
            # User switches are mutable (including while testing locally).
            with tempfile.TemporaryDirectory() as tmp:
                fixture = pathlib.Path(tmp) / 'tools.env'
                fixture.write_text(f'{key}=0\n')
                result = subprocess.run(["bash", "-c", f'. scripts/_tools.sh; tool_enabled {slug} "$1"', '_', str(fixture)], cwd=ROOT)
                self.assertEqual(result.returncode, 1)

    def test_profiles(self):
        import sys
        sys.path.insert(0, str(ROOT / 'control-panel'))
        from backend.profiles import load_profiles
        from backend.collectors import TOOL_IDS
        profiles = load_profiles(ROOT, TOOL_IDS)
        for preset, expected in (("lean", 0), ("default", 0), ("security", 0), ("coder", 1), ("full", 1)):
            self.assertEqual(int('qoder-cli' in profiles[preset]['tools']), expected)
            self.assertEqual(int('qoder-ide' in profiles[preset]['tools']), expected)

    def test_privacy_merge_and_umask(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = r'''
set -eu
APP=qoder-ide
PRUNE_NAMES=()
. scripts/desktop-apps/qoder-ide.conf
DESKTOP_CONFIG_DIR="$1"
mkdir -p "$1/User"
printf '{"editor.fontSize":17}' > "$1/User/settings.json"
before=$(umask)
desktop_seed_qoder_ide
test "$(umask)" = "$before"
test "$(stat -c %a "$1/User/settings.json")" = 600
jq -e '."editor.fontSize" == 17 and ."telemetry.telemetryLevel" == "off" and ."update.mode" == "none"' "$1/User/settings.json"
printf '// JSONC user settings' > "$1/User/settings.json"
desktop_seed_qoder_ide
grep -q JSONC "$1/User/settings.json"
'''
            subprocess.run(["bash", "-c", script, "_", tmp], cwd=ROOT, check=True)

    def test_vendor_binary_and_process_names(self):
        conf = (ROOT / "scripts/desktop-apps/qoder-ide.conf").read_text()
        self.assertIn('DESKTOP_BIN="$DESKTOP_INSTALL_DIR/qoder-ide"', conf)
        self.assertIn('DESKTOP_CDP_PORT="${QODER_IDE_CDP_PORT:-9337}"', conf)
        policy = (ROOT / ".devcontainer/sentinel/egress.yaml").read_text()
        for comm in ('"qodercli"', '"qoder-ide"', '"Qoder"'):
            self.assertIn(comm, policy)
        secrets = (ROOT / "scripts/_secret_paths.sh").read_text()
        self.assertNotIn('"/opt/qoder', secrets)
        self.assertNotIn('/.qoder/extensions/', secrets)


if __name__ == "__main__":
    unittest.main()
