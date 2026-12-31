"""Tests for prebuilt GHCR config generation, `gcage up --prebuilt/--build`, and Dev Container Template/Feature metadata."""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PREBUILT_PY = ROOT / "scripts" / "prebuilt_config.py"


def _load_prebuilt():
    spec = importlib.util.spec_from_file_location("prebuilt_config", PREBUILT_PY)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class PrebuiltAndDevcontainerTests(unittest.TestCase):
    def test_committed_prebuilt_json_matches_devcontainer_json(self) -> None:
        mod = _load_prebuilt()
        expected = mod.make_prebuilt_config(
            ROOT / ".devcontainer" / "devcontainer.json",
            image=mod.DEFAULT_IMAGE,
        )
        actual = json.loads((ROOT / ".devcontainer" / "devcontainer.prebuilt.json").read_text(encoding="utf-8"))
        self.assertEqual(actual, expected)
        self.assertNotIn("build", actual)
        self.assertEqual(actual["image"], "ghcr.io/chemouri/glasscage:latest")
        self.assertEqual(actual["name"], "Glasscage Sandbox")

    def test_has_custom_build_overrides_detects_local_env_and_pins(self) -> None:
        mod = _load_prebuilt()
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            dc = ws / ".devcontainer"
            dc.mkdir()
            (dc / "tools.env").write_text("INSTALL_CLAUDE=1\nINSTALL_REA=0\n", encoding="utf-8")
            self.assertEqual(mod.has_custom_build_overrides(ws), (False, ""))

            (dc / "tools.local.env").write_text("INSTALL_OMNIROUTE=0\n", encoding="utf-8")
            custom, reason = mod.has_custom_build_overrides(ws)
            self.assertTrue(custom)
            self.assertIn("tools.local.env", reason)
            (dc / "tools.local.env").unlink()

            (dc / "claude-version").write_text("2.1.153\n", encoding="utf-8")
            custom2, reason2 = mod.has_custom_build_overrides(ws)
            self.assertTrue(custom2)
            self.assertIn("claude-version", reason2)

    def test_gcage_up_prebuilt_verifies_cosign_and_passes_override_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tp = pathlib.Path(tmp)
            ws = tp / "ws"
            ws.mkdir()
            (ws / ".devcontainer").mkdir()
            shutil.copy2(ROOT / ".devcontainer" / "devcontainer.json", ws / ".devcontainer" / "devcontainer.json")
            shutil.copy2(ROOT / ".devcontainer" / "tools.env", ws / ".devcontainer" / "tools.env")
            (ws / "metadata.json").write_text('{"version": "0.9.0"}\n', encoding="utf-8")
            scripts_dir = ws / "scripts"
            scripts_dir.mkdir()
            for f in (
                "gcage",
                "_brand.sh",
                "_tools.sh",
                "prebuilt_config.py",
                "link-folder.py",
                "forward-port.sh",
                "security-runtime.py",
            ):
                src = ROOT / "scripts" / f
                if src.is_file():
                    shutil.copy2(src, scripts_dir / f)
            # Copy brand.env for _brand.sh
            shutil.copy2(ROOT / ".devcontainer" / "brand.env", ws / ".devcontainer" / "brand.env")

            bin_dir = tp / "bin"
            bin_dir.mkdir()
            calls_log = tp / "calls.log"
            for tool in ("docker", "devcontainer", "cosign"):
                stub = bin_dir / tool
                if tool == "docker":
                    stub.write_text(
                        f'#!/bin/bash\necho "docker $*" >> "{calls_log}"\n'
                        'if [ "$1" = "info" ]; then exit 0; fi\n'
                        'if [ "$1" = "image" ] && [ "$2" = "inspect" ]; then echo "ghcr.io/chemouri/glasscage@sha256:abc"; exit 0; fi\n'
                        'if [ "$1" = "ps" ]; then exit 0; fi\n'
                        'exit 0\n',
                        encoding="utf-8",
                    )
                elif tool == "cosign":
                    stub.write_text(
                        f'#!/bin/bash\necho "cosign $*" >> "{calls_log}"\n'
                        'if [ "${FAIL_COSIGN:-0}" = "1" ]; then exit 1; fi\nexit 0\n',
                        encoding="utf-8",
                    )
                else:
                    stub.write_text(
                        f'#!/bin/bash\necho "devcontainer $*" >> "{calls_log}"\nexit 0\n',
                        encoding="utf-8",
                    )
                stub.chmod(0o755)

            env = dict(os.environ)
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
            env["HOME"] = str(tp / "home")
            (tp / "home").mkdir()
            env["GCAGE_ALLOW_DIRTY"] = "1"

            # Stub link-folder/forward-port/security-runtime to avoid side effects
            (scripts_dir / "link-folder.py").write_text("import sys; sys.exit(0)\n", encoding="utf-8")
            (scripts_dir / "forward-port.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            (scripts_dir / "security-runtime.py").write_text("import sys; sys.exit(0)\n", encoding="utf-8")
            (scripts_dir / "forward-port.sh").chmod(0o755)

            # 1. Explicit --prebuilt verifies via cosign and passes --override-config
            res = subprocess.run(
                ["bash", str(scripts_dir / "gcage"), "up", "--prebuilt", str(ws)],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            log_text = calls_log.read_text(encoding="utf-8")
            self.assertIn("cosign verify ghcr.io/chemouri/glasscage@sha256:abc", log_text)
            self.assertIn("--override-config", log_text)

            # 2. Failed cosign signature fails closed under --prebuilt
            bad_res = subprocess.run(
                ["bash", str(scripts_dir / "gcage"), "up", "--prebuilt", str(ws)],
                env=dict(env, FAIL_COSIGN="1"), capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(bad_res.returncode, 0)
            self.assertIn("Failed to pull or verify prebuilt image", bad_res.stderr)

            # 3. Explicit --build bypasses prebuilt override
            calls_log.unlink()
            build_res = subprocess.run(
                ["bash", str(scripts_dir / "gcage"), "up", "--build", str(ws)],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(build_res.returncode, 0, build_res.stderr + build_res.stdout)
            self.assertNotIn("--override-config", calls_log.read_text(encoding="utf-8"))

    def test_template_and_feature_manifests_stay_scoped_to_chemouri(self) -> None:
        tpl = json.loads((ROOT / "src" / "glasscage" / "devcontainer-template.json").read_text(encoding="utf-8"))
        self.assertEqual(tpl["id"], "glasscage")
        self.assertEqual(tpl["publisher"], "chemouri")
        self.assertIn("chemouri/glasscage", tpl["documentationURL"])

        tpl_dc = json.loads((ROOT / "src" / "glasscage" / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8"))
        self.assertIn("ghcr.io/chemouri/devcontainer-features/glasstap:1", tpl_dc["features"])
        self.assertTrue(all(p.startswith("127.0.0.1:") for p in tpl_dc["appPort"]))

        feat = json.loads((ROOT / "features" / "src" / "glasstap" / "devcontainer-feature.json").read_text(encoding="utf-8"))
        self.assertEqual(feat["id"], "glasstap")
        self.assertIn("postStartCommand", feat)
        self.assertIn("Correlens/glasstap", feat["licenseURL"])

    def test_gcage_up_auto_falls_back_to_local_build_when_image_not_published(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tp = pathlib.Path(tmp)
            ws = tp / "ws"
            ws.mkdir()
            (ws / ".devcontainer").mkdir()
            shutil.copy2(ROOT / ".devcontainer" / "devcontainer.json", ws / ".devcontainer" / "devcontainer.json")
            shutil.copy2(ROOT / ".devcontainer" / "tools.env", ws / ".devcontainer" / "tools.env")
            shutil.copy2(ROOT / ".devcontainer" / "brand.env", ws / ".devcontainer" / "brand.env")
            (ws / "metadata.json").write_text('{"version": "0.9.0"}\n', encoding="utf-8")
            scripts_dir = ws / "scripts"
            scripts_dir.mkdir()
            for f in ("gcage", "_brand.sh", "_tools.sh", "prebuilt_config.py"):
                shutil.copy2(ROOT / "scripts" / f, scripts_dir / f)
            (scripts_dir / "link-folder.py").write_text("import sys; sys.exit(0)\n", encoding="utf-8")
            (scripts_dir / "forward-port.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            (scripts_dir / "forward-port.sh").chmod(0o755)
            (scripts_dir / "security-runtime.py").write_text("import sys; sys.exit(0)\n", encoding="utf-8")

            bin_dir = tp / "bin"
            bin_dir.mkdir()
            calls_log = tp / "calls.log"
            (bin_dir / "docker").write_text(
                '#!/bin/bash\n'
                'if [ "$1" = "info" ]; then exit 0; fi\n'
                'if [ "$1" = "image" ] && [ "$2" = "inspect" ]; then exit 1; fi\n'
                'if [ "$1" = "manifest" ] && [ "$2" = "inspect" ]; then exit 1; fi\n'
                'if [ "$1" = "ps" ]; then exit 0; fi\n'
                'exit 0\n',
                encoding="utf-8",
            )
            (bin_dir / "docker").chmod(0o755)
            (bin_dir / "devcontainer").write_text(
                f'#!/bin/bash\necho "devcontainer $*" >> "{calls_log}"\nexit 0\n',
                encoding="utf-8",
            )
            (bin_dir / "devcontainer").chmod(0o755)

            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}", HOME=str(tp / "home"), GCAGE_ALLOW_DIRTY="1")
            (tp / "home").mkdir()
            res = subprocess.run(
                ["bash", str(scripts_dir / "gcage"), "up", str(ws)],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertNotIn("--override-config", calls_log.read_text(encoding="utf-8"))

    def test_glasstap_feature_install_verifies_sha256_and_fails_closed_on_tamper(self) -> None:
        import hashlib
        import tarfile

        with tempfile.TemporaryDirectory() as tmp:
            tp = pathlib.Path(tmp)
            archive = tp / "glasstap-v0.6.0-linux-x86_64.tar.gz"
            fake_bin = tp / "glasstap"
            fake_bin.write_text("#!/bin/sh\necho 'glasstap 0.6.0'\n", encoding="utf-8")
            fake_bin.chmod(0o755)
            with tarfile.open(archive, "w:gz") as tf:
                tf.add(fake_bin, arcname="glasstap")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            (tp / f"{archive.name}.sha256").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")

            # Verify install.sh fails closed when sha256 mismatches (without touching /usr/local/bin)
            bad_sha_dir = tp / "bad"
            bad_sha_dir.mkdir()
            shutil.copy2(archive, bad_sha_dir / archive.name)
            (bad_sha_dir / f"{archive.name}.sha256").write_text(("0" * 64) + f"  {archive.name}\n", encoding="utf-8")

            bin_dir = tp / "bin"
            bin_dir.mkdir()
            for tool in ("apt-get", "iptables", "ip", "certutil"):
                s = bin_dir / tool
                s.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                s.chmod(0o755)
            (bin_dir / "uname").write_text("#!/bin/sh\necho x86_64\n", encoding="utf-8")
            (bin_dir / "uname").chmod(0o755)
            (bin_dir / "curl").write_text(
                '#!/bin/bash\n'
                'out=""\nurl=""\n'
                'while [ $# -gt 0 ]; do\n'
                '  case "$1" in -o) out="$2"; shift 2 ;; -*) shift ;; *) url="$1"; shift ;; esac\n'
                'done\n'
                'src="${url#file://}"\n'
                'cp "$src" "$out"\n',
                encoding="utf-8",
            )
            (bin_dir / "curl").chmod(0o755)

            env = dict(
                os.environ,
                PATH=f"{bin_dir}:{os.environ.get('PATH', '')}",
                VERSION="v0.6.0",
                GLASSTAP_FEATURE_RELEASE_BASE=f"file://{bad_sha_dir}",
            )
            bad = subprocess.run(
                ["bash", str(ROOT / "features" / "src" / "glasstap" / "install.sh")],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("FAILED", bad.stderr + bad.stdout)


if __name__ == "__main__":
    unittest.main()
