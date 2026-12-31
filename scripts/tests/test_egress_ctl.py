"""Unit tests for scripts/egress-ctl.sh (no Docker or root required)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "egress-ctl.sh"

SAMPLE_POLICY = """\
enabled: true
mode: "audit"
default_action: "allow"
services:
  - name: "aistudio2api"
    enabled: true
    match:
      processes:
        - "aistudio2api"
    allowed_domains:
      - "generativelanguage.googleapis.com"
      - "*.googleapis.com"
      - "allowed.example.com"
    blocked_domains:
      - "blocked.example.com"
      - "*.telemetry.example.com"
  - name: "gflow"
    enabled: false
    match:
      processes:
        - "gflow"
    allowed_domains:
      - "flow.google.com"
    blocked_domains: []
"""


def _run(
    script: Path,
    *args: str,
    policy_file: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHON3"] = sys.executable
    if policy_file is not None:
        env["SENTINEL_EGRESS_CONFIG"] = str(policy_file)
    return subprocess.run(
        ["bash", str(script), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


class EgressCtlCliTest(unittest.TestCase):
    def test_help_flags_exit_zero_and_print_usage(self) -> None:
        for flag in ("help", "-h", "--help"):
            with self.subTest(flag=flag):
                res = _run(SCRIPT, flag)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("Usage: egress-ctl.sh", res.stdout)
                self.assertIn("Commands:", res.stdout)
                self.assertIn("status", res.stdout)
                self.assertIn("enforce", res.stdout)
                self.assertIn("audit", res.stdout)
                self.assertIn("logs", res.stdout)
                self.assertIn("test", res.stdout)

    def test_unknown_command_exits_one(self) -> None:
        res = _run(SCRIPT, "bogus-cmd")
        self.assertEqual(res.returncode, 1)
        self.assertIn("unknown command: bogus-cmd", res.stderr)
        self.assertIn("Usage: egress-ctl.sh", res.stdout)

    def test_test_without_hostname_exits_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            policy = Path(tmp) / "egress.yaml"
            policy.write_text(SAMPLE_POLICY, encoding="utf-8")
            res = _run(SCRIPT, "test", policy_file=policy)
            self.assertEqual(res.returncode, 1)
            self.assertIn("Usage:", res.stderr)


@unittest.skipIf(yaml is None, "PyYAML is not installed")
class EgressCtlPolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.policy = self.tmp / "egress.yaml"
        self.policy.write_text(SAMPLE_POLICY, encoding="utf-8")
        self.fallback = self.tmp / "fallback-egress.yaml"
        self.violations_log = self.tmp / "egress-violations.log"
        self.patched_script = self.tmp / "egress-ctl.sh"
        text = SCRIPT.read_text(encoding="utf-8")
        text = text.replace(
            'FALLBACK_POLICY="/workspace/.devcontainer/sentinel/egress.yaml"',
            f'FALLBACK_POLICY="{self.fallback}"',
        )
        text = text.replace(
            'VIOLATIONS_LOG="/shared/logs/egress-violations.log"',
            f'VIOLATIONS_LOG="{self.violations_log}"',
        )
        self.patched_script.write_text(text, encoding="utf-8")
        shutil.copymode(SCRIPT, self.patched_script)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_status_and_default_command_report_policy_and_services(self) -> None:
        self.violations_log.write_text("line1\nline2\n", encoding="utf-8")
        for args in (("status",), ()):
            with self.subTest(args=args):
                res = _run(self.patched_script, *args, policy_file=self.policy)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn(f"policy file    : {self.policy}", res.stdout)
                self.assertIn("guard enabled  : true", res.stdout)
                self.assertIn("policy mode    : audit", res.stdout)
                self.assertIn("default action : allow", res.stdout)
                self.assertIn("(2 incident(s))", res.stdout)
                self.assertIn("aistudio2api", res.stdout)
                self.assertIn("[enabled] (3 allowed domains, 2 blocked)", res.stdout)
                self.assertIn("gflow", res.stdout)
                self.assertIn("[disabled] (1 allowed domains, 0 blocked)", res.stdout)

    def test_status_missing_policy_without_fallback_exits_one(self) -> None:
        missing = self.tmp / "does-not-exist.yaml"
        res = _run(self.patched_script, "status", policy_file=missing)
        self.assertEqual(res.returncode, 1)
        self.assertIn("no policy file found", res.stderr)

    def test_enforce_and_audit_toggle_policy_mode(self) -> None:
        res_enforce = _run(SCRIPT, "enforce", policy_file=self.policy)
        self.assertEqual(res_enforce.returncode, 0, res_enforce.stderr)
        self.assertIn("switched policy mode to 'enforce'", res_enforce.stdout)
        self.assertIn('mode: "enforce"', self.policy.read_text(encoding="utf-8"))

        res_audit = _run(SCRIPT, "audit", policy_file=self.policy)
        self.assertEqual(res_audit.returncode, 0, res_audit.stderr)
        self.assertIn("switched policy mode to 'audit'", res_audit.stdout)
        self.assertIn('mode: "audit"', self.policy.read_text(encoding="utf-8"))

    def test_policy_domain_matching(self) -> None:
        res = _run(SCRIPT, "test", "allowed.example.com", policy_file=self.policy)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("ALLOWED", res.stdout)

        for host in ("v1.googleapis.com", "googleapis.com"):
            with self.subTest(host=host):
                res = _run(SCRIPT, "test", host, "aistudio2api", policy_file=self.policy)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("ALLOWED", res.stdout)
                self.assertIn("*.googleapis.com", res.stdout)

        for host in ("blocked.example.com", "ping.telemetry.example.com"):
            with self.subTest(host=host):
                res = _run(SCRIPT, "test", host, "aistudio2api", policy_file=self.policy)
                self.assertEqual(res.returncode, 1)
                self.assertIn("BLOCKED", res.stdout)
                self.assertIn("blocked_domains", res.stdout)

        res = _run(SCRIPT, "test", "unlisted.example.org", "aistudio2api", policy_file=self.policy)
        self.assertEqual(res.returncode, 1)
        self.assertIn("NOT in allowed_domains", res.stdout)

        res = _run(SCRIPT, "test", "anywhere.example.org", "unknown-proc", policy_file=self.policy)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Default: allow", res.stdout)

    def test_logs_subcommands(self) -> None:
        res = _run(self.patched_script, "logs", "last", policy_file=self.policy)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("no violations recorded yet", res.stdout)

        self.violations_log.write_text("2026-01-01 BLOCKED bad.test\n", encoding="utf-8")
        for alias in ("log", "logs"):
            for sub in ("last", "dump"):
                with self.subTest(alias=alias, sub=sub):
                    res = _run(self.patched_script, alias, sub, policy_file=self.policy)
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertIn("BLOCKED bad.test", res.stdout)

        res_bad = _run(self.patched_script, "logs", "bogus", policy_file=self.policy)
        self.assertEqual(res_bad.returncode, 1)
        self.assertIn("unknown logs subcommand: bogus", res_bad.stderr)

        res_clean = _run(self.patched_script, "logs", "clean", policy_file=self.policy)
        self.assertEqual(res_clean.returncode, 0, res_clean.stderr)
        self.assertFalse(self.violations_log.exists())
        self.assertIn("cleared", res_clean.stdout)

    def test_test_command_does_not_execute_injected_quotes(self) -> None:
        marker = self.tmp / "injected.txt"
        payload = f"x' + str(open({str(marker)!r}, 'w').write('boom')) + '"
        res = _run(SCRIPT, "test", payload, payload, policy_file=self.policy)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(marker.exists(), "Python code injection executed!")
        self.assertIn("does not match any service rules", res.stdout)

    def test_unmatched_process_exits_one_when_default_action_is_block(self) -> None:
        block_policy = self.tmp / "block.yaml"
        block_policy.write_text(
            SAMPLE_POLICY.replace('default_action: "allow"', 'default_action: "block"'),
            encoding="utf-8",
        )
        res = _run(SCRIPT, "test", "example.org", "unknown-proc", policy_file=block_policy)
        self.assertEqual(res.returncode, 1)
        self.assertIn("Default: block", res.stdout)

    def test_enforce_handles_single_quoted_mode_without_gnu_sed(self) -> None:
        sq_policy = self.tmp / "sq.yaml"
        sq_policy.write_text(
            SAMPLE_POLICY.replace('mode: "audit"', "mode: 'audit'"),
            encoding="utf-8",
        )
        res = _run(SCRIPT, "enforce", policy_file=sq_policy)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn('mode: "enforce"', sq_policy.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
