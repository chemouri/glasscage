"""Offline T3 Code seam and privacy-hook regression tests."""
import importlib.util
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class T3CodeTests(unittest.TestCase):
    def test_mounts_and_switches(self):
        spec = importlib.util.spec_from_file_location("links", ROOT / "scripts/link-folder.py")
        links = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(links)
        config = (ROOT / ".devcontainer/devcontainer.json").read_text()
        for mount in links.CORE_MOUNTS:
            if "-t3-code-" in mount:
                self.assertIn(mount, config)
        key = "INSTALL_T3_CODE"
        self.assertIn(f'"{key}": "${{localEnv:{key}:0}}"', config)
        # User switches are mutable (including while testing locally).
        with tempfile.TemporaryDirectory() as tmp:
            fixture = pathlib.Path(tmp) / 'tools.env'
            fixture.write_text('INSTALL_T3_CODE=0\n')
            result = subprocess.run(["bash", "-c", f'. scripts/_tools.sh; tool_enabled t3-code "$1"', '_', str(fixture)], cwd=ROOT)
            self.assertEqual(result.returncode, 1)

    def test_profiles(self):
        import sys
        sys.path.insert(0, str(ROOT / 'control-panel'))
        from backend.profiles import load_profiles
        from backend.collectors import TOOL_IDS
        profiles = load_profiles(ROOT, TOOL_IDS)
        for preset, expected in (("lean", 0), ("default", 0), ("security", 0), ("coder", 1), ("full", 1)):
            self.assertEqual(int('t3-code' in profiles[preset]['tools']), expected,
                             f"t3-code membership in profile {preset}")

    def test_conf_contract(self):
        conf = (ROOT / "scripts/desktop-apps/t3-code.conf").read_text()
        self.assertIn('DESKTOP_BIN="$DESKTOP_INSTALL_DIR/t3code"', conf)
        self.assertIn('DESKTOP_CDP_PORT="${T3_CODE_CDP_PORT:-9338}"', conf)
        self.assertIn('DESKTOP_CONFIG_DIR="$HOME/.config/t3code-v2"', conf)
        self.assertIn('DESKTOP_DATA_DIR="$HOME/.t3"', conf)
        self.assertIn('DESKTOP_VERSION_FILE="$DESKTOP_INSTALL_DIR/version.json"', conf)
        # The update seam is checksum-pinned like the image layer.
        self.assertIn('0.1.16:x86_64)', conf)
        self.assertIn('0.1.16:aarch64)', conf)
        policy = (ROOT / ".devcontainer/sentinel/egress.yaml").read_text()
        self.assertIn('"t3code"', policy)

    def test_secret_backup_contract(self):
        """T3 Code credentials must round-trip through the secrets backup."""
        secrets = (ROOT / "scripts/_secret_paths.sh").read_text()
        required = [
            "/home/vscode/.config/t3code-v2/Cookies:t3-code/config/Cookies",
            "/home/vscode/.config/t3code-v2/Local State:t3-code/config/Local State",
            "/home/vscode/.config/t3code-v2/Network/:t3-code/config/Network/",
            "/home/vscode/.config/t3code-v2/Local Storage/:t3-code/config/Local Storage/",
            "/home/vscode/.config/t3code-v2/Session Storage/:t3-code/config/Session Storage/",
            "/home/vscode/.config/t3code-v2/IndexedDB/:t3-code/config/IndexedDB/",
            "/home/vscode/.config/t3code-v2/Preferences:t3-code/config/Preferences",
            # ~/.t3/userdata/ carries secrets/ (ed25519 cloud-link key pair,
            # MCP-OAuth and server signing keys, request salt) and
            # clerk/clerk-tokens.json (the sign-in session).
            "/home/vscode/.t3/userdata/:t3-code/data/userdata/",
            "/home/vscode/.t3/usage-host-id:t3-code/data/usage-host-id",
        ]
        for pair in required:
            self.assertIn(f'"{pair}"', secrets)
        # Executable/derivable/large trees never enter the secrets backup.
        self.assertNotIn('"/opt/t3-code', secrets)
        for forbidden in (".t3/bin/", ".t3/caches/", ".t3/worktrees"):
            self.assertNotIn(f'"/home/vscode/{forbidden}', secrets)
        restore = (ROOT / "scripts/restore-secrets.sh").read_text()
        self.assertIn('"/home/vscode/.config/t3code-v2:/workspace/scripts/t3-code-ctl.sh"', restore)
        self.assertIn('"/home/vscode/.t3:/workspace/scripts/t3-code-ctl.sh"', restore)
        self.assertIn('"t3-code/config/:${REPO_ROOT}/scratchpad/t3-code/backup/config"', restore)
        self.assertIn('"t3-code/data/:${REPO_ROOT}/scratchpad/t3-code/backup/data"', restore)

    def test_backup_secrets_inventory_covers_all_secret_path_prefixes(self):
        """Guard: every secrets/ dir named in _secret_paths.sh is pre-created
        by backup-secrets.sh, so no tool's credentials silently fail to land."""
        import re
        secrets = (ROOT / "scripts/_secret_paths.sh").read_text()
        pairs = re.findall(r'^\s*"([^"]+):([^"]+)"\s*$', secrets, re.M)
        self.assertTrue(pairs, "no SECRET_PATHS entries parsed")
        prefixes = {rel.split("/", 1)[0] for _, rel in pairs}
        backup = (ROOT / "scripts/backup-secrets.sh").read_text()
        inventory = re.search(r'mkdir -p "\$SECRETS_DIR"/\{([^}]+)\}', backup)
        self.assertTrue(inventory, "backup-secrets.sh mkdir inventory not found")
        have = {p.strip() for p in inventory.group(1).split(",")}
        missing = sorted(prefixes - have)
        self.assertEqual(missing, [], "secrets/ dirs missing from backup-secrets.sh inventory")

    def test_seed_makes_state_dirs_without_umask_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = r'''
set -eu
APP=t3-code
PRUNE_NAMES=()
HOME="$1"
export HOME
. scripts/desktop-apps/t3-code.conf
before=$(umask)
desktop_seed_t3_code
test "$(umask)" = "$before"
test -d "$HOME/.config/t3code-v2"
test -d "$HOME/.t3"
'''
            subprocess.run(["bash", "-c", script, "_", tmp], cwd=ROOT, check=True)


if __name__ == "__main__":
    unittest.main()
