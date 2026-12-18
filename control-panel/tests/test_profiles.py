import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from backend.profiles import load_profiles, tool_names
from backend.collectors import TOOL_IDS, integration_profiles
from backend.actions import ActionDispatcher, ActionError


class ProfileTests(unittest.TestCase):
    def test_many_profiles_inheritance_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            folder = root / '.devcontainer/profiles'
            folder.mkdir(parents=True)
            (folder / 'base.json').write_text(json.dumps({'include': ['claude']}))
            for i in range(25):
                (folder / f'custom-{i}.json').write_text(json.dumps({'extends': 'base', 'include': ['qoder-cli']}))
            profiles = load_profiles(root, ['claude', 'qoder-cli', 'sentinel'])
            self.assertEqual(len(profiles), 26)
            self.assertEqual(profiles['custom-24']['tools'], ['claude', 'qoder-cli'])
            (folder / 'bad.json').write_text(json.dumps({'include': ['unknown-tool']}))
            with self.assertRaises(ValueError): load_profiles(root, ['claude'])

    def test_cycle_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp) / '.devcontainer/profiles'
            folder.mkdir(parents=True)
            (folder / 'a.json').write_text('{"extends":"b"}')
            (folder / 'b.json').write_text('{"extends":"a"}')
            with self.assertRaises(ValueError): load_profiles(pathlib.Path(tmp), ['claude'])

    def test_cli_preview_and_apply_are_separate(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / 'scripts').mkdir()
            (root / 'scripts/_tools.sh').write_text('TOOL_NAMES=(claude qoder-cli)\n')
            folder = root / '.devcontainer/profiles'
            folder.mkdir(parents=True)
            (folder / 'lean.json').write_text('{"include":["claude"]}')
            switches = root / '.devcontainer/tools.env'
            switches.write_text('INSTALL_CLAUDE=0\nINSTALL_QODER_CLI=1\n')
            before = switches.read_bytes()
            script = pathlib.Path(__file__).resolve().parents[1] / 'backend/profiles.py'
            subprocess.run([sys.executable, str(script), str(root), 'view', 'lean'], check=True, capture_output=True)
            self.assertEqual(switches.read_bytes(), before)
            subprocess.run([sys.executable, str(script), str(root), 'apply', 'lean'], check=True, capture_output=True)
            self.assertEqual(switches.read_text(), 'INSTALL_CLAUDE=1\nINSTALL_QODER_CLI=0\n')

    def test_lean_works_when_unrelated_profile_has_bad_tool(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / 'scripts').mkdir()
            (root / 'scripts/_tools.sh').write_text('TOOL_NAMES=(claude cliproxy)\n')
            folder = root / '.devcontainer/profiles'
            folder.mkdir(parents=True)
            (folder / 'lean.json').write_text('{"include":["claude","cliproxy"]}')
            (folder / 'other.json').write_text('{"include":["unregistered"]}')
            switches = root / '.devcontainer/tools.env'
            switches.write_text('INSTALL_CLAUDE=0\nINSTALL_CLIPROXY=1\nINSTALL_UNREGISTERED=1\n')
            script = pathlib.Path(__file__).resolve().parents[1] / 'backend/profiles.py'
            result = subprocess.run([sys.executable, str(script), str(root), 'lean'], check=True, capture_output=True)
            self.assertIn(b'Applied lean', result.stdout)
            self.assertEqual(switches.read_text(), 'INSTALL_CLAUDE=1\nINSTALL_CLIPROXY=1\nINSTALL_UNREGISTERED=0\n')

    def test_repo_tools_and_profiles_stay_in_sync(self):
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        sh_tools = tool_names(repo_root)
        self.assertEqual(sh_tools, list(TOOL_IDS))
        profiles = load_profiles(repo_root, sh_tools)
        for preset in ('lean', 'default', 'coder', 'security', 'full'):
            self.assertIn(preset, profiles)

    def test_apply_requires_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            action = ActionDispatcher(pathlib.Path(tmp), Mock(), Mock())
            with self.assertRaises(ActionError) as exc:
                action.apply_profile({'preset': 'lean'})
            self.assertEqual(exc.exception.status, 400)


class IntegrationProfileTests(unittest.TestCase):
    """The panel dropdown is derived from the catalog, so it must cover it."""

    def test_profiles_partition_the_tool_catalog(self):
        profiles = integration_profiles()
        self.assertEqual([p['id'] for p in profiles], ['agents', 'gateways', 'desktop', 'security'])
        offered = [t for p in profiles for t in p['tools']]
        self.assertEqual(sorted(offered), sorted(TOOL_IDS))
        for p in profiles:
            self.assertEqual(p['tool_count'], len(p['tools']))
            self.assertTrue(p['label'])

    def test_every_profile_module_exists(self):
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        for p in integration_profiles():
            self.assertTrue(p['module'].startswith('skills/tool-integration/references/'))
            self.assertTrue((repo_root / p['module']).is_file(), p['module'])
