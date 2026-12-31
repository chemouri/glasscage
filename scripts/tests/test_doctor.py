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


if __name__ == "__main__":
    unittest.main()
