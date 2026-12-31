"""Glasstap (formerly Glassgate) integration regressions; never touch host proxy/firewall/state."""
import json
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class GlassgateTests(unittest.TestCase):
    def test_update_alias_does_not_recurse(self):
        updater = ROOT / "scripts/update-glasstap-bin.sh"
        self.assertFalse(updater.is_symlink())
        for name in ("update-glasstap-bin.sh", "update-glassgate-bin.sh", "update-egress-sentinel-bin.sh"):
            result = subprocess.run([str(ROOT / "scripts" / name), "--help"],
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("skills/glasstap.md", result.stdout)
            self.assertIn("update-glasstap-bin.sh --from-release", result.stdout)
        source = updater.read_text()
        self.assertIn("Correlens/glasstap", source)
        self.assertIn('[[ -f "$sha" ]] ||', source)
        self.assertIn("cosign verify-blob", source)

    def test_metadata_matches_vendored_version(self):
        metadata = json.loads((ROOT / "metadata.json").read_text())
        version = (ROOT / ".devcontainer/sentinel/bin/VERSION").read_text().strip()
        self.assertEqual(metadata["components"]["sentinel"]["version"], version)
        self.assertTrue(metadata["runtime"]["glasstap"].startswith(version))

    def test_vendored_glasstap_binaries_checksums_and_smoke(self):
        import hashlib
        import platform

        bin_dir = ROOT / ".devcontainer/sentinel/bin"
        expected_ver = (bin_dir / "VERSION").read_text().strip()
        for arch in ("amd64", "arm64"):
            bin_path = bin_dir / f"glasstap-linux-{arch}"
            sha_path = bin_dir / f"glasstap-linux-{arch}.sha256"
            self.assertTrue(bin_path.is_file(), f"missing {bin_path}")
            self.assertTrue(sha_path.is_file(), f"missing {sha_path}")
            expected_sha = sha_path.read_text().split()[0]
            actual_sha = hashlib.sha256(bin_path.read_bytes()).hexdigest()
            self.assertEqual(actual_sha, expected_sha, f"checksum mismatch for {bin_path.name}")

        host_arch = {"x86_64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine())
        if host_arch:
            native_bin = bin_dir / f"glasstap-linux-{host_arch}"
            res = subprocess.run([str(native_bin), "--no-banner", "--version"],
                                 capture_output=True, text=True, timeout=5, check=True)
            self.assertIn(expected_ver, res.stdout)

    def test_wrapper_exports_glasstap_and_legacy_environment(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            fake = pathlib.Path(tmp) / "glasstap"
            fake.write_text(
                '#!/bin/bash\nprintf "%s\\n" '
                '"$GLASSTAP_CONFIG_DIR" "$GLASSTAP_CACHE_DIR" "$GLASSTAP_POLICY_FILE" '
                '"$GLASSGATE_CONFIG_DIR" "$SENTINEL_CONFIG_DIR"\n'
            )
            fake.chmod(0o755)
            env = dict(os.environ, GLASSTAP_BIN=str(fake),
                       SENTINEL_CONFIG_DIR=tmp + "/config",
                       SENTINEL_SHARED_ROOT=tmp + "/shared")
            result = subprocess.run(["bash", str(ROOT / ".devcontainer/sentinel/sentinel.sh"), "env"],
                                    env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.splitlines(),
                [
                    tmp + "/config",
                    tmp + "/shared",
                    tmp + "/shared/egress.yaml",
                    tmp + "/config",
                    tmp + "/config",
                ],
            )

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
        self.assertIn('/usr/local/bin/glasstap', dockerfile)
        self.assertIn('/usr/local/bin/gtap', dockerfile)
        wrapper = (ROOT / ".devcontainer/sentinel/sentinel.sh").read_text()
        self.assertIn('${SENTINEL_CONFIG_DIR:-/var/lib/sentinel}', wrapper)
        self.assertIn('"GLASSTAP_CREDS_DIR=$CREDS_DIR"', wrapper)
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
        self.assertIn("GLASSTAP_V6", wrapper)
        policy = (ROOT / ".devcontainer/sentinel/egress.yaml").read_text()
        self.assertIn("block_dns_tunneling: true", policy)

    def test_sentinel_mitigates_dns_and_proxy_port_bypass_and_prefers_newer_vendored_bin(self):
        wrapper = (ROOT / ".devcontainer/sentinel/sentinel.sh").read_text()
        self.assertIn("GLASSTAP_DNS", wrapper)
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

    def test_resolve_ui_bind_prefers_default_gateway_over_vpn_tun0(self):
        import os

        script = (ROOT / ".devcontainer/sentinel/sentinel.sh").read_text()
        start = script.index("resolve_ui_bind() {")
        end = script.index("\napply_ui_ingress_guard() {", start)
        func_src = script[start:end]

        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = pathlib.Path(tmp) / "bin"
            bin_dir.mkdir()
            ip_stub = bin_dir / "ip"
            ip_stub.write_text(
                '#!/bin/bash\n'
                'if [[ "$*" == *"route show default"* ]]; then\n'
                '  echo "default via 172.17.0.1 dev eth0"\n'
                'elif [[ "$*" == *"addr show dev eth0"* ]]; then\n'
                '  echo "2: eth0    inet 172.17.0.6/16 brd 172.17.255.255 scope global eth0"\n'
                'elif [[ "$*" == *"addr show scope global"* ]]; then\n'
                '  echo "3: tun0    inet 10.42.0.39/24 scope global tun0"\n'
                'fi\n',
                encoding="utf-8",
            )
            ip_stub.chmod(0o755)
            env = dict(os.environ, PATH=f"{bin_dir}:{os.environ.get('PATH', '')}")
            env.pop("SENTINEL_UI_BIND", None)
            res = subprocess.run(
                ["bash", "-c", f"{func_src}\nresolve_ui_bind"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(res.stdout.strip(), "172.17.0.6")

    def test_scope_nat_proxy_port_returns_gates_on_version(self):
        import os

        script = (ROOT / ".devcontainer/sentinel/sentinel.sh").read_text()
        vgt_start = script.index("version_gt() {")
        vgt_end = script.index("\nbin_version_of() {", vgt_start)
        scp_start = script.index("scope_nat_proxy_port_returns() {")
        scp_end = script.index("\nresolve_ui_bind() {", scp_start)
        funcs = script[vgt_start:vgt_end] + "\n" + script[scp_start:scp_end]

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            log_file = root / "ipt.log"
            ipt = bin_dir / "iptables"
            ipt.write_text(
                f'#!/bin/bash\necho "$*" >> "{log_file}"\nexit 1\n',
                encoding="utf-8",
            )
            ipt.chmod(0o755)
            sudo_stub = bin_dir / "sudo"
            sudo_stub.write_text('#!/bin/bash\nexec "$@"\n', encoding="utf-8")
            sudo_stub.chmod(0o755)
            sentinel_src = root / "sentinel"
            (sentinel_src / "bin").mkdir(parents=True)
            env = dict(
                os.environ,
                PATH=f"{bin_dir}:{os.environ.get('PATH', '')}",
                SENTINEL_SRC_DIR=str(sentinel_src),
                SOCKS_PORT="1080",
                HTTP_PORT="8080",
                UI_PORT="8090",
                TRANSPARENT_PORT="8443",
            )
            # 0.6.0 >= 0.5.9 -> should skip without calling iptables
            (sentinel_src / "bin" / "VERSION").write_text("0.6.0\n", encoding="utf-8")
            subprocess.run(["bash", "-c", f"{funcs}\nscope_nat_proxy_port_returns"], env=env, check=True)
            self.assertFalse(log_file.exists())

            # 0.5.8 < 0.5.9 -> should invoke legacy cleanup
            (sentinel_src / "bin" / "VERSION").write_text("0.5.8\n", encoding="utf-8")
            subprocess.run(["bash", "-c", f"{funcs}\nscope_nat_proxy_port_returns"], env=env, check=True)
            self.assertTrue(log_file.is_file())
            self.assertIn("-t nat -D GLASSGATE", log_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
