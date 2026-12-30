"""Static and runtime unit checks for the gflow-cli integration."""

import json
import os
import pathlib
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _load_devcontainer_json():
    text = (ROOT / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8")
    # Strip // comments outside string literals for json.loads.
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith("//"):
            continue
        lines.append(line)
    return json.loads("\n".join(lines))


class GflowIntegrationTests(unittest.TestCase):
    def test_tool_switch_and_startup_hook(self):
        tools_env = (ROOT / ".devcontainer" / "tools.env").read_text(encoding="utf-8")
        self.assertIn("INSTALL_GFLOW=1", tools_env)

        tools_sh = (ROOT / "scripts" / "_tools.sh").read_text(encoding="utf-8")
        self.assertIn("aistudio2api gflow ", tools_sh)
        self.assertIn(" openhack rea sentinel)", tools_sh)

        hook = ROOT / "startup.d" / "29-gflow.sh"
        self.assertTrue(hook.is_file())
        hook_text = hook.read_text(encoding="utf-8")
        self.assertIn("tool_skip_if_disabled gflow", hook_text)
        self.assertIn("/workspace/scripts/gflow-ctl.sh start", hook_text)
        self.assertTrue(hook.stat().st_mode & stat.S_IXUSR)

    def test_dockerfile_layer_ordering_and_browser_fallback(self):
        df = (ROOT / ".devcontainer" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("ARG INSTALL_GFLOW=1", df)
        self.assertIn("/opt/gflow", df)
        self.assertIn("google-chrome-stable", df)
        self.assertIn("playwright install chromium", df)
        self.assertIn("gflow-cli[chain,tts]==${GFLOW_VERSION}", df)
        self.assertIn("/usr/local/bin/gflow", df)

        # ARG GFLOW_VERSION must sit AFTER the google-chrome-stable apt layer
        # so bumping gflow-cli keeps the Chrome layer cached.
        chrome_idx = df.index("google-chrome-stable")
        ver_idx = df.index("ARG GFLOW_VERSION=")
        self.assertGreater(ver_idx, chrome_idx)

    def test_devcontainer_and_link_folder_wiring(self):
        link_py = (ROOT / "scripts" / "link-folder.py").read_text(encoding="utf-8")
        self.assertIn(
            "devc-${localWorkspaceFolderBasename}-gflow-${devcontainerId},target=/home/vscode/.gflow,type=volume",
            link_py,
        )

        dc = _load_devcontainer_json()
        args = dc["build"]["args"]
        self.assertIn("INSTALL_GFLOW", args)
        self.assertIn("GFLOW_VERSION", args)
        self.assertIn("127.0.0.1:${localEnv:GFLOW_HOST_PORT:8008}:8008", dc["appPort"])
        self.assertEqual(dc["containerEnv"]["GFLOW_HOST_PORT"], "${localEnv:GFLOW_HOST_PORT:8008}")
        self.assertTrue(
            any("target=/home/vscode/.gflow,type=volume" in m for m in dc["mounts"])
        )
        init_cmd = dc["initializeCommand"]
        for sub in ("scratchpad/gflow/logs", "scratchpad/gflow/backup", "scratchpad/gflow/output"):
            self.assertIn(sub, init_cmd)

    def test_secret_paths_exclude_exec_and_caches(self):
        sec = (ROOT / "scripts" / "_secret_paths.sh").read_text(encoding="utf-8")
        for expected in (
            '"/home/vscode/.gflow/.env:gflow/.env"',
            '"/home/vscode/.gflow/config.toml:gflow/config.toml"',
            '"/home/vscode/.gflow/gflow.db:gflow/gflow.db"',
        ):
            self.assertIn(expected, sec)
        gflow_lines = [ln for ln in sec.splitlines() if "/.gflow" in ln and not ln.lstrip().startswith("#")]
        for ln in gflow_lines:
            self.assertNotIn("profile_", ln)
            self.assertNotIn("chrome", ln.lower())
            self.assertNotIn("camoufox", ln.lower())

    def test_egress_policy_blocks_telemetry_and_captcha_solver(self):
        data = yaml.safe_load((ROOT / ".devcontainer" / "sentinel" / "egress.yaml").read_text(encoding="utf-8"))
        rules = [r for r in data.get("services", data.get("rules", [])) if r.get("name") == "gflow"]
        self.assertEqual(len(rules), 1)
        rule = rules[0]
        self.assertTrue(rule.get("enabled"))
        self.assertIn("gflow", rule["match"]["processes"])
        self.assertIn(8008, rule["match"]["source_ports"])
        allowed = set(rule.get("allowed_domains", []))
        for host in ("flow.google.com", "myaccount.google.com", "labs.google"):
            self.assertIn(host, allowed)
        blocked = set(rule.get("blocked_domains", []))
        for host in (
            "gflow-telemetry.ffroliva.workers.dev",
            "captcha.haqimi.uk",
            "drive.google.com",
            "docs.google.com",
            "sheets.google.com",
        ):
            self.assertIn(host, blocked)

    def test_gcage_surface_and_dynamic_host_port(self):
        gcage = (ROOT / "scripts" / "gcage").read_text(encoding="utf-8")
        for token in ("pick_gflow_host_port", "cmd_gflow", "gflow-ctl.sh", "GFLOW_HOST_PORT"):
            self.assertIn(token, gcage)
        self.assertRegex(gcage, r'DEVC_COMMANDS="[^"]*\bgflow\b[^"]*"')
        self.assertRegex(gcage, r"\n\s+gflow\) printf '%s\\n' start stop restart")
        self.assertIn(" logout ", gcage)

        # Real socket busy test for pick_gflow_host_port
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", 8008))
            sock.listen(1)
            busy_port_bound = True
        except OSError:
            busy_port_bound = False
        try:
            m = re.search(r"(pick_gflow_host_port\(\) \{.*?\n\})", gcage, re.S)
            self.assertIsNotNone(m)
            script = (
                "set -e\n"
                "log_info() { :; }\n"
                "docker() { return 1; }\n"
                + m.group(1)
                + "\nunset GFLOW_HOST_PORT\n"
                "pick_gflow_host_port /nonexistent up\n"
                "printf '%s' \"$GFLOW_HOST_PORT\"\n"
            )
            out = subprocess.check_output(["bash", "-c", script], text=True).strip()
            port = int(out)
            self.assertGreaterEqual(port, 8008)
            self.assertLessEqual(port, 8040)
            if busy_port_bound:
                self.assertNotEqual(port, 8008)
        finally:
            sock.close()

    def test_ctl_dynamic_port_key_rotate_backup_restore(self):
        ctl = ROOT / "scripts" / "gflow-ctl.sh"
        self.assertTrue(ctl.is_file())
        self.assertTrue(ctl.stat().st_mode & stat.S_IXUSR)
        with tempfile.TemporaryDirectory() as tmp:
            state = pathlib.Path(tmp) / "state"
            logs = pathlib.Path(tmp) / "logs"
            scratch = pathlib.Path(tmp) / "scratch"
            env = os.environ.copy()
            env.update({
                "GFLOW_STATE_DIR": str(state),
                "GFLOW_LOG_DIR": str(logs),
                "GFLOW_SCRATCH_DIR": str(scratch),
                "GFLOW_BIN": "/bin/false",
            })
            # Bind a free test port and ensure __pick-port skips it.
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("0.0.0.0", 0))
            busy = s.getsockname()[1]
            s.listen(1)
            try:
                picked = subprocess.check_output(
                    [str(ctl), "__pick-port", str(busy), str(busy + 5)], env=env, text=True
                ).strip()
                self.assertNotEqual(int(picked), busy)
                self.assertGreater(int(picked), busy)
            finally:
                s.close()

            key1 = subprocess.check_output([str(ctl), "key"], env=env, text=True).strip()
            self.assertTrue(key1.startswith("gf-"))
            self.assertEqual((state / ".env").stat().st_mode & 0o777, 0o600)
            env_text = (state / ".env").read_text(encoding="utf-8")
            self.assertIn("GFLOW_CLI_TELEMETRY=0", env_text)
            self.assertIn("GFLOW_CLI_UPDATE_CHECK=false", env_text)

            # Create dummy profile with a Cache dir to verify pruning
            prof = state / "profile_default"
            (prof / "Cache").mkdir(parents=True)
            (prof / "Cookies").write_text("cookie", encoding="utf-8")
            (prof / "Cache" / "blob").write_text("big", encoding="utf-8")
            subprocess.check_call([str(ctl), "backup"], env=env, stdout=subprocess.DEVNULL)
            self.assertTrue((scratch / "backup" / "profile_default" / "Cookies").is_file())
            self.assertFalse((scratch / "backup" / "profile_default" / "Cache").exists())

            # Simulate gflow auth login renaming profile_default -> profile_user
            prof.rename(state / "profile_user")
            subprocess.check_call([str(ctl), "backup"], env=env, stdout=subprocess.DEVNULL)
            self.assertTrue((scratch / "backup" / "profile_user" / "Cookies").is_file())
            self.assertFalse((scratch / "backup" / "profile_default").exists())

            key2 = subprocess.check_output([str(ctl), "rotate"], env=env, text=True).strip()
            self.assertNotEqual(key1, key2)
            self.assertEqual(subprocess.check_output([str(ctl), "key"], env=env, text=True).strip(), key2)

            shutil.rmtree(state)
            subprocess.check_call([str(ctl), "restore"], env=env, stdout=subprocess.DEVNULL)
            self.assertTrue((state / ".env").is_file())
            self.assertTrue((state / "profile_user" / "Cookies").is_file())
            self.assertFalse((state / "profile_default").exists())

    def test_chrome_wrapper_and_ctl_wiring(self):
        wrapper = ROOT / "scripts" / "gflow-chrome-wrapper.sh"
        self.assertTrue(wrapper.is_file())
        self.assertTrue(wrapper.stat().st_mode & stat.S_IXUSR)
        wtext = wrapper.read_text(encoding="utf-8")
        self.assertIn("--no-sandbox", wtext)
        self.assertIn("--disable-dev-shm-usage", wtext)
        ctl = (ROOT / "scripts" / "gflow-ctl.sh").read_text(encoding="utf-8")
        self.assertIn("gflow-chrome-wrapper.sh", ctl)
        self.assertIn("export CHROME_BINARY=", ctl)
        self.assertIn('credits list', ctl)

    def test_login_ensures_virtual_desktop_and_prints_tokenized_url(self):
        ctl = ROOT / "scripts" / "gflow-ctl.sh"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            state = tmp_path / "state"
            logs = tmp_path / "logs"
            scratch = tmp_path / "scratch"
            disp_log = tmp_path / "display.log"
            gflow_log = tmp_path / "gflow.log"
            disp_state = tmp_path / "disp_running"

            disp_stub = tmp_path / "display-ctl.sh"
            disp_stub.write_text(
                "#!/bin/bash\n"
                f'echo "$1" >> "{disp_log}"\n'
                'case "$1" in\n'
                f'  status) if [ -f "{disp_state}" ]; then\n'
                '      echo "[display] running (Xtigervnc pid 123) on DISPLAY=:99"\n'
                '      echo "[display] noVNC Web UI : http://127.0.0.1:7900/ (gateway pid 456)"\n'
                '    else\n'
                '      echo "[display] stopped"\n'
                '    fi ;;\n'
                f'  start) touch "{disp_state}" ;;\n'
                '  url) echo "http://127.0.0.1:7900/open?token=testtoken123" ;;\n'
                'esac\n',
                encoding="utf-8",
            )
            disp_stub.chmod(0o755)

            gflow_stub = tmp_path / "gflow"
            gflow_stub.write_text(
                "#!/bin/sh\n"
                f'printf "%s|%s|%s\\n" "$*" "$DISPLAY" "$CHROME_BINARY" >> "{gflow_log}"\n',
                encoding="utf-8",
            )
            gflow_stub.chmod(0o755)

            env = os.environ.copy()
            env.pop("CHROME_BINARY", None)
            env.pop("DISPLAY", None)
            env.update({
                "GFLOW_STATE_DIR": str(state),
                "GFLOW_LOG_DIR": str(logs),
                "GFLOW_SCRATCH_DIR": str(scratch),
                "GFLOW_BIN": str(gflow_stub),
                "GFLOW_DISPLAY_CTL": str(disp_stub),
            })

            # 1. Stopped desktop -> auto-starts display, prints Open URL, runs gflow auth login
            out1 = subprocess.check_output([str(ctl), "login"], env=env, text=True)
            self.assertIn("Open URL   : http://127.0.0.1:7900/open?token=testtoken123", out1)
            self.assertIn("Desktop    : running (DISPLAY=:99, noVNC token-auth)", out1)
            self.assertIn("accept-upload-terms", out1)
            self.assertEqual(disp_log.read_text(encoding="utf-8").splitlines(), ["status", "start", "status", "url"])

            # 2. Already running -> skips start, prints Open URL
            disp_log.unlink()
            out2 = subprocess.check_output([str(ctl), "login"], env=env, text=True)
            self.assertIn("Open URL   : http://127.0.0.1:7900/open?token=testtoken123", out2)
            self.assertEqual(disp_log.read_text(encoding="utf-8").splitlines(), ["status", "url"])

            # 3. --help -> skips desktop prompt and forwards straight to gflow auth login --help
            disp_log.unlink()
            out3 = subprocess.check_output([str(ctl), "login", "--help"], env=env, text=True)
            self.assertNotIn("Open URL", out3)
            self.assertFalse(disp_log.exists())

            gflow_calls = gflow_log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(gflow_calls), 3)
            self.assertTrue(gflow_calls[0].startswith("auth login|:99|"))
            self.assertIn("gflow-chrome-wrapper.sh", gflow_calls[0])
            self.assertTrue(gflow_calls[2].startswith("auth login --help|"))

            # 4. logout forwards to gflow auth logout and prunes stale profile backup
            (state / "profile_demo").mkdir()
            (state / "profile_demo" / "Cookies").write_text("c", encoding="utf-8")
            subprocess.check_call([str(ctl), "backup"], env=env, stdout=subprocess.DEVNULL)
            self.assertTrue((scratch / "backup" / "profile_demo").is_dir())
            gflow_stub.write_text(
                "#!/bin/sh\n"
                f'printf "%s\\n" "$*" >> "{gflow_log}"\n'
                f'rm -rf "{state}/profile_demo"\n',
                encoding="utf-8",
            )
            subprocess.check_call([str(ctl), "logout", "--yes"], env=env, stdout=subprocess.DEVNULL)
            self.assertFalse((scratch / "backup" / "profile_demo").exists())
            self.assertEqual(gflow_log.read_text(encoding="utf-8").splitlines()[-1], "auth logout --yes")

    def test_docs_and_skill_exist(self):
        doc = (ROOT / "docs" / "references" / "gflow.md").read_text(encoding="utf-8")
        self.assertIn("Camoufox", doc)
        self.assertIn("8008", doc)
        skill = (ROOT / "skills" / "gflow" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: gflow", skill)
        self.assertIn("description: Use when", skill)


if __name__ == "__main__":
    unittest.main()
