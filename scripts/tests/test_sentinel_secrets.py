"""Unit tests for Glassgate (/var/lib/sentinel) config & env-var backup/restore."""
from __future__ import annotations

import importlib.util
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SentinelSecretsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sync = _load_module("sentinel_env_sync", ROOT / "scripts/sentinel-env-sync.py")
        self.pi = _load_module("post_install_mod", ROOT / ".devcontainer/post_install.py")

    def test_discover_env_vars_from_config_yaml(self) -> None:
        sample_yaml = """
# Comment referencing $IGNORED_COMMENT_VAR
ai:
  decision:
    api_key: ${CUSTOM_DECISION_TOKEN}  # trailing $IGNORED_TRAILING
  llm:
    api_key: $MY_CORP_LLM_KEY
    fallback_key: "sk-literal-not-an-env-var"
    extra_headers:
      X-Api-Key: env:CUSTOM_HDR
      X-Trace: "Bearer ${TRACE_SECRET}"
    credentials_file: $MY_GCP_CREDS
"""
        found = self.sync.discover_env_vars(sample_yaml)
        for expected in (
            "OPENAI_API_KEY",
            "GEMINI_API_KEY",
            "ANTHROPIC_API_KEY",
            "SYSTEMONE_API_KEY",
            "CLOUDFLARE_API_TOKEN",
            "GOOGLE_APPLICATION_CREDENTIALS",
            "GOOGLE_CLOUD_PROJECT",
            "GOOGLE_CLOUD_LOCATION",
            "MY_CORP_LLM_KEY",
            "CUSTOM_DECISION_TOKEN",
            "CUSTOM_HDR",
            "TRACE_SECRET",
            "MY_GCP_CREDS",
        ):
            self.assertIn(expected, found)
        self.assertNotIn("IGNORED_COMMENT_VAR", found)
        self.assertNotIn("IGNORED_TRAILING", found)

    def test_parse_and_format_env_file_round_trip(self) -> None:
        raw = r"""
# comment line
export SIMPLE_KEY=abc_123-:/@.+
QUOTED_SINGLE='has spaces & $dollar and '\''quote'\'''
QUOTED_DOUBLE="has \"quotes\" and \$var and \\slash"
WITH_EQUALS=a=b=c
123_INVALID=nope
BAD-KEY=nope
NO_EQUALS_LINE
"""
        parsed = self.sync.parse_env_file(raw)
        self.assertEqual(parsed["SIMPLE_KEY"], "abc_123-:/@.+")
        self.assertEqual(parsed["QUOTED_SINGLE"], "has spaces & $dollar and 'quote'")
        self.assertEqual(parsed["QUOTED_DOUBLE"], 'has "quotes" and $var and \\slash')
        self.assertEqual(parsed["WITH_EQUALS"], "a=b=c")
        self.assertNotIn("123_INVALID", parsed)
        self.assertNotIn("BAD-KEY", parsed)

        formatted = self.sync.format_env_file(parsed)
        reparsed = self.sync.parse_env_file(formatted)
        self.assertEqual(reparsed, parsed)

    def test_sentinel_sh_loads_env_file_and_respects_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = pathlib.Path(tmp) / "glassgate"
            fake_bin.write_text(
                '#!/bin/bash\nprintf "%s|%s\\n" "${MY_CUSTOM_AI_KEY:-}" "${OVERRIDE_KEY:-}"\n',
                encoding="utf-8",
            )
            fake_bin.chmod(0o755)
            env_file = pathlib.Path(tmp) / "sentinel.env"
            env_file.write_text(
                "# Glassgate test env\n"
                "MY_CUSTOM_AI_KEY='val with spaces & $dollar'\n"
                "OVERRIDE_KEY=from_file\n",
                encoding="utf-8",
            )
            env_file.chmod(0o600)

            base_env = dict(
                os.environ,
                GLASSGATE_BIN=str(fake_bin),
                SENTINEL_CONFIG_DIR=tmp,
                SENTINEL_SHARED_ROOT=tmp + "/shared",
                SENTINEL_ENV_FILE=str(env_file),
                OVERRIDE_KEY="from_caller",
            )
            base_env.pop("MY_CUSTOM_AI_KEY", None)
            # Test via `env` arm (runs without sudo) so it works under non-root CI/test user
            res = subprocess.run(
                ["bash", str(ROOT / ".devcontainer/sentinel/sentinel.sh"), "env"],
                env=base_env,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout.strip(), "val with spaces & $dollar|from_caller")

    def test_post_install_includes_sentinel_paths_and_excludes_token_and_ca(self) -> None:
        # Parse scripts/_secret_paths.sh directly using post_install's regex
        text = (ROOT / "scripts/_secret_paths.sh").read_text(encoding="utf-8")
        pairs = []
        for line in text.splitlines():
            import re
            m = re.match(r'\s*"([^":]+):([^"]+)"\s*$', line)
            if m:
                pairs.append((m.group(1), m.group(2)))
        by_container = dict(pairs)
        for expected in (
            "/var/lib/sentinel/config.yaml",
            "/var/lib/sentinel/sentinel.env",
            "/var/lib/sentinel/semantic_rules.yaml",
            "/var/lib/sentinel/fingerprints.json",
            "/var/lib/sentinel/dissector_rules.json",
            "/var/lib/sentinel/dissectors/",
            "/var/lib/sentinel/protos/",
            "/var/lib/sentinel/templates/",
            "/var/lib/sentinel/creds/",
        ):
            self.assertIn(expected, by_container)
            self.assertTrue(self.pi._is_sentinel_root_path(expected))

        for forbidden in ("ui.token", "ca", "ca/ca.key", "ca/ca.crt", "sub/ca/key.pem"):
            self.assertTrue(
                self.pi._is_forbidden_sentinel_cred(pathlib.Path(forbidden)),
                f"expected forbidden: {forbidden}",
            )
        for allowed in ("google-credentials.json", "vertex-sa.json"):
            self.assertFalse(
                self.pi._is_forbidden_sentinel_cred(pathlib.Path(allowed)),
                f"expected allowed: {allowed}",
            )

    def test_backup_and_restore_contracts(self) -> None:
        backup = (ROOT / "scripts/backup-secrets.sh").read_text(encoding="utf-8")
        restore = (ROOT / "scripts/restore-secrets.sh").read_text(encoding="utf-8")
        self.assertIn(",sentinel}", backup)
        self.assertIn('rm -rf "$stage_dir/ui.token" "$stage_dir/ca"', backup)
        self.assertIn("sentinel-env-sync.py", backup)
        self.assertIn('"/var/lib/sentinel:/workspace/.devcontainer/sentinel/sentinel.sh"', restore)
        self.assertIn('rm -rf "$stage_dir/ui.token" "$stage_dir/ca"', restore)
        self.assertIn("sentinel-env-sync.py", restore)


if __name__ == "__main__":
    unittest.main()
