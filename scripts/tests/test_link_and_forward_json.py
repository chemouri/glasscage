"""Unit tests for `gcage link list --json` and `gcage forward list --json` (#21)."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LINK_PY = ROOT / "scripts" / "link-folder.py"
FORWARD_SH = ROOT / "scripts" / "forward-port.sh"
GCAGE = ROOT / "scripts" / "gcage"


class LinkAndForwardJsonTests(unittest.TestCase):
    def _make_fake_repo(self, base: Path) -> Path:
        repo = base / "repo"
        (repo / ".devcontainer").mkdir(parents=True)
        (repo / "scripts").mkdir(parents=True)
        (repo / "links").mkdir(parents=True)
        (repo / ".devcontainer" / "devcontainer.json").write_text(
            json.dumps({
                "name": "Test Sandbox",
                "appPort": [
                    "127.0.0.1:20128:20128",
                    "127.0.0.1:7900:7900",
                ],
                "mounts": [],
            }, indent=2),
            encoding="utf-8",
        )
        shutil.copy2(ROOT / ".devcontainer" / "brand.env", repo / ".devcontainer" / "brand.env")
        for f in ("gcage", "_brand.sh", "_container.sh", "_tools.sh", "link-folder.py", "forward-port.sh"):
            dst = repo / "scripts" / f
            shutil.copy2(ROOT / "scripts" / f, dst)
            dst.chmod(dst.stat().st_mode | stat.S_IXUSR)
        return repo

    def test_link_list_json_and_human_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            repo = self._make_fake_repo(tp)
            existing_dir = tp / "my-proj"
            existing_dir.mkdir()
            missing_dir = tp / "gone-proj"
            missing_dir.mkdir()

            # Empty registry: JSON and human-readable
            empty_json = subprocess.run(
                [sys.executable, "-B", str(repo / "scripts" / "link-folder.py"), "list", "--json"],
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(json.loads(empty_json.stdout), {"links": [], "count": 0})

            empty_text = subprocess.run(
                [sys.executable, "-B", str(repo / "scripts" / "link-folder.py"), "list"],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("No shared links registered", empty_text.stdout)

            # Register one ro (enabled) and one rw (disabled + missing)
            subprocess.run(
                [sys.executable, "-B", str(repo / "scripts" / "link-folder.py"), "add", str(existing_dir), "--name", "proj-ro"],
                capture_output=True, text=True, check=True,
            )
            subprocess.run(
                [sys.executable, "-B", str(repo / "scripts" / "link-folder.py"), "add", str(missing_dir), "--name", "proj-rw", "--rw"],
                capture_output=True, text=True, check=True,
            )
            subprocess.run(
                [sys.executable, "-B", str(repo / "scripts" / "link-folder.py"), "disable", "proj-rw"],
                capture_output=True, text=True, check=True,
            )
            missing_dir.rmdir()

            pop_json = subprocess.run(
                [sys.executable, "-B", str(repo / "scripts" / "link-folder.py"), "list", "--json"],
                capture_output=True, text=True, check=True,
            )
            payload = json.loads(pop_json.stdout)
            self.assertEqual(payload["count"], 2)
            by_name = {item["name"]: item for item in payload["links"]}
            self.assertEqual(by_name["proj-ro"]["target"], "/links/proj-ro")
            self.assertEqual(by_name["proj-ro"]["expanded_source"], str(existing_dir.resolve()))
            self.assertTrue(by_name["proj-ro"]["readonly"])
            self.assertTrue(by_name["proj-ro"]["enabled"])
            self.assertTrue(by_name["proj-ro"]["exists"])

            self.assertEqual(by_name["proj-rw"]["target"], "/links/proj-rw")
            self.assertFalse(by_name["proj-rw"]["readonly"])
            self.assertFalse(by_name["proj-rw"]["enabled"])
            self.assertFalse(by_name["proj-rw"]["exists"])

            # Default human-readable output remains preserved
            pop_text = subprocess.run(
                [sys.executable, "-B", str(repo / "scripts" / "link-folder.py"), "list"],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("NAME", pop_text.stdout)
            self.assertIn("proj-ro", pop_text.stdout)
            self.assertIn("read-only", pop_text.stdout)
            self.assertIn("[MISSING]", pop_text.stdout)

            # Invalid flag fails closed without emitting JSON
            bad = subprocess.run(
                [sys.executable, "-B", str(repo / "scripts" / "link-folder.py"), "list", "--bogus"],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(bad.returncode, 0)
            self.assertEqual(bad.stdout, "")

    def test_forward_list_json_and_human_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            repo = self._make_fake_repo(tp)
            runtime_dir = tp / "xdg-run"
            runtime_dir.mkdir()
            fwd_dir = runtime_dir / "devc-forward-ports"
            fwd_dir.mkdir()

            bin_dir = tp / "bin"
            bin_dir.mkdir()
            (bin_dir / "docker").write_text(
                '#!/bin/sh\n'
                'if [ "$1" = "ps" ]; then echo "deadbeef1234"; exit 0; fi\n'
                'if [ "$1" = "inspect" ]; then echo "172.17.0.2"; exit 0; fi\n'
                'exit 0\n',
                encoding="utf-8",
            )
            (bin_dir / "docker").chmod(0o755)

            env = dict(
                os.environ,
                PATH=f"{bin_dir}:{os.environ.get('PATH', '')}",
                XDG_RUNTIME_DIR=str(runtime_dir),
                HOME=str(tp / "home"),
                GCAGE_ALLOW_DIRTY="1",
            )
            (tp / "home").mkdir()

            # No relays running yet -> valid empty forwards + app_ports
            res_empty = subprocess.run(
                ["bash", str(repo / "scripts" / "gcage"), "forward", "list", "--json"],
                env=env, capture_output=True, text=True, check=True,
            )
            d_empty = json.loads(res_empty.stdout)
            self.assertEqual(d_empty["bind_address"], "127.0.0.1")
            self.assertEqual(d_empty["live_container_ip"], "172.17.0.2")
            self.assertEqual(d_empty["forwards"], [])
            self.assertEqual(d_empty["app_ports"], ["127.0.0.1:20128:20128", "127.0.0.1:7900:7900"])

            # Spawn two live background sleep processes acting as active/stale relays.
            # On Windows Git Bash (MSYS), forward-port.sh checks POSIX PIDs via `kill -0`,
            # so launch `sleep` under `bash` and read the MSYS PID ($!) when running on Windows.
            if os.name == "nt":
                msys_ok = subprocess.Popen(
                    ["bash", "-c", "sleep 30 & echo $!; wait"],
                    stdout=subprocess.PIPE, text=True,
                )
                msys_stale = subprocess.Popen(
                    ["bash", "-c", "sleep 30 & echo $!; wait"],
                    stdout=subprocess.PIPE, text=True,
                )
                assert msys_ok.stdout and msys_stale.stdout
                pid_ok = int(msys_ok.stdout.readline().strip())
                pid_stale = int(msys_stale.stdout.readline().strip())
                procs = [msys_ok, msys_stale]
            else:
                proc_ok = subprocess.Popen(["sleep", "30"])
                proc_stale = subprocess.Popen(["sleep", "30"])
                pid_ok = proc_ok.pid
                pid_stale = proc_stale.pid
                procs = [proc_ok, proc_stale]
            try:
                (fwd_dir / "3001.pid").write_text(f"{pid_ok}\n", encoding="utf-8")
                (fwd_dir / "3001.target").write_text("172.17.0.2:3000\n", encoding="utf-8")
                (fwd_dir / "4001.pid").write_text(f"{pid_stale}\n", encoding="utf-8")
                (fwd_dir / "4001.target").write_text("172.17.0.99:4000\n", encoding="utf-8")

                res_json = subprocess.run(
                    ["bash", str(repo / "scripts" / "gcage"), "forward", "list", "--json"],
                    env=env, capture_output=True, text=True, check=True,
                )
                d_pop = json.loads(res_json.stdout)
                by_hp = {item["host_port"]: item for item in d_pop["forwards"]}
                self.assertEqual(set(by_hp.keys()), {3001, 4001})
                self.assertEqual(by_hp[3001]["container_port"], 3000)
                self.assertEqual(by_hp[3001]["pid"], pid_ok)
                self.assertFalse(by_hp[3001]["stale"])
                self.assertEqual(by_hp[4001]["container_port"], 4000)
                self.assertTrue(by_hp[4001]["stale"])

                # Default human-readable output stays intact
                res_text = subprocess.run(
                    ["bash", str(repo / "scripts" / "gcage"), "forward", "list"],
                    env=env, capture_output=True, text=True, check=True,
                )
                self.assertIn("127.0.0.1:3001 -> 172.17.0.2:3000", res_text.stdout)
                self.assertIn("[STALE: container is now 172.17.0.2", res_text.stdout)
                self.assertIn("Published at create time (appPort):", res_text.stdout)

                # Invalid flag fails closed without emitting JSON
                res_bad = subprocess.run(
                    ["bash", str(repo / "scripts" / "forward-port.sh"), "list", "--bogus"],
                    env=env, capture_output=True, text=True, check=False,
                )
                self.assertNotEqual(res_bad.returncode, 0)
                self.assertEqual(res_bad.stdout, "")
            finally:
                for p in procs:
                    p.terminate()
                for p in procs:
                    p.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
