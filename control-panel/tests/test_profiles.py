import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from backend.profiles import load_profiles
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

    def test_apply_requires_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            action = ActionDispatcher(pathlib.Path(tmp), Mock(), Mock())
            with self.assertRaises(ActionError) as exc:
                action.apply_profile({'preset': 'lean'})
            self.assertEqual(exc.exception.status, 400)
