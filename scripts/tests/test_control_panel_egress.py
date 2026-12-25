"""Regression tests for Control Panel egress summary resilience."""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "control-panel"))

from backend import collectors  # noqa: E402
from backend.collectors import SandboxCollector  # noqa: E402


class ControlPanelEgressResilienceTests(unittest.TestCase):
    def _make_workspace(self, tmp: str) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
        ws = pathlib.Path(tmp)
        policy = ws / "shared" / "egress.yaml"
        policy.parent.mkdir(parents=True, exist_ok=True)
        policy.write_text(
            'enabled: true\nmode: enforce\ndefault_action: deny\nservices:\n  - name: "qoder"\n    allowed_domains:\n      - "download.qoder.com"\n',
            encoding="utf-8",
        )
        viol = ws / "shared" / "logs" / "egress-violations.log"
        viol.parent.mkdir(parents=True, exist_ok=True)
        viol.write_text("2026-12-25T19:00:00Z BLOCK example.org\n", encoding="utf-8")
        return ws, policy, viol

    def test_unreadable_egress_violations_does_not_raise(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws, _, viol = self._make_workspace(tmp)
            os.chmod(viol, 0o000)
            try:
                collector = SandboxCollector(ws)
                with mock.patch.object(collector, "find_container", return_value={"running": False, "id": None}):
                    if os.geteuid() == 0:
                        orig_read_text = pathlib.Path.read_text

                        def _deny_viol(self_path: pathlib.Path, *args, **kwargs):
                            if self_path == viol:
                                raise PermissionError(13, "Permission denied", str(self_path))
                            return orig_read_text(self_path, *args, **kwargs)

                        with mock.patch.object(pathlib.Path, "read_text", _deny_viol):
                            summary = collector.read_egress_summary()
                    else:
                        summary = collector.read_egress_summary()
            finally:
                os.chmod(viol, 0o600)

            self.assertTrue(summary["enabled"])
            self.assertEqual(summary["mode"], "enforce")
            self.assertEqual(summary["default_action"], "deny")
            self.assertEqual(summary["violations_count"], 0)
            self.assertEqual(summary["recent_violations"], [])
            self.assertEqual(len(summary["services"]), 1)
            self.assertEqual(summary["services"][0]["name"], "qoder")

    def test_unreadable_egress_violations_falls_back_to_docker_exec(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws, _, viol = self._make_workspace(tmp)
            os.chmod(viol, 0o000)
            try:
                collector = SandboxCollector(ws)
                fake_log = "2026-12-25T19:00:01Z BLOCK first.test\n2026-12-25T19:00:02Z BLOCK second.test\n"
                with (
                    mock.patch.object(collector, "find_container", return_value={"running": True, "id": "cid123456789"}),
                    mock.patch.object(collectors, "_run", return_value=(0, fake_log, "")) as run_mock,
                ):
                    if os.geteuid() == 0:
                        orig_read_text = pathlib.Path.read_text

                        def _deny_viol(self_path: pathlib.Path, *args, **kwargs):
                            if self_path == viol:
                                raise PermissionError(13, "Permission denied", str(self_path))
                            return orig_read_text(self_path, *args, **kwargs)

                        with mock.patch.object(pathlib.Path, "read_text", _deny_viol):
                            summary = collector.read_egress_summary()
                    else:
                        summary = collector.read_egress_summary()
            finally:
                os.chmod(viol, 0o600)

            run_mock.assert_called_once_with(
                ["docker", "exec", "-u", "0", "cid123456789", "tail", "-n", "250", "/shared/logs/egress-violations.log"],
                timeout=3.0,
            )
            self.assertEqual(summary["violations_count"], 2)
            self.assertEqual(
                summary["recent_violations"],
                ["2026-12-25T19:00:02Z BLOCK second.test", "2026-12-25T19:00:01Z BLOCK first.test"],
            )

    def test_unreadable_egress_violations_docker_exec_failure_non_fatal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws, _, viol = self._make_workspace(tmp)
            os.chmod(viol, 0o000)
            try:
                collector = SandboxCollector(ws)
                with (
                    mock.patch.object(collector, "find_container", return_value={"running": True, "id": "cid123456789"}),
                    mock.patch.object(collectors, "_run", return_value=(1, "", "docker unavailable")),
                ):
                    if os.geteuid() == 0:
                        orig_read_text = pathlib.Path.read_text

                        def _deny_viol(self_path: pathlib.Path, *args, **kwargs):
                            if self_path == viol:
                                raise PermissionError(13, "Permission denied", str(self_path))
                            return orig_read_text(self_path, *args, **kwargs)

                        with mock.patch.object(pathlib.Path, "read_text", _deny_viol):
                            summary = collector.read_egress_summary()
                    else:
                        summary = collector.read_egress_summary()
            finally:
                os.chmod(viol, 0o600)

            self.assertEqual(summary["violations_count"], 0)
            self.assertEqual(summary["recent_violations"], [])

    def test_unreadable_policy_file_does_not_raise(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws, policy, _ = self._make_workspace(tmp)
            os.chmod(policy, 0o000)
            try:
                collector = SandboxCollector(ws)
                if os.geteuid() == 0:
                    orig_read_text = pathlib.Path.read_text

                    def _deny_policy(self_path: pathlib.Path, *args, **kwargs):
                        if self_path == policy:
                            raise PermissionError(13, "Permission denied", str(self_path))
                        return orig_read_text(self_path, *args, **kwargs)

                    with mock.patch.object(pathlib.Path, "read_text", _deny_policy):
                        summary = collector.read_egress_summary()
                else:
                    summary = collector.read_egress_summary()
            finally:
                os.chmod(policy, 0o600)

            self.assertTrue(summary["enabled"])
            self.assertEqual(summary["mode"], "enforce")
            self.assertEqual(summary["default_action"], "allow")
            self.assertEqual(summary["services"], [])
            self.assertEqual(summary["violations_count"], 1)

    def test_egress_domain_verdict_classification(self) -> None:
        from backend.actions import ActionDispatcher, JobManager

        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            collector = SandboxCollector(ws)
            dispatcher = ActionDispatcher(ws, collector, JobManager(ws, lambda *a, **k: None, lambda: None))
            cases = (
                (0, '[egress] ALLOWED: "api.anthropic.com" matches allowed_domains', "allowed"),
                (0, '[egress] Process "claude" does not match any service rules. Default: allow', "allowed"),
                (1, '[egress] BLOCKED: "evil.example" is NOT in allowed_domains', "blocked"),
                (1, '[egress] Process "devin" does not match any service rules. Default: block', "blocked"),
            )
            for rc, output, expected in cases:
                with mock.patch.object(dispatcher, "_run_sync", return_value=(rc, output)):
                    res = dispatcher.test_egress_domain({"domain": "api.anthropic.com", "process": "claude"})
                self.assertEqual(res["verdict"], expected, f"failed for output={output!r}")


if __name__ == "__main__":
    unittest.main()
