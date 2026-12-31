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
        capture_output=True,
        text=True,
        check=True,
    )
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


class GcageCompletionTest(unittest.TestCase):
    def test_top_level_completions(self) -> None:
        items = set(_complete())
        for expected in (
            "panel",
            "up",
            "status",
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
            "help",
        ):
            self.assertIn(expected, items)

    def test_panel_completions(self) -> None:
        items = set(_complete("panel"))
        for expected in ("start", "open", "status", "url", "stop", "--tls", "--json"):
            self.assertIn(expected, items)
        self.assertIn("--no-browser", set(_complete("panel", "start")))
        self.assertEqual(_complete("panel", "status"), ["--json"])

    def test_gflow_completions(self) -> None:
        items = set(_complete("gflow"))
        for expected in ("start", "stop", "status", "login", "logout", "credits", "mcp"):
            self.assertIn(expected, items)

    def test_profile_completions(self) -> None:
        items = set(_complete("profile"))
        for expected in ("show", "list", "view", "apply", "lean"):
            self.assertIn(expected, items)

    def test_egress_completions(self) -> None:
        items = set(_complete("egress"))
        for expected in ("status", "enforce", "audit", "log", "logs", "test"):
            self.assertIn(expected, items)

    def test_vpn_completions(self) -> None:
        items = set(_complete("vpn"))
        for expected in (
            "up",
            "down",
            "switch",
            "status",
            "autostart",
            "killswitch",
            "logs",
            "backup",
            "restore",
        ):
            self.assertIn(expected, items)
        self.assertEqual(set(_complete("vpn", "killswitch")), {"on", "off", "status"})
        self.assertEqual(set(_complete("vpn", "autostart")), {"on", "off"})
        self.assertEqual(
            set(_complete("vpn", "logs")),
            {"list", "tail", "last", "dir", "clean"},
        )

    def test_bash_completion_syntax_and_delegation(self) -> None:
        res = subprocess.run(
            ["bash", "-n", str(BASH_COMPLETION)],
            capture_output=True,
            text=True,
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
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
