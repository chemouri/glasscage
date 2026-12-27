"""Static and unit checks for the opt-in REA (security profile) integration and X11 orphan reaper."""

import json
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]


class ReaIntegrationTests(unittest.TestCase):
    def test_profile_and_tool_switch_wiring(self):
        tools_env = (ROOT / ".devcontainer" / "tools.env").read_text(encoding="utf-8")
        self.assertIn("INSTALL_REA=0", tools_env)

        tools_sh = (ROOT / "scripts" / "_tools.sh").read_text(encoding="utf-8")
        self.assertIn(" openhack rea sentinel)", tools_sh)

        sec_profile = json.loads((ROOT / ".devcontainer" / "profiles" / "security.json").read_text(encoding="utf-8"))
        self.assertIn("rea", sec_profile["include"])

        default_profile = json.loads((ROOT / ".devcontainer" / "profiles" / "default.json").read_text(encoding="utf-8"))
        self.assertIn("rea", default_profile["exclude"])

        dc = (ROOT / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8")
        self.assertIn('"INSTALL_REA": "${localEnv:INSTALL_REA:0}"', dc)
        self.assertIn('"REA_VERSION": "${localEnv:REA_VERSION:}"', dc)

    def test_egress_rule_and_secret_paths(self):
        egress = yaml.safe_load((ROOT / ".devcontainer" / "sentinel" / "egress.yaml").read_text(encoding="utf-8"))
        services = {s["name"]: s for s in egress["services"]}
        self.assertIn("rea", services)
        rea = services["rea"]
        self.assertTrue(rea["enabled"])
        self.assertIn("rea", rea["match"]["processes"])
        self.assertIn("Hopper", rea["match"]["processes"])
        for host in ("registry.npmjs.org", "www.hopperapp.com", "github.com", "api.adoptium.net"):
            self.assertIn(host, rea["allowed_domains"])

        secret_lines = "\n".join(
            ln for ln in (ROOT / "scripts" / "_secret_paths.sh").read_text(encoding="utf-8").splitlines()
            if not ln.strip().startswith("#")
        )
        self.assertIn('"/home/vscode/.config/rea/:rea/config/"', secret_lines)
        self.assertNotIn("/opt/hopper", secret_lines)
        self.assertNotIn("/opt/rea-pwntools", secret_lines)

    def test_ctl_dockerfile_panel_and_docs(self):
        ctl = (ROOT / "scripts" / "rea-ctl.sh").read_text(encoding="utf-8")
        for needle in (
            "pwntools==4.15.0",
            "pyelftools==0.33",
            "unicorn==2.1.2",
            "install_kuna",
            "musl.tar.gz",
            "LICENSE",
            "NOTICE",
            "REA_KUNA_COMMAND",
            "install_ghidra",
            "install_jadx",
            "JADX_SHA256=",
            "cmd_update()",
            "cmd_provider_install()",
        ):
            self.assertIn(needle, ctl)

        hook = (ROOT / "startup.d" / "44-rea.sh").read_text(encoding="utf-8")
        self.assertIn("tool_skip_if_disabled rea", hook)
        self.assertIn("/workspace/scripts/rea-ctl.sh ensure", hook)

        df = (ROOT / ".devcontainer" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("ARG INSTALL_REA=0", df)
        self.assertIn("ARG KUNA_VERSION=", df)
        self.assertIn("/opt/rea-pwntools", df)
        self.assertIn("/opt/kuna/kuna", df)
        self.assertIn("REA_PWNTOOLS_PYTHON=/opt/rea-pwntools/bin/python", df)
        self.assertIn("REA_KUNA_COMMAND=/opt/kuna/kuna", df)
        # Regression guards:
        # 1. REA_PWNTOOLS_PYTHON is an env var, never a `rea config` key.
        # 2. ensure() auto-heals stale/missing MCP registrations after rebuilds.
        # 3. provider-install keeps agent MCP configs refreshed.
        self.assertNotIn('rea config --set "REA_PWNTOOLS_PYTHON', df)
        self.assertNotIn('persist_rea_setting "REA_PWNTOOLS_PYTHON"', ctl)
        self.assertNotIn('config --get REA_PWNTOOLS_PYTHON', ctl)
        self.assertIn("mcp_registrations_drifted()", ctl)
        self.assertIn("refresh_mcp_registrations()", ctl)

        versions = (ROOT / "control-panel" / "backend" / "versions.py").read_text(encoding="utf-8")
        self.assertIn("'rea'", versions)
        self.assertIn("'rea-agents'", versions)

        collectors = (ROOT / "control-panel" / "backend" / "collectors.py").read_text(encoding="utf-8")
        self.assertIn('"id": "rea"', collectors)
        self.assertIn('"category": "security"', collectors)

        rea_doc = (ROOT / "docs" / "references" / "rea.md").read_text(encoding="utf-8")
        self.assertIn("## Quick Start", rea_doc)
        self.assertIn("gcage rea provider-install kuna", rea_doc)
        self.assertIn("gcage exec rea config --set REA_IDA_MCP_CONFIG=", rea_doc)

        rea_skill = (ROOT / "skills" / "rea" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: rea", rea_skill)
        self.assertIn("description: Use when", rea_skill)

    def test_display_ctl_list_and_clean_orphans(self):
        dctl = (ROOT / "virtual-desktop" / "bin" / "display-ctl.sh").read_text(encoding="utf-8")
        self.assertIn("cmd_list()", dctl)
        self.assertIn("cmd_clean_orphans()", dctl)
        self.assertIn('list)       cmd_list ;;', dctl)
        self.assertIn('clean-orphans) shift; cmd_clean_orphans "$@" ;;', dctl)
        # Never touch managed :99 display
        self.assertIn('[ "$disp" = "$managed" ] && continue', dctl)
        self.assertIn('[ "$ppid" = "1" ] ||', dctl)


if __name__ == "__main__":
    unittest.main()
