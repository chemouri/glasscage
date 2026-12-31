"""Unit tests for gcage shell completions (`gcage __complete`)."""
from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GCAGE = ROOT / "scripts" / "gcage"
BASH_COMPLETION = ROOT / "scripts" / "gcage-completion.bash"
ZSH_COMPLETION = ROOT / "scripts" / "gcage-completion.zsh"


def _complete(*words: str) -> list[str]:
    res = subprocess.run(
        ["bash", str(GCAGE), "__complete", *words],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


class GcageCompletionTest(unittest.TestCase):
    def assert_contains_unique(self, candidates: list[str], expected: list[str]) -> None:
        self.assertEqual(len(candidates), len(set(candidates)), "duplicate candidates")
        missing = [item for item in expected if item not in candidates]
        self.assertEqual(missing, [], f"missing candidates: {missing}")

    def test_top_level_completions(self) -> None:
        self.assert_contains_unique(
            _complete(),
            [
                "panel",
                "ui",
                "up",
                "status",
                "doctor",
                "rebuild",
                "down",
                "shell",
                "egress",
                "sentinel",
                "gflow",
                "profile",
                "tools",
                "vpn",
                "desktop",
                "cliproxy",
                "link",
                "mount",
                "self-install",
                "help",
            ],
        )

    def test_panel_and_ui_alias_completions(self) -> None:
        expected = [
            "start",
            "open",
            "status",
            "url",
            "stop",
            "--tls",
            "--port",
            "--no-browser",
            "--detach",
            "--json",
        ]
        self.assert_contains_unique(_complete("panel"), expected)
        self.assert_contains_unique(_complete("ui"), expected)
        self.assert_contains_unique(
            _complete("panel", "start"),
            ["--tls", "--port", "--no-browser", "--detach", "--json"],
        )
        self.assertEqual(_complete("panel", "status"), ["--json"])

    def test_gflow_completions(self) -> None:
        self.assert_contains_unique(
            _complete("gflow"),
            [
                "start",
                "stop",
                "restart",
                "status",
                "url",
                "port",
                "key",
                "apikey",
                "rotate",
                "update",
                "version",
                "backup",
                "restore",
                "logs",
                "home",
                "login",
                "logout",
                "doctor",
                "credits",
                "mcp",
                "cli",
            ],
        )

    def test_profile_completions_include_all_presets(self) -> None:
        candidates = _complete("profile")
        self.assert_contains_unique(candidates, ["show", "list", "view", "apply"])
        profiles = sorted((ROOT / ".devcontainer" / "profiles").glob("*.json"))
        self.assertTrue(profiles, "expected profile preset files")
        for profile in profiles:
            self.assertIn(profile.stem, candidates)

    def test_egress_completions(self) -> None:
        self.assert_contains_unique(
            _complete("egress"),
            ["status", "enforce", "audit", "log", "logs", "test"],
        )

    def test_vpn_completions(self) -> None:
        self.assert_contains_unique(
            _complete("vpn"),
            [
                "up",
                "down",
                "switch",
                "status",
                "list",
                "update",
                "check",
                "logs",
                "autostart",
                "killswitch",
                "ip",
                "backup",
                "restore",
            ],
        )
        self.assertEqual(_complete("vpn", "killswitch"), ["on", "off", "status"])
        self.assertEqual(_complete("vpn", "autostart"), ["on", "off"])
        self.assertEqual(
            set(_complete("vpn", "logs")),
            {"list", "tail", "last", "dir", "clean"},
        )

    def test_unknown_command_returns_no_candidates(self) -> None:
        self.assertEqual(_complete("not-a-command"), [])

    def test_bash_completion_syntax_and_delegation(self) -> None:
        res = subprocess.run(
            ["bash", "-n", str(BASH_COMPLETION)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("__complete", BASH_COMPLETION.read_text(encoding="utf-8"))

    def test_zsh_completion_syntax_and_delegation(self) -> None:
        self.assertIn("__complete", ZSH_COMPLETION.read_text(encoding="utf-8"))
        if not shutil.which("zsh"):
            self.skipTest("zsh not installed")
        res = subprocess.run(
            ["zsh", "-n", str(ZSH_COMPLETION)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
