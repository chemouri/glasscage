"""Unit tests for gcage shell completions (`gcage __complete`)."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GCAGE = ROOT / "scripts" / "gcage"
BASH_COMPLETION = ROOT / "scripts" / "gcage-completion.bash"
ZSH_COMPLETION = ROOT / "scripts" / "gcage-completion.zsh"
FISH_COMPLETION = ROOT / "scripts" / "gcage-completion.fish"
PS1_COMPLETION = ROOT / "scripts" / "gcage-completion.ps1"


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

    def test_status_and_profile_json_completions(self) -> None:
        self.assertEqual(_complete("status"), ["--json"])
        self.assertEqual(_complete("profile", "show"), ["--json"])
        self.assertEqual(_complete("profile", "list"), ["--json"])
        self.assertEqual(_complete("profile", "view"), ["--json"])
        self.assertEqual(_complete("link", "list"), ["--json"])
        self.assertEqual(_complete("forward", "list"), ["--json"])

    def test_powershell_completion_ascii_and_delegation(self) -> None:
        self.assertTrue(PS1_COMPLETION.is_file())
        raw = PS1_COMPLETION.read_bytes()
        non_ascii = [(i, b) for i, b in enumerate(raw) if b > 0x7F]
        self.assertEqual(non_ascii, [], "gcage-completion.ps1 must be strictly ASCII-only")
        ps1_src = raw.decode("ascii")
        self.assertIn("Register-ArgumentCompleter", ps1_src)
        self.assertIn("-Native", ps1_src)
        self.assertIn("-CommandName", ps1_src)
        for alias in ("gcage", "glasscage", "devc"):
            self.assertIn(alias, ps1_src)
        self.assertIn("__complete", ps1_src)
        self.assertIn("CompletionResult", ps1_src)
        if shutil.which("pwsh"):
            res = subprocess.run(
                [
                    "pwsh",
                    "-NoProfile",
                    "-Command",
                    f"$errs = $null; [System.Management.Automation.Language.Parser]::ParseFile('{PS1_COMPLETION}', [ref]$null, [ref]$errs) | Out-Null; if ($errs.Count -gt 0) {{ $errs | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}",
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_fish_completion_delegation_and_self_install(self) -> None:
        self.assertTrue(FISH_COMPLETION.is_file())
        fish_src = FISH_COMPLETION.read_text(encoding="utf-8")
        self.assertIn("__complete", fish_src)
        self.assertIn("complete -c", fish_src)
        if shutil.which("fish"):
            res = subprocess.run(
                ["fish", "--no-execute", str(FISH_COMPLETION)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cfg = home / ".config"
            state = home / ".local" / "state"
            fish_cfg = cfg / "fish"
            fish_cfg.mkdir(parents=True)
            env = dict(
                os.environ,
                HOME=str(home),
                XDG_CONFIG_HOME=str(cfg),
                XDG_STATE_HOME=str(state),
            )
            res = subprocess.run(
                ["bash", str(GCAGE), "self-install"],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            if os.name == "nt":
                self.assertTrue((fish_cfg / "completions" / "gcage.fish").is_file())
                self.assertTrue((fish_cfg / "completions" / "glasscage.fish").is_file())
            else:
                self.assertTrue((fish_cfg / "completions" / "gcage.fish").is_symlink())
                self.assertTrue((fish_cfg / "completions" / "glasscage.fish").is_symlink())

        # When neither fish binary nor ~/.config/fish exists, self-install must not create fish config
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cfg = home / ".config"
            state = home / ".local" / "state"
            cfg.mkdir(parents=True)
            env = dict(
                os.environ,
                HOME=str(home),
                XDG_CONFIG_HOME=str(cfg),
                XDG_STATE_HOME=str(state),
                PATH="/usr/bin:/bin",
            )
            res = subprocess.run(
                ["bash", str(GCAGE), "self-install"],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            if not Path("/usr/bin/fish").exists() and not Path("/bin/fish").exists():
                self.assertFalse((cfg / "fish").exists())

    def test_profile_show_and_view_json_output(self) -> None:
        env = dict(os.environ, GCAGE_ALLOW_DIRTY="1")
        res_text = subprocess.run(
            ["bash", str(GCAGE), "profile", "show"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        self.assertIn("lean:", res_text.stdout)

        res_json = subprocess.run(
            ["bash", str(GCAGE), "profile", "show", "--json"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        payload = json.loads(res_json.stdout)
        self.assertIn("active_profile", payload)
        self.assertIsInstance(payload["tools"], dict)
        self.assertIsInstance(payload["profiles"], list)
        self.assertTrue(any(p["id"] == "lean" for p in payload["profiles"]))

        res_view = subprocess.run(
            ["bash", str(GCAGE), "profile", "view", "lean", "--json"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        view_payload = json.loads(res_view.stdout)
        self.assertEqual(view_payload["id"], "lean")
        self.assertIsInstance(view_payload["included"], list)
        self.assertIsInstance(view_payload["excluded"], list)

    def test_status_json_running_and_stopped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = Path(tmp) / "bin"
            fake_bin.mkdir()
            fake_docker = fake_bin / "docker"
            fake_docker.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"info\" ]; then exit 0; fi\n"
                "if [ \"$1\" = \"ps\" ]; then\n"
                "  if [ \"${FAKE_DOCKER_MODE:-running}\" = \"running\" ]; then\n"
                "    printf '{\"ID\":\"abc123def456\",\"Names\":\"demo_box\",\"State\":\"running\",\"Status\":\"Up 5 minutes\",\"Image\":\"glasscage:test\",\"Ports\":\"127.0.0.1:7900->7900/tcp, 127.0.0.1:8090->8090/tcp\"}\\n'\n"
                "  elif [ \"${FAKE_DOCKER_MODE}\" = \"stopped\" ]; then\n"
                "    printf '{\"ID\":\"abc123def456\",\"Names\":\"demo_box\",\"State\":\"exited\",\"Status\":\"Exited (0) 2 minutes ago\",\"Image\":\"glasscage:test\",\"Ports\":\"\"}\\n'\n"
                "  fi\n"
                "  exit 0\n"
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake_docker.chmod(fake_docker.stat().st_mode | stat.S_IXUSR)
            base_env = dict(
                os.environ,
                PATH=f"{fake_bin}:{os.environ.get('PATH', '')}",
                GCAGE_ALLOW_DIRTY="1",
            )

            res_run = subprocess.run(
                ["bash", str(GCAGE), "status", "--json"],
                cwd=str(ROOT),
                env=dict(base_env, FAKE_DOCKER_MODE="running"),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(res_run.returncode, 0, res_run.stderr)
            d_run = json.loads(res_run.stdout)
            self.assertTrue(d_run["running"])
            self.assertTrue(d_run["found"])
            self.assertEqual(d_run["status"], "running")
            self.assertEqual(d_run["containers"][0]["ports"], ["127.0.0.1:7900->7900/tcp", "127.0.0.1:8090->8090/tcp"])

            res_stop = subprocess.run(
                ["bash", str(GCAGE), "status", "--json"],
                cwd=str(ROOT),
                env=dict(base_env, FAKE_DOCKER_MODE="stopped"),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(res_stop.returncode, 0, res_stop.stderr)
            d_stop = json.loads(res_stop.stdout)
            self.assertFalse(d_stop["running"])
            self.assertTrue(d_stop["found"])
            self.assertEqual(d_stop["status"], "stopped")

            res_none = subprocess.run(
                ["bash", str(GCAGE), "status", "--json"],
                cwd=str(ROOT),
                env=dict(base_env, FAKE_DOCKER_MODE="none"),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(res_none.returncode, 0, res_none.stderr)
            d_none = json.loads(res_none.stdout)
            self.assertFalse(d_none["running"])
            self.assertFalse(d_none["found"])
            self.assertEqual(d_none["status"], "not_found")


if __name__ == "__main__":
    unittest.main()
