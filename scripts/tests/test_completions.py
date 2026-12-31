"""Tests for gcage completion candidates and completion-script syntax."""

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GCAGE = ROOT / "scripts" / "gcage"
BASH_COMPLETION = ROOT / "scripts" / "gcage-completion.bash"
ZSH_COMPLETION = ROOT / "scripts" / "gcage-completion.zsh"


def complete(*words):
    result = subprocess.run(
        ["bash", str(GCAGE), "__complete", *words],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
        timeout=30,
        check=True,
    )
    return result.stdout.splitlines()


class CompletionCandidatesTests(unittest.TestCase):
    def assert_contains(self, candidates, expected):
        missing = [item for item in expected if item not in candidates]
        self.assertEqual(missing, [], f"missing candidates: {missing}")
        self.assertEqual(len(candidates), len(set(candidates)), "duplicate candidates")

    def test_top_level_commands(self):
        self.assert_contains(
            complete(),
            [
                "panel",
                "ui",
                "gflow",
                "profile",
                "egress",
                "vpn",
                "cliproxy",
                "sentinel",
                "link",
                "mount",
                "self-install",
                "help",
            ],
        )

    def test_panel_and_alias_subcommands(self):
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
        self.assert_contains(complete("panel"), expected)
        self.assert_contains(complete("ui"), expected)
        self.assert_contains(
            complete("panel", "start"),
            ["--tls", "--port", "--no-browser", "--detach", "--json"],
        )
        self.assertEqual(complete("panel", "status"), ["--json"])

    def test_gflow_subcommands(self):
        self.assert_contains(
            complete("gflow"),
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

    def test_profile_subcommands_and_presets(self):
        candidates = complete("profile")
        self.assert_contains(candidates, ["show", "list", "view", "apply"])
        profiles = sorted((ROOT / ".devcontainer" / "profiles").glob("*.json"))
        self.assertTrue(profiles, "expected profile preset files")
        for profile in profiles:
            self.assertIn(profile.stem, candidates)

    def test_egress_subcommands(self):
        self.assert_contains(
            complete("egress"),
            ["status", "enforce", "audit", "log", "logs", "test"],
        )

    def test_vpn_subcommands_and_option_values(self):
        self.assert_contains(
            complete("vpn"),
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
        self.assertEqual(complete("vpn", "autostart"), ["on", "off"])
        self.assertEqual(complete("vpn", "killswitch"), ["on", "off", "status"])

    def test_unknown_command_returns_no_candidates(self):
        self.assertEqual(complete("not-a-command"), [])


class CompletionScriptSyntaxTests(unittest.TestCase):
    def test_bash_completion_script_syntax(self):
        subprocess.run(
            ["bash", "-n", str(BASH_COMPLETION)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )

    def test_zsh_completion_script_syntax(self):
        zsh = shutil.which("zsh")
        if zsh is None:
            self.skipTest("zsh is not installed")
        subprocess.run(
            [zsh, "-n", str(ZSH_COMPLETION)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )


if __name__ == "__main__":
    unittest.main()
