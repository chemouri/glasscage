import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from backend.actions import ActionDispatcher, ActionError


class ToolUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.collector = Mock()
        self.jobs = Mock()
        self.jobs.list_jobs.return_value = []
        self.jobs.start_job.return_value = {'id': 'test'}
        self.collector.get_tools.return_value = {'tools': [{'id': 'qoder-ide', 'configured': True, 'installed': True}]}
        self.action = ActionDispatcher(pathlib.Path(self.tmp.name), self.collector, self.jobs)

    def tearDown(self): self.tmp.cleanup()

    def test_update_is_fixed_argv_and_confirmed(self):
        result = self.action.update_tool({'tool': 'qoder-ide', 'confirm': True})
        self.assertTrue(result['ok'])
        args = self.jobs.start_job.call_args.args
        self.assertEqual(args[2], [str(pathlib.Path(self.tmp.name).resolve() / 'scripts/gcage'), 'qoder-ide', 'update'])
        self.assertIn('Reinstall reviewed pin', args[1])

    def test_reject_unknown_unconfirmed_missing_disabled_busy(self):
        for body in ({'tool': 'qoder-ide; id', 'confirm': True}, {'tool': 'qoder-ide'}):
            with self.assertRaises(ActionError): self.action.update_tool(body)
        for configured, installed in ((False, True), (True, False), (True, None)):
            self.collector.get_tools.return_value = {'tools': [{'id': 'qoder-ide', 'configured': configured, 'installed': installed}]}
            with self.assertRaises(ActionError): self.action.update_tool({'tool': 'qoder-ide', 'confirm': True})
        self.collector.get_tools.return_value = {'tools': [{'id': 'qoder-ide', 'configured': True, 'installed': True}]}
        self.jobs.list_jobs.return_value = [{'status': 'running'}]
        with self.assertRaises(ActionError): self.action.update_tool({'tool': 'qoder-ide', 'confirm': True})
        self.jobs.start_job.assert_not_called()

    def test_claude_update_uses_vendor_command_and_respects_pin(self):
        self.collector.get_tools.return_value = {'tools': [{'id': 'claude', 'configured': True, 'installed': True}]}
        self.action.update_tool({'tool': 'claude', 'confirm': True})
        self.assertEqual(self.jobs.start_job.call_args.args[2][-3:], ['exec', 'claude', 'update'])
        pin = pathlib.Path(self.tmp.name) / '.devcontainer/claude-version'
        pin.parent.mkdir()
        pin.write_text('2.1.100\n')
        with self.assertRaises(ActionError):
            self.action.update_tool({'tool': 'claude', 'confirm': True})

    def test_missing_desktop_start_is_rejected(self):
        app = pathlib.Path(self.tmp.name) / 'scripts/desktop-apps/qoder-ide.conf'
        app.parent.mkdir(parents=True)
        app.write_text('DESKTOP_DISPLAY_NAME="Qoder"\n')
        self.collector.get_services.return_value = {'desktop_apps': [{'id': 'qoder-ide', 'enabled_in_tools': True, 'installed': False}]}
        with self.assertRaises(ActionError) as error:
            self.action.control_service({'service': 'desktop:qoder-ide', 'action': 'start'})
        self.assertEqual(error.exception.status, 409)
        self.jobs.start_job.assert_not_called()

    def test_rea_update_is_fixed_argv_and_registered(self):
        from backend.versions import RELEASES, PROBE, UI_UPDATE_TOOLS
        self.assertIn('rea', UI_UPDATE_TOOLS)
        self.assertEqual(RELEASES.get('rea'), ('npm', 'rea-agents'))
        self.assertIn("'rea':['rea','--version']", PROBE)
        self.assertIn('/opt/npm-global/lib/node_modules/rea-agents/package.json', PROBE)
        self.collector.get_tools.return_value = {'tools': [{'id': 'rea', 'configured': True, 'installed': True}]}
        res = self.action.update_tool({'tool': 'rea', 'confirm': True})
        self.assertTrue(res['ok'])
        args = self.jobs.start_job.call_args.args
        self.assertEqual(args[2], [str(pathlib.Path(self.tmp.name).resolve() / 'scripts/gcage'), 'rea', 'update'])
        self.assertTrue(args[1].startswith('Update: rea'))
