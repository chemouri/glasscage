"""Regression tests for installer dependency prompts, CLI status/profile checks, and Camoufox CA policies."""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class InstallerAndCliTests(unittest.TestCase):
    def test_tools_sh_is_bash32_compatible_and_includes_t3_code(self):
        lines = [
            line for line in (ROOT / "scripts" / "_tools.sh").read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("#")
        ]
        code = "\n".join(lines)
        self.assertNotIn("^^}", code)
        self.assertNotIn(",,}", code)
        self.assertIn("t3-code", code)
        res = subprocess.run(
            ["bash", "-c", ". scripts/_tools.sh; tool_env_key t3-code; tool_env_key decepticon"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.stdout.splitlines(), ["INSTALL_T3_CODE", "INSTALL_DECEPTION"])

    def test_install_sh_prompts_missing_deps_and_prints_ordered_next_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            fake_bin = tmp_path / "bin"
            fake_bin.mkdir()
            # Provide git and bash essentials only — no docker, python3, node, npm, devcontainer
            for tool in ("git", "bash", "mkdir", "dirname", "basename", "readlink", "id", "getent", "awk", "ln", "sed", "tr", "cat", "rm", "mktemp", "touch", "grep", "uname", "ls"):
                src = shutil.which(tool)
                if src:
                    os.symlink(src, fake_bin / tool)

            # Clone into a scratch repo with an explicit `main` branch at HEAD so
            # this test works even when ROOT is a detached tag checkout (GC-07).
            src_repo = tmp_path / "src-repo"
            subprocess.run(
                ["git", "clone", "--no-checkout", str(ROOT), str(src_repo)],
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                ["git", "-C", str(src_repo), "checkout", "-B", "main"],
                check=True,
                capture_output=True,
                text=True,
            )
            # Sync working-tree installer/CLI scripts into the scratch repo so
            # pre-commit test runs exercise uncommitted edits too.
            for rel in ("install.sh", "scripts/gcage"):
                shutil.copy2(ROOT / rel, src_repo / rel)
            status = subprocess.check_output(
                ["git", "-C", str(src_repo), "status", "--porcelain"],
                text=True,
            ).strip()
            if status:
                subprocess.run(
                    [
                        "git", "-C", str(src_repo),
                        "-c", "user.name=test", "-c", "user.email=test@example.com",
                        "commit", "-am", "sync working tree for test",
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )

            env = {
                "HOME": str(home),
                "PATH": str(fake_bin),
                "TERM": "dumb",
                "GCAGE_BASH_COMPLETION_SYSTEM": str(tmp_path / "no-system-bash-completion"),
            }
            res = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--ref", "main", "--no-deps"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            combined = res.stdout + "\n" + res.stderr
            self.assertIn("Missing dependencies", combined)
            self.assertIn("Docker", combined)
            self.assertIn("Python 3.9+", combined)
            self.assertIn("Node.js 20+ & npm", combined)
            self.assertIn("@devcontainers/cli", combined)
            self.assertIn("Next steps (in order):", res.stdout)
            idx_docker = res.stdout.index("docker info")
            idx_lean = res.stdout.index("gcage profile lean")
            idx_up = res.stdout.index("gcage up")
            idx_panel = res.stdout.rindex("gcage ")
            self.assertLess(idx_docker, idx_lean)
            self.assertLess(idx_lean, idx_up)
            self.assertLess(idx_up, idx_panel)

            # GC-06: ~/.bashrc completion block must guard source with readability check
            # so removing ~/.local/share/glasscage produces zero shell startup errors.
            bashrc = home / ".bashrc"
            self.assertTrue(bashrc.is_file(), "expected ~/.bashrc completion fallback to be written")
            bashrc_text = bashrc.read_text(encoding="utf-8")
            installed_dir = home / ".local" / "share" / "glasscage"
            comp_path = installed_dir / "scripts" / "gcage-completion.bash"
            self.assertIn("# >>> gcage completion >>>", bashrc_text)
            self.assertIn(f'[[ -r "{comp_path}" ]] && source "{comp_path}"', bashrc_text)
            shutil.rmtree(installed_dir)
            shell_check = subprocess.run(
                ["bash", "-c", f'source "{bashrc}"'],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(shell_check.returncode, 0, shell_check.stderr)
            self.assertEqual(shell_check.stderr, "")

    def test_gcage_workspace_autodiscovery_and_ordering(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            outside = tmp_path / "outside"
            outside.mkdir()
            # No explicit path: auto-discovers checkout root (GC-01)
            prof = subprocess.run(
                ["bash", str(ROOT / "scripts" / "gcage"), "profile", "show"],
                cwd=outside,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(prof.returncode, 0, prof.stderr)
            self.assertIn("lean:", prof.stdout)
            tools = subprocess.run(
                ["bash", str(ROOT / "scripts" / "gcage"), "tools", "status"],
                cwd=outside,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(tools.returncode, 0, tools.stderr)
            self.assertIn("claude", tools.stdout)
            self.assertNotIn("No .devcontainer/tools.env", tools.stderr)
            # Explicit non-workspace path still fails strictly
            for args in (["status", "."], ["status", str(outside)], ["up", str(outside)]):
                res = subprocess.run(
                    ["bash", str(ROOT / "scripts" / "gcage"), *args],
                    cwd=outside,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res.returncode, 1)
                self.assertIn("No Glasscage workspace", res.stderr)
                self.assertNotIn("Traceback", res.stderr)
            # Orphan gcage script with no checkout checks workspace BEFORE devcontainer CLI (GC-02)
            bare_scripts = tmp_path / "bare" / "scripts"
            bare_scripts.mkdir(parents=True)
            for fn in ("gcage", "_tools.sh", "_brand.sh"):
                shutil.copy2(ROOT / "scripts" / fn, bare_scripts / fn)
            empty_path = tmp_path / "empty_bin"
            empty_path.mkdir()
            for tool in ("bash", "dirname", "basename", "readlink", "id", "getent", "grep", "cat", "sed", "tr", "awk", "pwd", "env"):
                src = shutil.which(tool)
                if src:
                    os.symlink(src, empty_path / tool)
            env = {"HOME": str(outside), "PATH": str(empty_path), "TERM": "dumb"}
            for args in (["status"], ["egress", "status"], ["profile", "lean"], ["up"]):
                res = subprocess.run(
                    ["bash", str(bare_scripts / "gcage"), *args],
                    cwd=outside,
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(res.returncode, 1, args)
                self.assertIn("No Glasscage workspace", res.stderr, args)
                self.assertNotIn("devcontainer CLI not found", res.stderr, args)

    def test_gcage_status_with_stub_docker(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            stub_bin = tmp_path / "bin"
            stub_bin.mkdir()
            docker_stub = stub_bin / "docker"
            docker_stub.write_text(
                "#!/bin/sh\n"
                "case \"$1\" in\n"
                "  info) exit 0 ;;\n"
                "  ps) if [ \"$2\" = \"-q\" ]; then echo 'abc123'; else echo 'glasscage: running (Up 1m)'; fi; exit 0 ;;\n"
                "  *) exit 2 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            docker_stub.chmod(0o755)
            env = dict(os.environ)
            env["PATH"] = f"{stub_bin}:{env.get('PATH', '')}"
            res = subprocess.run(
                ["bash", str(ROOT / "scripts" / "gcage"), "status"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0)
            self.assertIn("glasscage: running", res.stdout)

    def test_install_ps1_checks_wsl_distros_and_ordered_steps(self):
        ps1 = (ROOT / "install.ps1").read_text(encoding="ascii")
        self.assertIn("wsl.exe -l -q", ps1)
        self.assertNotIn("if %ERRORLEVEL%==0 (", ps1)
        self.assertIn("if errorlevel 1 goto :try_git_bash", ps1)
        self.assertIn('if ($gitBash) {\n        $shimLines.Add("if exist', ps1)
        self.assertIn("if not defined GIT_BASH if defined ProgramFiles", ps1)
        self.assertIn("winget install --id Git.Git -e --source winget", ps1)
        self.assertIn("MinGit does not include bash.exe", ps1)
        self.assertIn("auto-detect WSL2 or Git Bash once installed", ps1)
        self.assertIn("Python 3.9+", ps1)
        self.assertIn("Next steps (in order):", ps1)
        next_steps = ps1.split("Next steps (in order):", 1)[1]
        self.assertIn("docker info", next_steps)
        self.assertIn("$($brand.BRAND_CLI) profile lean", next_steps)
        self.assertIn("$($brand.BRAND_CLI) up", next_steps)
        self.assertLess(next_steps.index("profile lean"), next_steps.index("$($brand.BRAND_CLI) up"))

    def test_gcage_tools_enable_disable_is_portable(self):
        gcage_src = (ROOT / "scripts" / "gcage").read_text(encoding="utf-8")
        self.assertNotIn("sed -i", gcage_src)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            ws = tmp_path / "ws"
            (ws / ".devcontainer").mkdir(parents=True)
            (ws / ".devcontainer" / "devcontainer.json").write_text("{}\n", encoding="utf-8")
            tools_env = ws / ".devcontainer" / "tools.env"
            tools_env.write_text("INSTALL_CLAUDE=1\nINSTALL_T3_CODE=1\n", encoding="utf-8")
            dis = subprocess.run(
                ["bash", str(ROOT / "scripts" / "gcage"), "tools", "disable", "t3-code"],
                cwd=ws,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(dis.returncode, 0, dis.stderr)
            self.assertIn("INSTALL_T3_CODE=0", tools_env.read_text(encoding="utf-8"))
            ena = subprocess.run(
                ["bash", str(ROOT / "scripts" / "gcage"), "tools", "enable", "t3-code"],
                cwd=ws,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(ena.returncode, 0, ena.stderr)
            self.assertIn("INSTALL_T3_CODE=1", tools_env.read_text(encoding="utf-8"))

    def test_aistudio_and_geminiweb_sync_loop_writes_camoufox_policies_on_creation(self):
        for script_name, state_env in (
            ("aistudio2api-ctl.sh", "AISTUDIO2API_STATE_DIR"),
            ("geminiweb-ctl.sh", "GEMINIWEB_STATE_DIR"),
        ):
            with self.subTest(script=script_name), tempfile.TemporaryDirectory() as tmp:
                tmp_path = pathlib.Path(tmp)
                state = tmp_path / "state"
                runtime = state / "runtime"
                runtime.mkdir(parents=True)
                env = dict(os.environ)
                env[state_env] = str(state)
                env["AISTUDIO2API_LOG_DIR" if "aistudio" in script_name else "GEMINIWEB_LOG_DIR"] = str(tmp_path / "logs")
                env["AISTUDIO2API_SCRATCH_DIR" if "aistudio" in script_name else "GEMINIWEB_SCRATCH_DIR"] = str(tmp_path / "scratch")
                env["AISTUDIO2API_SYNC_INTERVAL" if "aistudio" in script_name else "GEMINIWEB_SYNC_INTERVAL"] = "10"
                env["AISTUDIO2API_HEAL" if "aistudio" in script_name else "GEMINIWEB_HEAL"] = "0"

                proc = subprocess.Popen(
                    ["bash", str(ROOT / "scripts" / script_name), "__sync-loop"],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                try:
                    time.sleep(0.5)
                    camoufox_dir = runtime / "camoufox"
                    camoufox_dir.mkdir()
                    pfile = camoufox_dir / "distribution" / "policies.json"
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline and not pfile.is_file():
                        time.sleep(0.05)
                    self.assertTrue(pfile.is_file(), f"{script_name} did not create {pfile}")
                    data = json.loads(pfile.read_text(encoding="utf-8"))
                    certs = data["policies"]["Certificates"]["Install"]
                    self.assertTrue(any("glassgate" in c for c in certs))
                    self.assertTrue(data["policies"]["Certificates"]["ImportEnterpriseRoots"])
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
