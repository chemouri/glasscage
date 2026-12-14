import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from backend.versions import newer, panel_version, installed_versions, PROBE
from backend.collectors import SandboxCollector


class VersionTests(unittest.TestCase):
    def test_comparison_is_conservative(self):
        self.assertTrue(newer('1.2.3', 'v1.2.4'))
        self.assertFalse(newer('1.2.3', 'v1.2.3'))
        self.assertFalse(newer(None, '1.3.0'))
        self.assertFalse(newer('1.2.3', '1.3.0-beta'))
        self.assertTrue(newer('1.2', '1.2.1'))

    def test_desktop_versions_never_execute_gui(self):
        for name in ('qoder-ide', 'trae-ide', 'openwork'):
            self.assertNotIn(f"'{name}':['", PROBE)
        self.assertIn('/opt/qoder-ide/resources/app/package.json', PROBE)

    def test_no_container_no_version_probe(self):
        with patch('backend.versions.subprocess.run') as run:
            self.assertEqual(installed_versions(None), {})
            run.assert_not_called()

    def test_normal_tools_view_does_not_contact_upstream(self):
        with tempfile.TemporaryDirectory() as tmp:
            collector = SandboxCollector(pathlib.Path(tmp))
            with patch.object(collector, 'find_container', return_value={'running': False}), patch('backend.collectors.check_releases') as check:
                data = collector.get_tools()
                check.assert_not_called()
                self.assertIn('running_version', data)
                self.assertTrue(all(not t['update_available'] for t in data['tools']))

    def test_manual_check_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            collector = SandboxCollector(pathlib.Path(tmp))
            with patch.object(collector, 'find_container', return_value={'running': False}), patch('backend.collectors.check_releases', return_value={'gcage': {'latest': '99.0.0', 'status': 'checked'}}) as check:
                data = collector.check_updates()
                collector.check_updates()
                self.assertEqual(check.call_count, 1)
                self.assertTrue(data['gcage_update']['update_available'])
