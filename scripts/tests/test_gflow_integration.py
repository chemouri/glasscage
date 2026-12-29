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

            key2 = subprocess.check_output([str(ctl), "rotate"], env=env, text=True).strip()
            self.assertNotEqual(key1, key2)
            self.assertEqual(subprocess.check_output([str(ctl), "key"], env=env, text=True).strip(), key2)

            shutil.rmtree(state)
            subprocess.check_call([str(ctl), "restore"], env=env, stdout=subprocess.DEVNULL)
            self.assertTrue((state / ".env").is_file())
            self.assertTrue((state / "profile_default" / "Cookies").is_file())

    def test_docs_and_skill_exist(self):
        doc = (ROOT / "docs" / "references" / "gflow.md").read_text(encoding="utf-8")
        self.assertIn("Camoufox", doc)
        self.assertIn("8008", doc)
        skill = (ROOT / "skills" / "gflow" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: gflow", skill)
        self.assertIn("description: Use when", skill)


if __name__ == "__main__":
    unittest.main()
