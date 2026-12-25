"""Glassgate migration regressions; never touch host proxy/firewall/state."""
import json
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class GlassgateTests(unittest.TestCase):
    def test_update_alias_does_not_recurse(self):
        updater = ROOT / "scripts/update-glassgate-bin.sh"
        self.assertFalse(updater.is_symlink())
        for name in ("update-glassgate-bin.sh", "update-egress-sentinel-bin.sh"):
            result = subprocess.run([str(ROOT / "scripts" / name), "--help"],
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("skills/glassgate.md", result.stdout)
            self.assertIn("update-glassgate-bin.sh --from-release", result.stdout)
        source = updater.read_text()
        self.assertIn("Correlens/glassgate", source)
        self.assertIn('[[ -f "$sha" ]] ||', source)

    def test_metadata_matches_vendored_version(self):
        metadata = json.loads((ROOT / "metadata.json").read_text())
        version = (ROOT / ".devcontainer/sentinel/bin/VERSION").read_text().strip()
        self.assertEqual(metadata["components"]["sentinel"]["version"], version)
        self.assertTrue(metadata["runtime"]["glassgate"].startswith(version))

    def test_vendored_glassgate_binaries_checksums_and_smoke(self):
        import hashlib
        import platform

        bin_dir = ROOT / ".devcontainer/sentinel/bin"
        expected_ver = (bin_dir / "VERSION").read_text().strip()
        for arch in ("amd64", "arm64"):
            bin_path = bin_dir / f"glassgate-linux-{arch}"
            sha_path = bin_dir / f"glassgate-linux-{arch}.sha256"
            self.assertTrue(bin_path.is_file(), f"missing {bin_path}")
            self.assertTrue(sha_path.is_file(), f"missing {sha_path}")
            expected_sha = sha_path.read_text().split()[0]
            actual_sha = hashlib.sha256(bin_path.read_bytes()).hexdigest()
            self.assertEqual(actual_sha, expected_sha, f"checksum mismatch for {bin_path.name}")

        host_arch = {"x86_64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine())
        if host_arch:
            native_bin = bin_dir / f"glassgate-linux-{host_arch}"
            res = subprocess.run([str(native_bin), "--no-banner", "--version"],
                                 capture_output=True, text=True, timeout=5, check=True)
            self.assertIn(expected_ver, res.stdout)

    def test_wrapper_exports_new_and_legacy_environment(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            fake = pathlib.Path(tmp) / "glassgate"
            fake.write_text('#!/bin/bash\nprintf "%s\\n" "$GLASSGATE_CONFIG_DIR" "$GLASSGATE_CACHE_DIR" "$GLASSGATE_POLICY_FILE" "$SENTINEL_CONFIG_DIR"\n')
            fake.chmod(0o755)
            env = dict(os.environ, GLASSGATE_BIN=str(fake),
                       SENTINEL_CONFIG_DIR=tmp + "/config",
                       SENTINEL_SHARED_ROOT=tmp + "/shared")
            result = subprocess.run(["bash", str(ROOT / ".devcontainer/sentinel/sentinel.sh"), "env"],
                                    env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(),
                             [tmp + "/config", tmp + "/shared", tmp + "/shared/egress.yaml", tmp + "/config"])

    def test_gcage_is_primary_with_compatibility_aliases(self):
        result = subprocess.run(["bash", "-c", '. scripts/_brand.sh; load_brand; brand_cli_names'],
                                cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.splitlines(), ["gcage", "glasscage", "devc"])
        result = subprocess.run([str(ROOT / "scripts/gcage"), "--help"],
                                cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertIn("Usage: gcage", result.stdout)

    def test_binary_alias_and_state_paths_preserved(self):
        dockerfile = (ROOT / ".devcontainer/Dockerfile").read_text()
        self.assertNotIn('/usr/local/bin/egress-sentinel', dockerfile)
        self.assertIn('/usr/local/bin/glassgate', dockerfile)
        wrapper = (ROOT / ".devcontainer/sentinel/sentinel.sh").read_text()
        self.assertIn('${SENTINEL_CONFIG_DIR:-/var/lib/sentinel}', wrapper)
        self.assertIn('"GLASSGATE_CREDS_DIR=$CREDS_DIR"', wrapper)
        self.assertIn('"SENTINEL_CREDS_DIR=$CREDS_DIR"', wrapper)
        self.assertIn("libnss3-tools", dockerfile)

    def test_secret_exclusions_skip_logs_backups_pids_and_snapshots(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("post_install", ROOT / ".devcontainer/post_install.py")
        pi = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pi)
        dirs, suffixes = pi._secret_exclusions()
        self.assertIn("logs", dirs)
        self.assertIn("call_logs", dirs)
        self.assertIn("db_backups", dirs)
        self.assertIn("toolhost/native-runcommand-snapshots", dirs)
        self.assertIn(".pid", suffixes)
        for excluded in (
            "logs/main.log",
            "qoder-cli/logs/runs/x/qodercli.log",
            "call_logs/2026-12-24/a.json",
            "db_backups/db.sqlite",
            "server/.pid",
            "supervisor/.pid",
            "toolhost/native-runcommand-snapshots/p1/zsh.sh",
        ):
            self.assertTrue(pi._is_secret_excluded(pathlib.Path(excluded), dirs, suffixes), excluded)
        for kept in (
            "storage.sqlite",
            ".env",
            "auth/account.json",
            "settings/cli.json",
            "secrets/server-signing-key.bin",
            "config.yaml",
        ):
            self.assertFalse(pi._is_secret_excluded(pathlib.Path(kept), dirs, suffixes), kept)
        backup = (ROOT / "scripts/backup-secrets.sh").read_text()
        restore = (ROOT / "scripts/restore-secrets.sh").read_text()
        self.assertIn("prune_excluded_secrets", backup)
        self.assertIn("stage_filtered_dir", restore)
        post_src = (ROOT / ".devcontainer/post_install.py").read_text()
        self.assertIn("_trust_ca_in_user_nssdb", post_src)
        self.assertIn('"sql:{nss_dir}"', post_src)

    def test_sentinel_enforces_all_ports_dns_lockdown_and_ipv6_guard(self):
        wrapper = (ROOT / ".devcontainer/sentinel/sentinel.sh").read_text()
        self.assertIn('ALL_PORTS="${SENTINEL_ALL_PORTS:-1}"', wrapper)
        self.assertIn("ip6tables", wrapper)
        self.assertIn("GLASSGATE_V6", wrapper)
        policy = (ROOT / ".devcontainer/sentinel/egress.yaml").read_text()
        self.assertIn("block_dns_tunneling: true", policy)

    def test_sentinel_mitigates_dns_and_proxy_port_bypass_and_prefers_newer_vendored_bin(self):
        wrapper = (ROOT / ".devcontainer/sentinel/sentinel.sh").read_text()
        self.assertIn("GLASSGATE_DNS", wrapper)
        self.assertIn("apply_dns_egress_guard", wrapper)
        self.assertIn("remove_dns_egress_guard", wrapper)
        self.assertIn("scope_nat_proxy_port_returns", wrapper)
        self.assertIn("version_gt", wrapper)

    def test_migrate_policy_dns_lockdown_backfills_missing_key_only(self):
        script = (ROOT / ".devcontainer/sentinel/sentinel.sh").read_text()
        start = script.index("migrate_policy_dns_lockdown() {")
        end = script.index("\nensure_shared_files() {", start)
        func_src = script[start:end]

        def run_migrate(content: str) -> str:
            with tempfile.TemporaryDirectory() as tmp:
                pol = pathlib.Path(tmp) / "egress.yaml"
                pol.write_text(content, encoding="utf-8")
                cmd = f'POLICY_FILE="$1"\n{func_src}\nmigrate_policy_dns_lockdown'
                subprocess.run(["bash", "-c", cmd, "_", str(pol)], check=True, capture_output=True, text=True)
                return pol.read_text(encoding="utf-8")

        # 1. Missing under existing mitigations: -> inserts true.
        out1 = run_migrate("version: '1.0'\nmitigations:\n  block_direct_ip: true\n")
        self.assertIn("  block_dns_tunneling: true", out1)
        self.assertIn("  block_direct_ip: true", out1)
        # Idempotent second run.
        self.assertEqual(run_migrate(out1), out1)

        # 2. Missing mitigations: section -> appends section + true.
        out2 = run_migrate("version: '1.0'\nmode: enforce\n")
        self.assertIn("mitigations:\n  block_dns_tunneling: true", out2)

        # 3. Explicit false -> respected untouched.
        explicit_false = "version: '1.0'\nmitigations:\n  block_dns_tunneling: false\n"
        self.assertEqual(run_migrate(explicit_false), explicit_false)


if __name__ == "__main__":
    unittest.main()
