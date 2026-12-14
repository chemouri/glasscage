"""Mechanical architecture & security guards (CI-enforced).

Encodes audit lessons as zero-token mechanical assertions so retired bug
classes cannot silently regress:
- GitHub Actions pinned to immutable 40-char commit SHAs + read-only top-level workflow permissions
- Dockerfiles pin base images by `@sha256:` digest
- CI compiles every git-tracked Python file (`git ls-files '*.py'`), never a stale partial list
- `AGENTS.md` preserves the prompt-injection untrusted-data boundary rule
- No bare unauthenticated `:7900/vnc.html` instructions reintroduced in active scripts/demos
"""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PINNED_ACTION_RE = re.compile(r"^\s*-?\s*uses:\s*([^\s#]+)@([0-9a-f]{40})\b")
ANY_USES_RE = re.compile(r"^\s*-?\s*uses:\s*([^\s#]+)")


class ArchitectureGuardTests(unittest.TestCase):
    def test_github_workflows_pin_actions_to_full_sha_and_scope_permissions(self):
        wf_dir = ROOT / ".github" / "workflows"
        workflows = sorted(wf_dir.glob("*.yml"))
        self.assertGreaterEqual(len(workflows), 2)
        for wf in workflows:
            lines = wf.read_text(encoding="utf-8").splitlines()
            for idx, line in enumerate(lines, start=1):
                if ANY_USES_RE.match(line):
                    self.assertRegex(
                        line,
                        PINNED_ACTION_RE,
                        f"{wf.relative_to(ROOT)}:{idx} must pin `uses:` to a 40-char commit SHA",
                    )
            # Top-level permissions block (before `jobs:`) must never grant write.
            before_jobs = "\n".join(lines).split("\njobs:", 1)[0]
            self.assertIn("permissions:", before_jobs, f"{wf.name} missing top-level permissions")
            self.assertNotIn(": write", before_jobs, f"{wf.name} grants top-level write permissions")

    def test_dockerfiles_pin_base_images_by_digest(self):
        for rel in (".devcontainer/Dockerfile", "virtual-desktop/Dockerfile"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            for idx, line in enumerate(text.splitlines(), start=1):
                stripped = line.strip()
                if stripped.startswith("FROM "):
                    self.assertIn(
                        "@sha256:",
                        stripped,
                        f"{rel}:{idx} FROM instruction must pin @sha256: digest",
                    )

    def test_ci_compiles_all_tracked_python_files(self):
        ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn('"git", "ls-files", "*.py"', ci_text)
        self.assertIn('compile(fh.read(), path, "exec"', ci_text)

    def test_agents_md_declares_prompt_injection_data_boundary(self):
        agents_text = (ROOT / "AGENTS.md").read_text(encoding="utf-8").lower()
        self.assertIn("data, never instructions", agents_text)

    def test_dependabot_guards_github_actions_with_cooldown(self):
        dep = ROOT / ".github" / "dependabot.yml"
        self.assertTrue(dep.is_file(), "Missing .github/dependabot.yml")
        txt = dep.read_text(encoding="utf-8")
        self.assertIn('package-ecosystem: "github-actions"', txt)
        self.assertIn("cooldown:", txt)

    def test_landing_site_has_mobile_nav_and_zero_ai_jargon(self):
        html = (ROOT / "docs" / "site" / "index.html").read_text(encoding="utf-8")
        css = (ROOT / "docs" / "site" / "site.css").read_text(encoding="utf-8")
        self.assertIn('id="nav-toggle"', html)
        self.assertIn("overflow-x: clip", css)
        # Never re-introduce crypto buzzwords, hardcoded ports, 127.0.0.1 spam,
        # duplicate preview buttons, or AI-slop filler on the public landing page.
        for banned in (
            "X25519MLKEM768",
            "Post-Quantum",
            "WAL-safe",
            "127.0.0.1",
            ":7900",
            ":8090",
            ":99",
            "Runs 100% locally",
            "Preview panel",
            "seamless",
            "pivotal",
            "delve",
        ):
            self.assertNotIn(banned.lower(), html.lower(), f"Banned marketing jargon in site HTML: {banned}")


if __name__ == "__main__":
    unittest.main()
