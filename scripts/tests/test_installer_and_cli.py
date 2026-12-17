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

            env = {
                "HOME": str(home),
                "PATH": str(fake_bin),
                "TERM": "dumb",
            }
            branch = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"], text=True).strip()
            if branch == "HEAD":
                branch = "main"
            res = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(ROOT), "--ref", branch, "--no-deps"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            combined = res.stdout + "\n" + res.stderr
            self.assertIn("Missing dependencies", combined)
            self.assertIn("Docker", combined)
            self.assertIn("Python 3.10+", combined)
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

    def test_gcage_status_and_profile_from_outside_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            outside = tmp_path / "outside"
            outside.mkdir()
            for args in (["status"], ["profile", "lean"], ["up"]):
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
        ps1 = (ROOT / "install.ps1").read_text(encoding="utf-8")
        self.assertIn("wsl.exe -l -q", ps1)
        self.assertIn("Next steps (in order):", ps1)
        next_steps = ps1.split("Next steps (in order):", 1)[1]
        self.assertIn("docker info", next_steps)
        self.assertIn("$($brand.BRAND_CLI) profile lean", next_steps)
        self.assertIn("$($brand.BRAND_CLI) up", next_steps)
        self.assertLess(next_steps.index("profile lean"), next_steps.index("$($brand.BRAND_CLI) up"))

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
