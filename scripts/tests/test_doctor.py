"""Unit tests for `scripts/doctor.py` (`gcage doctor`) and Control Panel doctor action."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCTOR_PY = ROOT / "scripts" / "doctor.py"


def _load_doctor():
    spec = importlib.util.spec_from_file_location("gcage_doctor", DOCTOR_PY)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DoctorTests(unittest.TestCase):
    def test_doctor_reports_missing_completions_and_tampered_integrity(self) -> None:
        mod = _load_doctor()
        with tempfile.TemporaryDirectory() as tmp:
            tp = pathlib.Path(tmp)
            home = tp / "home"
            home.mkdir()
            ws = tp / "ws"
            (ws / "scripts").mkdir(parents=True)
            gcage = ws / "scripts" / "gcage"
            gcage.write_text("#!/bin/sh\n", encoding="utf-8")
            manifest = tp / "integrity.sha256"
            manifest.write_text(f"# repo_root={ws}\n{'0' * 64}  scripts/gcage\n", encoding="utf-8")

            with mock.patch.object(pathlib.Path, "home", return_value=home), \
                 mock.patch.dict(os.environ, {"GCAGE_INTEGRITY_MANIFEST": str(manifest), "PATH": "/usr/bin:/bin"}):
                items = mod._check_cli_and_completions(ws)
            by_id = {c["id"]: c for c in items}
            self.assertEqual(by_id["bash_completion"]["status"], "warn")
            self.assertEqual(by_id["cli_links"]["status"], "warn")
            self.assertEqual(by_id["self_integrity"]["status"], "fail")

    def test_doctor_detects_vendored_glasstap_checksum_mismatch(self) -> None:
        mod = _load_doctor()
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            bin_dir = ws / ".devcontainer" / "sentinel" / "bin"
            bin_dir.mkdir(parents=True)
            (bin_dir / "VERSION").write_text("0.6.0\n", encoding="utf-8")
            for arch in ("amd64", "arm64"):
                data = f"fake-{arch}".encode("utf-8")
                (bin_dir / f"glasstap-linux-{arch}").write_bytes(data)
                digest = hashlib.sha256(data).hexdigest()
                (bin_dir / f"glasstap-linux-{arch}.sha256").write_text(f"{digest}  glasstap-linux-{arch}\n", encoding="utf-8")
            ok_res = mod._check_vendored_glasstap(ws)
            self.assertEqual(ok_res[0]["status"], "ok")

            (bin_dir / "glasstap-linux-amd64").write_bytes(b"tampered")
            bad_res = mod._check_vendored_glasstap(ws)
            self.assertEqual(bad_res[0]["status"], "fail")
            self.assertIn("sha256 mismatch", bad_res[0]["detail"])

    def test_doctor_semver_update_comparison(self) -> None:
        mod = _load_doctor()
        self.assertTrue(mod._is_newer_version("0.9.0", "v0.9.1"))
        self.assertFalse(mod._is_newer_version("0.9.0", "v0.9.0"))
        self.assertFalse(mod._is_newer_version("0.9.1", "v0.9.0"))

    def test_gcage_doctor_json_runs_even_with_tampered_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tp = pathlib.Path(tmp)
            manifest = tp / "bad.sha256"
            manifest.write_text(f"# repo_root={ROOT}\n{'0' * 64}  scripts/gcage\n", encoding="utf-8")
            env = dict(os.environ, GCAGE_INTEGRITY_MANIFEST=str(manifest))
            res = subprocess.run(
                ["bash", str(ROOT / "scripts" / "gcage"), "doctor", "--json"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            payload = json.loads(res.stdout)
            by_id = {c["id"]: c for c in payload["checks"]}
            self.assertEqual(by_id["self_integrity"]["status"], "fail")
            self.assertEqual(res.returncode, 1)

    def test_doctor_container_running_vs_stopped_and_json_schema(self) -> None:
        mod = _load_doctor()
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            dc_dir = ws / ".devcontainer"
            dc_dir.mkdir(parents=True)
            (dc_dir / "devcontainer.json").write_text(
                "\n".join(
                    f"target=/workspace/{rel},type=bind,readonly"
                    for rel in (".devcontainer", ".git", "scripts", "control-panel", "startup.d", "virtual-desktop")
                ),
                encoding="utf-8",
            )

            with mock.patch.object(mod, "_run", return_value=(0, "deadbeef12345678\n", "")), \
                 mock.patch.object(mod.shutil, "which", return_value=None), \
                 mock.patch.object(pathlib.Path, "home", return_value=ws):
                running_checks = mod._check_security_profile_and_container(ws)
            by_id_run = {c["id"]: c for c in running_checks}
            self.assertEqual(by_id_run["mount_boundary"]["status"], "ok")
            self.assertEqual(by_id_run["workspace_container"]["status"], "ok")
            self.assertIn("deadbeef1234", by_id_run["workspace_container"]["detail"])

            with mock.patch.object(mod, "_run", return_value=(0, "", "")), \
                 mock.patch.object(mod.shutil, "which", return_value=None), \
                 mock.patch.object(pathlib.Path, "home", return_value=ws):
                stopped_checks = mod._check_security_profile_and_container(ws)
            by_id_stop = {c["id"]: c for c in stopped_checks}
            self.assertEqual(by_id_stop["workspace_container"]["status"], "skip")
            self.assertIn("Not running", by_id_stop["workspace_container"]["detail"])

    def test_doctor_security_drift_detection(self) -> None:
        mod = _load_doctor()
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            (ws / "scripts").mkdir(parents=True)
            (ws / "scripts" / "security-runtime.py").write_text(
                "HELPER_IMAGE = 'gcage-sec-helper:test'\n"
                "def check_drift(workspace):\n"
                "    return ['gcage-sec-strix: bridge network still attached']\n",
                encoding="utf-8",
            )

            def fake_run(args, *, timeout=6.0):
                if args[:2] == ["docker", "ps"]:
                    return 0, "", ""
                if args[:3] == ["docker", "image", "inspect"]:
                    return 0, "ok", ""
                if args[:2] == ["docker", "inspect"]:
                    return 0, "true", ""
                return 0, "", ""

            with mock.patch.object(mod, "_run", side_effect=fake_run), \
                 mock.patch.object(mod.shutil, "which", return_value="/usr/bin/docker"), \
                 mock.patch.object(pathlib.Path, "home", return_value=ws):
                items = mod._check_security_profile_and_container(ws)
            by_id = {c["id"]: c for c in items}
            self.assertEqual(by_id["sec_helper_image"]["status"], "ok")
            self.assertEqual(by_id["sec_router"]["status"], "ok")
            self.assertEqual(by_id["sec_drift"]["status"], "warn")
            self.assertIn("bridge network still attached", by_id["sec_drift"]["detail"])

    def test_doctor_check_updates_newer_equal_and_unreachable(self) -> None:
        mod = _load_doctor()
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            (ws / "metadata.json").write_text(json.dumps({"version": "0.9.1"}), encoding="utf-8")

            class FakeResp:
                def __init__(self, body: bytes) -> None:
                    self._body = body

                def read(self) -> bytes:
                    return self._body

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

            # Newer upstream tag -> warn
            with mock.patch.object(mod.urllib.request, "urlopen", return_value=FakeResp(b'{"tag_name": "v0.9.2"}')):
                res_new = {c["id"]: c for c in mod._check_versions(ws, check_updates=True)}
            self.assertEqual(res_new["update_check"]["status"], "warn")
            self.assertIn("v0.9.2", res_new["update_check"]["detail"])

            # Same upstream tag -> ok
            with mock.patch.object(mod.urllib.request, "urlopen", return_value=FakeResp(b'{"tag_name": "v0.9.1"}')):
                res_eq = {c["id"]: c for c in mod._check_versions(ws, check_updates=True)}
            self.assertEqual(res_eq["update_check"]["status"], "ok")

            # Unreachable upstream -> warn without raising
            with mock.patch.object(mod.urllib.request, "urlopen", side_effect=OSError("offline")):
                res_err = {c["id"]: c for c in mod._check_versions(ws, check_updates=True)}
            self.assertEqual(res_err["update_check"]["status"], "warn")
            self.assertIn("offline", res_err["update_check"]["detail"])

    def test_doctor_fish_completion_check(self) -> None:
        mod = _load_doctor()
        with tempfile.TemporaryDirectory() as tmp:
            tp = pathlib.Path(tmp)
            home = tp / "home"
            home.mkdir()
            ws = tp / "ws"
            ws.mkdir()
            fish_dir = home / ".config" / "fish" / "completions"
            fish_dir.mkdir(parents=True)

            with mock.patch.object(pathlib.Path, "home", return_value=home), \
                 mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(home / ".config"), "GCAGE_INTEGRITY_MANIFEST": str(tp / "none")}):
                warn_items = {c["id"]: c for c in mod._check_cli_and_completions(ws)}
            self.assertEqual(warn_items["fish_completion"]["status"], "warn")

            (fish_dir / "gcage.fish").write_text("# fish\n", encoding="utf-8")
            with mock.patch.object(pathlib.Path, "home", return_value=home), \
                 mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(home / ".config"), "GCAGE_INTEGRITY_MANIFEST": str(tp / "none")}):
                ok_items = {c["id"]: c for c in mod._check_cli_and_completions(ws)}
            self.assertEqual(ok_items["fish_completion"]["status"], "ok")


if __name__ == "__main__":
    unittest.main()
