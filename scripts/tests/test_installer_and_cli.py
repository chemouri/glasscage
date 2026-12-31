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
            iso_env = dict(os.environ, XDG_STATE_HOME=str(tmp_path / "xdg-state"))
            prof = subprocess.run(
                ["bash", str(ROOT / "scripts" / "gcage"), "profile", "show"],
                cwd=outside,
                env=iso_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(prof.returncode, 0, prof.stderr)
            self.assertIn("lean:", prof.stdout)
            tools = subprocess.run(
                ["bash", str(ROOT / "scripts" / "gcage"), "tools", "status"],
                cwd=outside,
                env=iso_env,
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
                    env=iso_env,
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
            env["XDG_STATE_HOME"] = str(tmp_path / "xdg-state")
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
            iso_env = dict(os.environ, XDG_STATE_HOME=str(tmp_path / "xdg-state"))
            dis = subprocess.run(
                ["bash", str(ROOT / "scripts" / "gcage"), "tools", "disable", "t3-code"],
                cwd=ws,
                env=iso_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(dis.returncode, 0, dis.stderr)
            self.assertIn("INSTALL_T3_CODE=0", tools_env.read_text(encoding="utf-8"))
            ena = subprocess.run(
                ["bash", str(ROOT / "scripts" / "gcage"), "tools", "enable", "t3-code"],
                cwd=ws,
                env=iso_env,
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
                    self.assertTrue(any("glasstap" in c or "glassgate" in c for c in certs))
                    self.assertTrue(data["policies"]["Certificates"]["ImportEnterpriseRoots"])
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)

    def test_install_sh_and_gcage_update_resolve_latest_stable_release_tag(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            src_repo = tmp_path / "origin-repo"
            src_repo.mkdir()

            def git_src(*args: str) -> str:
                res = subprocess.run(
                    ["git", "-C", str(src_repo), *args],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                return res.stdout.strip()

            git_src("init", "-b", "main")
            git_src("config", "user.name", "test")
            git_src("config", "user.email", "test@example.com")

            # Seed minimal files needed by install.sh and gcage self-install/update
            for rel in (
                "install.sh",
                "scripts/gcage",
                "scripts/_brand.sh",
                "scripts/_tools.sh",
                "scripts/gcage-completion.bash",
                "scripts/gcage-completion.zsh",
                ".devcontainer/brand.env",
            ):
                dst = src_repo / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / rel, dst)

            marker = src_repo / "RELEASE_MARKER.txt"
            marker.write_text("v0.7.3\n", encoding="utf-8")
            git_src("add", "-A")
            git_src("commit", "-m", "v0.7.3")
            git_src("tag", "v0.7.3")

            marker.write_text("v0.7.4\n", encoding="utf-8")
            git_src("commit", "-am", "v0.7.4")
            git_src("tag", "v0.7.4")
            sha_074 = git_src("rev-parse", "HEAD")

            marker.write_text("v0.8.0-rc1\n", encoding="utf-8")
            git_src("commit", "-am", "v0.8.0-rc1")
            git_src("tag", "v0.8.0-rc1")

            marker.write_text("unreleased-main\n", encoding="utf-8")
            git_src("commit", "-am", "unreleased main commit")
            sha_main = git_src("rev-parse", "HEAD")

            env = dict(os.environ)
            env["HOME"] = str(home)
            env["TERM"] = "dumb"
            env["GCAGE_BASH_COMPLETION_SYSTEM"] = str(tmp_path / "no-system-bash-completion")
            env.pop("GLASSCAGE_REF", None)
            env.pop("GLASSCAGE_DIR", None)
            env.pop("GLASSCAGE_REPO", None)

            # 1. Default install.sh resolves latest stable tag v0.7.4 (not v0.8.0-rc1, not main)
            install_dir = tmp_path / "installed"
            res1 = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(install_dir), "--no-deps"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("v0.7.4", res1.stdout)
            self.assertEqual((install_dir / "RELEASE_MARKER.txt").read_text(encoding="utf-8").strip(), "v0.7.4")
            installed_sha = subprocess.check_output(["git", "-C", str(install_dir), "rev-parse", "HEAD"], text=True).strip()
            self.assertEqual(installed_sha, sha_074)

            # 2. Add v0.7.5 to origin and verify gcage update on detached v0.7.4 upgrades cleanly
            marker.write_text("v0.7.5\n", encoding="utf-8")
            git_src("commit", "-am", "v0.7.5")
            git_src("tag", "v0.7.5")
            sha_075 = git_src("rev-parse", "HEAD")

            # Also keep a second detached v0.7.4 clone to test install.sh re-run upgrade separately
            install_dir_rerun = tmp_path / "installed-rerun"
            subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(install_dir_rerun), "--ref", "v0.7.4", "--no-deps"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )

            # 2a. Re-running install.sh upgrades existing detached checkout cleanly to v0.7.5
            res2 = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(install_dir_rerun), "--no-deps"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertEqual((install_dir_rerun / "RELEASE_MARKER.txt").read_text(encoding="utf-8").strip(), "v0.7.5")
            rerun_sha = subprocess.check_output(["git", "-C", str(install_dir_rerun), "rev-parse", "HEAD"], text=True).strip()
            self.assertEqual(rerun_sha, sha_075)

            # 3. Running gcage update inside detached v0.7.4 checkout upgrades cleanly to v0.7.5
            upd1 = subprocess.run(
                ["bash", str(install_dir / "scripts" / "gcage"), "update"],
                cwd=install_dir,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("Updated from v0.7.4 to v0.7.5", upd1.stdout)
            self.assertEqual((install_dir / "RELEASE_MARKER.txt").read_text(encoding="utf-8").strip(), "v0.7.5")

            # Re-running gcage update prints Already up to date
            upd2 = subprocess.run(
                ["bash", str(install_dir / "scripts" / "gcage"), "update"],
                cwd=install_dir,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("Already up to date (v0.7.5)", upd2.stdout)

            # 4. Passing --ref main checks out unreleased main
            marker.write_text("post-075-unreleased\n", encoding="utf-8")
            git_src("commit", "-am", "post-075 unreleased")
            sha_main_latest = git_src("rev-parse", "HEAD")
            self.assertNotEqual(sha_main_latest, sha_main)

            main_dir = tmp_path / "installed-main"
            subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(main_dir), "--ref", "main", "--no-deps"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual((main_dir / "RELEASE_MARKER.txt").read_text(encoding="utf-8").strip(), "post-075-unreleased")
            main_sha = subprocess.check_output(["git", "-C", str(main_dir), "rev-parse", "HEAD"], text=True).strip()
            self.assertEqual(main_sha, sha_main_latest)

    def test_install_sh_supports_commit_sha_and_protects_local_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            src_repo = tmp_path / "origin-repo"
            src_repo.mkdir()

            def git_src(*args: str) -> str:
                res = subprocess.run(
                    ["git", "-C", str(src_repo), *args],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                return res.stdout.strip()

            git_src("init", "-b", "main")
            git_src("config", "user.name", "test")
            git_src("config", "user.email", "test@example.com")
            for rel in (
                "install.sh",
                "scripts/gcage",
                "scripts/_brand.sh",
                "scripts/_tools.sh",
                "scripts/gcage-completion.bash",
                "scripts/gcage-completion.zsh",
                ".devcontainer/brand.env",
            ):
                dst = src_repo / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / rel, dst)
            marker = src_repo / "MARKER.txt"
            marker.write_text("c1\n", encoding="utf-8")
            git_src("add", "-A")
            git_src("commit", "-m", "c1")
            sha1 = git_src("rev-parse", "HEAD")

            marker.write_text("c2\n", encoding="utf-8")
            git_src("commit", "-am", "c2")

            env = dict(os.environ)
            env["HOME"] = str(home)
            env["TERM"] = "dumb"
            env["GCAGE_BASH_COMPLETION_SYSTEM"] = str(tmp_path / "no-comp")

            # 1. Clone directly by commit SHA
            sha_dir = tmp_path / "by-sha"
            res = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(sha_dir), "--ref", sha1, "--no-deps"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual((sha_dir / "MARKER.txt").read_text(encoding="utf-8").strip(), "c1")

            # 2. Dirty checkout is refused without --force
            (sha_dir / "MARKER.txt").write_text("dirty\n", encoding="utf-8")
            dirty = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(sha_dir), "--ref", "main", "--no-deps"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(dirty.returncode, 0)
            self.assertIn("uncommitted local changes", dirty.stderr)

            # 3. Clean local branch with ahead commit is refused without --force, allowed with --force
            branch_dir = tmp_path / "branch-co"
            subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(branch_dir), "--ref", "main", "--no-deps"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            (branch_dir / "LOCAL.txt").write_text("local\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(branch_dir), "config", "user.name", "test"], check=True)
            subprocess.run(["git", "-C", str(branch_dir), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(branch_dir), "add", "LOCAL.txt"], check=True)
            subprocess.run(["git", "-C", str(branch_dir), "commit", "-m", "local commit"], check=True)
            ahead = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(branch_dir), "--ref", "main", "--no-deps"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(ahead.returncode, 0)
            self.assertIn("local commit(s)", ahead.stderr)
            forced = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(branch_dir), "--ref", "main", "--no-deps", "--force"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(forced.returncode, 0, forced.stderr)
            self.assertFalse((branch_dir / "LOCAL.txt").exists())

    def test_install_sh_protects_detached_and_other_branches_and_allows_shallow_ff(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            src_repo = tmp_path / "origin-repo"
            src_repo.mkdir()

            def git_src(*args: str) -> str:
                return subprocess.run(
                    ["git", "-C", str(src_repo), *args],
                    check=True, capture_output=True, text=True,
                ).stdout.strip()

            git_src("init", "-b", "main")
            git_src("config", "user.name", "test")
            git_src("config", "user.email", "test@example.com")
            for rel in (
                "install.sh",
                "scripts/gcage",
                "scripts/_brand.sh",
                "scripts/_tools.sh",
                "scripts/gcage-completion.bash",
                "scripts/gcage-completion.zsh",
                ".devcontainer/brand.env",
            ):
                dst = src_repo / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / rel, dst)
            marker = src_repo / "MARKER.txt"
            marker.write_text("c1\n", encoding="utf-8")
            git_src("add", "-A")
            git_src("commit", "-m", "c1")
            git_src("tag", "v0.1.0")

            env = dict(os.environ)
            env["HOME"] = str(home)
            env["TERM"] = "dumb"
            env["GCAGE_BASH_COMPLETION_SYSTEM"] = str(tmp_path / "no-comp")

            # 1. Shallow clone on main upgrades cleanly when origin/main advances
            co_dir = tmp_path / "co"
            subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(co_dir), "--ref", "main", "--no-deps"],
                env=env, capture_output=True, text=True, check=True,
            )
            marker.write_text("c2\n", encoding="utf-8")
            git_src("commit", "-am", "c2")
            git_src("tag", "v0.2.0")
            upg = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(co_dir), "--ref", "main", "--no-deps"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(upg.returncode, 0, upg.stderr)
            self.assertEqual((co_dir / "MARKER.txt").read_text(encoding="utf-8").strip(), "c2")

            # 2. Local feature branch with commits refuses switching to a tag without --force
            subprocess.run(["git", "-C", str(co_dir), "config", "user.name", "test"], check=True)
            subprocess.run(["git", "-C", str(co_dir), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(co_dir), "checkout", "-q", "-b", "my-work"], check=True)
            (co_dir / "WORK.txt").write_text("work\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(co_dir), "add", "WORK.txt"], check=True)
            subprocess.run(["git", "-C", str(co_dir), "commit", "-qm", "local work"], check=True)
            refuse_branch = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(co_dir), "--ref", "v0.2.0", "--no-deps"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(refuse_branch.returncode, 0)
            self.assertIn("local commit(s)", refuse_branch.stderr)

            # 3. Detached HEAD with a local commit refuses switching to main without --force
            subprocess.run(["git", "-C", str(co_dir), "checkout", "-q", "--detach", "HEAD"], check=True)
            refuse_detached = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(co_dir), "--ref", "main", "--no-deps"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(refuse_detached.returncode, 0)
            self.assertIn("detached HEAD", refuse_detached.stderr)

    def test_gcage_self_integrity_manifest_detects_tampering_and_refreshes_on_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            home = tmp_path / "home"
            home.mkdir()
            manifest = tmp_path / "state" / "integrity.sha256"
            src_repo = tmp_path / "origin-repo"
            src_repo.mkdir()

            def git_src(*args: str) -> str:
                return subprocess.run(
                    ["git", "-C", str(src_repo), *args],
                    check=True, capture_output=True, text=True,
                ).stdout.strip()

            git_src("init", "-b", "main")
            git_src("config", "user.name", "test")
            git_src("config", "user.email", "test@example.com")
            for rel in (
                "install.sh",
                "scripts/gcage",
                "scripts/_brand.sh",
                "scripts/_tools.sh",
                "scripts/gcage-completion.bash",
                "scripts/gcage-completion.zsh",
                ".devcontainer/brand.env",
                "control-panel/backend/profiles.py",
            ):
                dst = src_repo / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / rel, dst)
            (src_repo / ".devcontainer" / "profiles").mkdir(parents=True, exist_ok=True)
            (src_repo / ".devcontainer" / "devcontainer.json").write_text("{}\n", encoding="utf-8")
            (src_repo / ".devcontainer" / "profiles" / "lean.json").write_text('{"description":"lean","tools":[]}\n', encoding="utf-8")
            git_src("add", "-A")
            git_src("commit", "-m", "v1.0.0")
            git_src("tag", "v1.0.0")

            env = dict(os.environ)
            env["HOME"] = str(home)
            env["TERM"] = "dumb"
            env["GCAGE_INTEGRITY_MANIFEST"] = str(manifest)
            env["GCAGE_BASH_COMPLETION_SYSTEM"] = str(tmp_path / "no-comp")

            install_dir = tmp_path / "installed"
            subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--repo", str(src_repo), "--dir", str(install_dir), "--no-deps"],
                env=env, capture_output=True, text=True, check=True,
            )
            self.assertTrue(manifest.is_file())
            self.assertEqual(manifest.stat().st_mode & 0o777, 0o600)
            m_text = manifest.read_text(encoding="utf-8")
            self.assertIn(f"# repo_root={install_dir}", m_text)
            self.assertIn(".devcontainer/brand.env", m_text)
            self.assertIn("scripts/gcage-completion.bash", m_text)
            self.assertIn("control-panel/backend/profiles.py", m_text)

            # Clean invocation passes
            ok = subprocess.run(
                ["bash", str(install_dir / "scripts" / "gcage"), "profile", "show"],
                cwd=install_dir, env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)

            # Tampering a script fails closed until GCAGE_ALLOW_DIRTY=1
            tools_sh = install_dir / "scripts" / "_tools.sh"
            orig_tools = tools_sh.read_text(encoding="utf-8")
            tools_sh.write_text(orig_tools + "\n# tampered\n", encoding="utf-8")
            bad = subprocess.run(
                ["bash", str(install_dir / "scripts" / "gcage"), "profile", "show"],
                cwd=install_dir, env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("hash mismatch: scripts/_tools.sh", bad.stderr)
            bypass = subprocess.run(
                ["bash", str(install_dir / "scripts" / "gcage"), "profile", "show"],
                cwd=install_dir, env=dict(env, GCAGE_ALLOW_DIRTY="1"), capture_output=True, text=True, check=False,
            )
            self.assertEqual(bypass.returncode, 0, bypass.stderr)
            tools_sh.write_text(orig_tools, encoding="utf-8")

            # Unlisted script fails closed
            evil = install_dir / "scripts" / "evil.sh"
            evil.write_text("#!/bin/sh\n", encoding="utf-8")
            unlisted = subprocess.run(
                ["bash", str(install_dir / "scripts" / "gcage"), "profile", "show"],
                cwd=install_dir, env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(unlisted.returncode, 0)
            self.assertIn("unlisted or removed script", unlisted.stderr)
            evil.unlink()

            # Updating to v1.0.1 refreshes the manifest automatically
            (src_repo / "scripts" / "_tools.sh").write_text(orig_tools + "\n# v1.0.1\n", encoding="utf-8")
            git_src("commit", "-am", "v1.0.1")
            git_src("tag", "v1.0.1")
            upd = subprocess.run(
                ["bash", str(install_dir / "scripts" / "gcage"), "update"],
                cwd=install_dir, env=env, capture_output=True, text=True, check=True,
            )
            self.assertIn("Updated from v1.0.0 to v1.0.1", upd.stdout)
            after = subprocess.run(
                ["bash", str(install_dir / "scripts" / "gcage"), "profile", "show"],
                cwd=install_dir, env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(after.returncode, 0, after.stderr)

    def test_install_ps1_resolves_latest_stable_release_tag(self):
        ps1 = (ROOT / "install.ps1").read_text(encoding="ascii")
        self.assertIn("$env:GLASSCAGE_REF", ps1)
        self.assertIn('"latest"', ps1)
        self.assertIn("ls-remote --tags --refs --sort=-v:refname", ps1)
        self.assertIn(r"^v\d+\.\d+\.\d+$", ps1)
        self.assertIn("checkout -q --detach", ps1)
        self.assertIn("^[0-9a-fA-F]{7,40}$", ps1)
        self.assertIn("[switch]$Force", ps1)
        self.assertIn("uncommitted local changes", ps1)
        self.assertIn("local commit(s)", ps1)


if __name__ == "__main__":
    unittest.main()
