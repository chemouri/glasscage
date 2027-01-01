"""Mechanical architecture & security guards (CI-enforced).

Encodes audit lessons as zero-token mechanical assertions so retired bug
classes cannot silently regress:
- GitHub Actions pinned to immutable 40-char commit SHAs + read-only top-level workflow permissions
- Dockerfiles pin base images by `@sha256:` digest
- CI compiles every git-tracked Python file (`git ls-files '*.py'`), never a stale partial list
- `AGENTS.md` preserves the prompt-injection untrusted-data boundary rule
- No bare unauthenticated `:7900/vnc.html` instructions reintroduced in active scripts/demos
- AGENTS.md repository rules: no attribution trailers, CHANGELOG release == metadata.json
  version, panel/skill paths exist, integration routes through tool-integration, and
  state-changing panel actions refresh the UI (job, or invalidate + state_changed)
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

    def test_powershell_scripts_are_ascii_only(self):
        import subprocess
        res = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "*.ps1"],
            capture_output=True,
            text=True,
            check=False,
        )
        files = [ROOT / ln for ln in res.stdout.splitlines() if ln.strip()]
        if not files:
            files = sorted(ROOT.glob("*.ps1"))
        self.assertTrue(files, "No .ps1 files found to check")
        non_ascii = []
        for f in files:
            raw = f.read_bytes()
            for idx, b in enumerate(raw):
                if b > 0x7F:
                    line = raw[:idx].count(b"\n") + 1
                    non_ascii.append(f"{f.relative_to(ROOT)}:{line} byte=0x{b:02x}")
                    break
        self.assertEqual(
            non_ascii,
            [],
            "PowerShell scripts must be pure ASCII (or UTF-8 with BOM) for Windows PowerShell 5.1",
        )

    def test_host_python_is_39_compatible(self):
        import ast
        host_files = sorted((ROOT / "control-panel").rglob("*.py")) + sorted((ROOT / "scripts").glob("*.py"))
        issues = []
        for p in host_files:
            if "tests" in p.parts:
                continue
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            has_future = any(
                isinstance(n, ast.ImportFrom)
                and n.module == "__future__"
                and any(a.name == "annotations" for a in n.names)
                for n in tree.body
            )
            match_node = getattr(ast, "Match", ())
            for n in ast.walk(tree):
                if match_node and isinstance(n, match_node):
                    issues.append(f"{p.relative_to(ROOT)}:{n.lineno} match/case (3.10+)")
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("isinstance", "issubclass"):
                    if len(n.args) >= 2 and isinstance(n.args[1], ast.BinOp) and isinstance(n.args[1].op, ast.BitOr):
                        issues.append(f"{p.relative_to(ROOT)}:{n.lineno} {n.func.id} X | Y union (3.10+)")
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "zip":
                    if any(k.arg == "strict" for k in n.keywords):
                        issues.append(f"{p.relative_to(ROOT)}:{n.lineno} zip(strict=) (3.10+)")
                if isinstance(n, ast.ImportFrom) and n.module == "tomllib":
                    issues.append(f"{p.relative_to(ROOT)}:{n.lineno} import tomllib (3.11+)")
                if isinstance(n, ast.ImportFrom) and n.module == "enum" and any(a.name == "StrEnum" for a in n.names):
                    issues.append(f"{p.relative_to(ROOT)}:{n.lineno} enum.StrEnum (3.11+)")
                if isinstance(n, ast.Attribute) and n.attr == "UTC":
                    issues.append(f"{p.relative_to(ROOT)}:{n.lineno} datetime.UTC (3.11+)")
            if not has_future:
                for n in ast.walk(tree):
                    for attr in ("annotation", "returns"):
                        ann = getattr(n, attr, None)
                        if ann is not None:
                            for sub in ast.walk(ann):
                                if isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr):
                                    issues.append(
                                        f"{p.relative_to(ROOT)}:{sub.lineno} X | Y annotation without __future__.annotations"
                                    )
        self.assertEqual(issues, [], "Host Python files must stay compatible with Python 3.9+")



class LinkFolderBehaviorTest(unittest.TestCase):
    def test_add_defaults_to_readonly_and_rw_is_opt_in(self) -> None:
        import argparse
        import importlib.util
        import tempfile
        from pathlib import Path
        from unittest import mock

        spec = importlib.util.spec_from_file_location("link_folder_mod", ROOT / "scripts" / "link-folder.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            dc_dir = ws / ".devcontainer"
            links_dir = ws / "links"
            target_ro = ws / "repo-ro"
            target_rw = ws / "repo-rw"
            for d in (dc_dir, links_dir, target_ro, target_rw):
                d.mkdir(parents=True)
            dc_file = dc_dir / "devcontainer.json"
            dc_file.write_text('{\n  "mounts": [\n  ]\n}\n', encoding="utf-8")

            with (
                mock.patch.object(mod, "REPO_ROOT", ws),
                mock.patch.object(mod, "LINKS_DIR", links_dir),
                mock.patch.object(mod, "REGISTRY_PATH", links_dir / "registry.json"),
                mock.patch.object(mod, "DEVCONTAINER_JSON", dc_file),
            ):
                mod.cmd_add(argparse.Namespace(path=str(target_ro), name="ro-link", rw=False))
                mod.cmd_add(argparse.Namespace(path=str(target_rw), name="rw-link", rw=True))
                reg = mod.load_registry()
                by_name = {e["name"]: e for e in reg}
                self.assertTrue(by_name["ro-link"]["ro"])
                self.assertFalse(by_name["rw-link"]["ro"])
                dc_out = dc_file.read_text(encoding="utf-8")
                ro_line = next(ln for ln in dc_out.splitlines() if "target=/links/ro-link" in ln)
                rw_line = next(ln for ln in dc_out.splitlines() if "target=/links/rw-link" in ln)
                self.assertIn(",readonly", ro_line)
                self.assertNotIn(",readonly", rw_line)
                mod.cmd_ro(argparse.Namespace(name="rw-link"))
                dc_out2 = dc_file.read_text(encoding="utf-8")
                rw_line2 = next(ln for ln in dc_out2.splitlines() if "target=/links/rw-link" in ln)
                self.assertIn(",readonly", rw_line2)


class RepoHygieneGuardTest(unittest.TestCase):
    def test_rejects_cert_extensions_and_private_keys(self) -> None:
        import contextlib
        import importlib.util
        import io
        import tempfile
        from pathlib import Path
        from unittest import mock

        spec = importlib.util.spec_from_file_location("hygiene_mod", ROOT / "scripts" / "check-repo-hygiene.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            (fake_root / "leak.pem").write_text("not empty", encoding="utf-8")
            (fake_root / "key.txt").write_text("-----BEGIN " + "OPENSSH PRIVATE KEY-----\nabc\n", encoding="utf-8")
            (fake_root / "cert.txt").write_text("-----BEGIN " + "CERTIFICATE-----\n" + ("A" * 64) + "\n", encoding="utf-8")
            stderr = io.StringIO()
            with (
                mock.patch.object(mod, "ROOT", fake_root),
                mock.patch.object(mod, "git_tracked_files", return_value=["leak.pem", "key.txt", "cert.txt"]),
                contextlib.redirect_stderr(stderr),
            ):
                rc = mod.main()
            self.assertEqual(rc, 1)
            err = stderr.getvalue()
            self.assertIn("leak.pem", err)
            self.assertIn("PEM private key block: key.txt", err)
            self.assertIn("PEM certificate block (do not commit root CAs): cert.txt", err)

if __name__ == "__main__":
    unittest.main()


class RepositoryRuleGuardTests(unittest.TestCase):
    """Enforces the "Changing this repository" rules in AGENTS.md."""

    # Dispatcher actions that only read state; everything else must refresh the UI.
    READ_ONLY_ACTIONS = frozenset({
        "test_egress_domain",
        "get_sentinel_open_url",
        "get_desktop_open_url",
        "get_security_router_open_url",
    })
    REPO_PATH_RE = re.compile(
        r"(?<![\w/.-])((?:skills|docs|scripts|control-panel|\.devcontainer)/[\w./-]+\.(?:md|sh|py|conf|json|yaml))(?![\w/-])"
    )

    def test_agents_md_declares_repository_rules(self):
        text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        for phrase in ("Co-Authored-By", "## [Unreleased]", "tag `vX.Y.Z`",
                       "skills/tool-integration/", "state_changed"):
            self.assertIn(phrase, text, f"AGENTS.md lost the rule mentioning {phrase!r}")

    def test_newest_changelog_release_matches_metadata_version(self):
        import json
        version = json.loads((ROOT / "metadata.json").read_text(encoding="utf-8"))["version"]
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        released = re.findall(r"^## \[(\d+\.\d+\.\d+)\] - \d{4}-\d{2}-\d{2}$", changelog, re.M)
        self.assertTrue(released, "CHANGELOG.md has no released `## [X.Y.Z] - YYYY-MM-DD` section")
        self.assertEqual(released[0], version,
                         "newest CHANGELOG release must equal metadata.json `version`")
        headings = re.findall(r"^## \[([^\]]+)\]", changelog, re.M)
        self.assertLessEqual(headings.count("Unreleased"), 1)
        if "Unreleased" in headings:
            self.assertEqual(headings[0], "Unreleased", "[Unreleased] must sit above every release")

    def test_head_commit_has_no_attribution_trailer(self):
        import subprocess
        if not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        res = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%B"],
                             capture_output=True, text=True, check=False)
        if res.returncode != 0:
            self.skipTest("git log unavailable")
        self.assertNotRegex(res.stdout, re.compile(r"^co-authored-by:", re.I | re.M),
                            "commits must not carry a Co-Authored-By trailer (see AGENTS.md)")

    def test_panel_and_integration_skill_reference_existing_paths(self):
        sources = [ROOT / "control-panel" / "assets" / "app.js"]
        sources += sorted((ROOT / "skills" / "tool-integration").rglob("*.md"))
        missing = []
        for src in sources:
            text = src.read_text(encoding="utf-8")
            for path in set(self.REPO_PATH_RE.findall(text)):
                if not (ROOT / path).exists():
                    missing.append(f"{src.relative_to(ROOT)} -> {path}")
            if src.suffix == ".md":  # relative markdown links inside the skill
                for link in re.findall(r"\]\(([^)#:\s]+)\)", text):
                    if not (src.parent / link).exists():
                        missing.append(f"{src.relative_to(ROOT)} -> {link}")
        self.assertEqual(missing, [], "referenced paths do not exist")

    def test_integrate_tool_blueprint_routes_through_tool_integration_skill(self):
        app = (ROOT / "control-panel" / "assets" / "app.js").read_text(encoding="utf-8")
        block = app.split("id: 'integrate-tool'", 1)
        self.assertEqual(len(block), 2, "the single Integrate a Tool blueprint is gone")
        self.assertIn("skill: 'skills/tool-integration/SKILL.md'", block[1].split("\n    },\n", 1)[0])
        skills = {p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md")}
        self.assertNotIn("desktop-ui-tools", skills, "integration skills are consolidated in tool-integration")

    def test_state_changing_panel_actions_refresh_the_ui(self):
        import ast
        actions_src = (ROOT / "control-panel" / "backend" / "actions.py").read_text(encoding="utf-8")
        server_src = (ROOT / "control-panel" / "devc_panel.py").read_text(encoding="utf-8")
        tree = ast.parse(actions_src)
        dispatcher = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ActionDispatcher")
        problems = []
        for fn in dispatcher.body:
            if not isinstance(fn, ast.FunctionDef) or fn.name.startswith("_") or fn.name in self.READ_ONLY_ACTIONS:
                continue
            body = ast.get_source_segment(actions_src, fn)
            if "self.jobs.start_job(" in body:
                continue  # JobManager invalidates and emits state_changed when the job ends
            if "self.collector.invalidate(" not in body:
                problems.append(f"{fn.name}: neither a job nor invalidates the collector cache")
            route = re.search(
                rf"panel\.actions\.{fn.name}\(.*?\n(.*?)\n\s*return", server_src, re.S)
            if not route or 'broadcast_sse("state_changed"' not in route.group(1):
                problems.append(f"{fn.name}: its POST route does not broadcast state_changed")
        self.assertEqual(problems, [], "add a job, or invalidate + broadcast, or list it as read-only")

    def test_docs_qa_and_local_artifacts_are_gitignored_and_untracked(self):
        import subprocess
        gi = {
            ln.strip()
            for ln in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        }
        for entry in (".agents/", "docs/qa/", "secrets/", "links/", "shared/captures/", "shared/logs/"):
            self.assertIn(entry, gi, f".gitignore must hard-ignore {entry}")
        if not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        res = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "docs/qa", ".agents"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.stdout.strip(), "", "docs/qa/ and .agents/ must never be tracked in git")

    def test_changed_components_bump_metadata_version_on_release(self):
        import fnmatch
        import json
        import subprocess

        if not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        meta = json.loads((ROOT / "metadata.json").read_text(encoding="utf-8"))
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        if re.search(r"^## \[Unreleased\]", changelog, re.M):
            self.skipTest("unreleased changes in progress")
        releases = re.findall(r"^## \[(\d+\.\d+\.\d+)\] - \d{4}-\d{2}-\d{2}$", changelog, re.M)
        if len(releases) < 2:
            self.skipTest("need at least two releases in CHANGELOG.md")
        cur_ver, prev_ver = releases[0], releases[1]
        if meta["version"] != cur_ver:
            self.skipTest("working on unreleased changes")
        prev_tag = f"v{prev_ver}"
        tag_ok = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "-q", "--verify", f"refs/tags/{prev_tag}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if tag_ok.returncode != 0:
            self.skipTest(f"previous release tag {prev_tag} not present in this clone")
        prev_meta_res = subprocess.run(
            ["git", "-C", str(ROOT), "show", f"{prev_tag}:metadata.json"],
            capture_output=True,
            text=True,
            check=False,
        )
        if prev_meta_res.returncode != 0:
            self.skipTest(f"unable to read {prev_tag}:metadata.json")
        prev_meta = json.loads(prev_meta_res.stdout)
        changed_res = subprocess.run(
            ["git", "-C", str(ROOT), "diff", "--name-only", prev_tag],
            capture_output=True,
            text=True,
            check=True,
        )
        changed_files = [ln.strip() for ln in changed_res.stdout.splitlines() if ln.strip()]
        unbumped = []
        for name, comp in meta.get("components", {}).items():
            prev_comp = (prev_meta.get("components") or {}).get(name)
            if not prev_comp:
                continue
            if name == "sentinel":
                cur_sver_p = ROOT / ".devcontainer/sentinel/bin/VERSION"
                prev_sver_res = subprocess.run(
                    ["git", "-C", str(ROOT), "show", f"{prev_tag}:.devcontainer/sentinel/bin/VERSION"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if (
                    prev_sver_res.returncode == 0
                    and cur_sver_p.is_file()
                    and prev_sver_res.stdout.strip() == cur_sver_p.read_text(encoding="utf-8").strip()
                ):
                    continue
            raw_src = re.sub(r"\([^)]*\)", "", comp.get("source", ""))
            patterns = [p.strip() for p in raw_src.split(",") if p.strip()]
            touched = []
            for f in changed_files:
                for pat in patterns:
                    if pat.endswith("/") and f.startswith(pat):
                        touched.append(f)
                        break
                    if "*" in pat and fnmatch.fnmatch(f, pat):
                        touched.append(f)
                        break
                    if f == pat:
                        touched.append(f)
                        break
            if touched and comp.get("version") == prev_comp.get("version"):
                unbumped.append(f"{name} ({comp.get('version')}) touched by {touched[:3]}")
        self.assertEqual(
            unbumped,
            [],
            f"Changed components since {prev_tag} must bump metadata.json components.<name>.version",
        )

    def test_no_bundled_glassgate_ca_and_hygiene_blocks_pem_certs(self):
        self.assertFalse(
            (ROOT / ".devcontainer/sentinel/bin/glassgate-ca.crt").exists(),
            "Bundled maintainer Glassgate/Glasstap root CA must never be shipped in the repo (C-1)",
        )
        self.assertFalse(
            (ROOT / ".devcontainer/sentinel/bin/glasstap-ca.crt").exists(),
            "Bundled maintainer Glasstap root CA must never be shipped in the repo (C-1)",
        )
        dockerfile = (ROOT / ".devcontainer/Dockerfile").read_text(encoding="utf-8")
        self.assertNotIn("glassgate-ca.crt", dockerfile)
        self.assertNotIn("glasstap-ca.crt", dockerfile)
        post_install = (ROOT / ".devcontainer/post_install.py").read_text(encoding="utf-8")
        self.assertNotIn("_ensure_bundled_host_ca_trusted", post_install)
        updater = (ROOT / "scripts/update-glasstap-bin.sh").read_text(encoding="utf-8")
        self.assertNotIn("bundle_host_ca", updater)
        gcage = (ROOT / "scripts/gcage").read_text(encoding="utf-8")
        self.assertNotIn("bundled_ca=", gcage)
        self.assertIn("SHA-256:", gcage)
        hygiene = (ROOT / "scripts/check-repo-hygiene.py").read_text(encoding="utf-8")
        self.assertIn("BEGIN CERTIFICATE", hygiene)

    def test_host_executed_tree_and_git_dir_are_readonly_mounts(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("links", ROOT / "scripts/link-folder.py")
        links = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(links)
        dc = (ROOT / ".devcontainer/devcontainer.json").read_text(encoding="utf-8")
        prebuilt = (ROOT / ".devcontainer/devcontainer.prebuilt.json").read_text(encoding="utf-8")
        for rel in (".devcontainer", ".git", "scripts", "control-panel", "startup.d", "virtual-desktop", "install.sh", "install.ps1"):
            expected = f"source=${{localWorkspaceFolder}}/{rel},target=/workspace/{rel},type=bind,readonly"
            self.assertIn(expected, links.CORE_MOUNTS, f"Missing readonly CORE_MOUNT for {rel}")
            self.assertIn(expected, dc, f"Missing readonly mount in devcontainer.json for {rel}")
            self.assertIn(expected, prebuilt, f"Missing readonly mount in devcontainer.prebuilt.json for {rel}")
        dockerfile = (ROOT / ".devcontainer/Dockerfile").read_text(encoding="utf-8")
        self.assertNotIn("chown -R vscode:vscode /commandhistory /workspace", dockerfile)

    def test_default_push_block_and_readonly_links(self):
        dockerfile = (ROOT / ".devcontainer/Dockerfile").read_text(encoding="utf-8")
        for proto in ("https://", "http://", "ssh://", "git@"):
            self.assertIn(f'url."nopush://".pushInsteadOf "{proto}"', dockerfile)
        link_py = (ROOT / "scripts/link-folder.py").read_text(encoding="utf-8")
        self.assertIn("ro = not args.rw", link_py)
        self.assertIn('"--rw"', link_py)

    def test_devcontainer_name_and_legacy_nat_gate(self):
        dc = (ROOT / ".devcontainer/devcontainer.json").read_text(encoding="utf-8")
        self.assertIn('"name": "Glasscage Sandbox"', dc)
        self.assertNotIn("Claude Code Sandbox", dc)
        sentinel = (ROOT / ".devcontainer/sentinel/sentinel.sh").read_text(encoding="utf-8")
        self.assertIn('version_gt "0.5.9" "$ver"', sentinel)

    def test_remote_installers_are_sha256_pinned(self):
        manifest = ROOT / ".devcontainer/installer-sha256s.txt"
        self.assertTrue(manifest.is_file(), "Missing .devcontainer/installer-sha256s.txt (C-5)")
        helper = ROOT / ".devcontainer/bin/verified-install.sh"
        self.assertTrue(helper.is_file(), "Missing .devcontainer/bin/verified-install.sh (C-5)")
        dockerfile = (ROOT / ".devcontainer/Dockerfile").read_text(encoding="utf-8")
        self.assertNotRegex(dockerfile, r"curl\s+[^\n]*\|\s*(bash|sh)\b")
        self.assertNotRegex(dockerfile, r"sh\s+-c\s+\"\$\(curl\b")
        pinned = {}
        for line in manifest.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            name, digest, _url = line.split(None, 2)
            self.assertRegex(digest, r"^[0-9a-f]{64}$", f"Invalid digest for {name}")
            pinned[name] = digest
        for req in ("claude", "multica", "agy", "devin", "fnm", "kimi", "grok", "kiro", "cursor", "decepticon", "zsh-in-docker"):
            self.assertIn(req, pinned, f"Missing pinned installer digest for {req}")
            self.assertIn(pinned[req], dockerfile, f"Dockerfile missing pinned digest for {req}")
        for ctl in ("scripts/grok-ctl.sh", "scripts/kimi-ctl.sh", "scripts/kiro-ctl.sh", "scripts/cursor-ctl.sh"):
            src = (ROOT / ctl).read_text(encoding="utf-8")
            self.assertNotRegex(src, r"curl\s+[^\n]*\|\s*(bash|sh)\b", f"Unpinned curl|bash in {ctl}")
            self.assertIn("verified-install.sh", src)
        for release_ctl in ("scripts/cliproxy-ctl.sh", "scripts/aistudio2api-ctl.sh", "scripts/geminiweb-ctl.sh", "scripts/rea-ctl.sh"):
            rsrc = (ROOT / release_ctl).read_text(encoding="utf-8")
            self.assertIn("sha256sum -c", rsrc, f"Missing sha256 verification in {release_ctl}")
            self.assertIn("refusing unverified download", rsrc, f"Missing fail-closed digest check in {release_ctl}")

    def test_secrets_dir_not_mounted_into_container(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("links", ROOT / "scripts/link-folder.py")
        links = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(links)
        dc = (ROOT / ".devcontainer/devcontainer.json").read_text(encoding="utf-8")
        prebuilt = (ROOT / ".devcontainer/devcontainer.prebuilt.json").read_text(encoding="utf-8")
        self.assertNotIn("target=/secrets", dc)
        self.assertNotIn("target=/secrets", prebuilt)
        self.assertFalse(any("target=/secrets" in m for m in links.CORE_MOUNTS))
        restore = (ROOT / "scripts/restore-secrets.sh").read_text(encoding="utf-8")
        self.assertIn("--seed", restore)
        gcage = (ROOT / "scripts/gcage").read_text(encoding="utf-8")
        self.assertIn('restore-secrets.sh" --seed', gcage)
        pi = (ROOT / ".devcontainer/post_install.py").read_text(encoding="utf-8")
        self.assertNotIn("/secrets", pi)
        self.assertNotIn("def restore_secret(", pi)

    def test_glassgate_ui_not_bound_to_all_interfaces(self):
        sentinel = (ROOT / ".devcontainer/sentinel/sentinel.sh").read_text(encoding="utf-8")
        self.assertNotIn("--ui-bind 0.0.0.0", sentinel)
        self.assertIn("resolve_ui_bind", sentinel)
        self.assertIn("apply_ui_ingress_guard", sentinel)
        self.assertIn("GLASSTAP_UI", sentinel)
        self.assertIn("/run/glasstap-ui.bind", sentinel)
        sec = (ROOT / "scripts/security-runtime.py").read_text(encoding="utf-8")
        self.assertNotIn("--ui-bind 0.0.0.0", sec)
        self.assertIn("sec_ui_guard", sec)
        inspect_py = (ROOT / "scripts/inspect-glassgate.py").read_text(encoding="utf-8")
        self.assertIn("_resolve_ui_host", inspect_py)

    def test_ci_runs_shellcheck_ruff_and_docker_build(self):
        ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("shellcheck -S warning", ci)
        self.assertIn("ruff check --select E9,F,B", ci)
        self.assertIn("docker-build:", ci)
        self.assertIn("schedule:", ci)

    def test_dockerfile_git_push_block_uses_add(self):
        import os
        import subprocess
        import tempfile
        from pathlib import Path

        dockerfile = (ROOT / ".devcontainer/Dockerfile").read_text(encoding="utf-8")
        schemes = ("https://", "http://", "ssh://", "git+ssh://", "git://", "git@")
        for scheme in schemes:
            expected = f'git config --system --add url."nopush://".pushInsteadOf "{scheme}"'
            self.assertIn(expected, dockerfile, f"Missing --add for pushInsteadOf {scheme} in Dockerfile")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            cfg = p / "system.gitconfig"
            cfg.write_text("", encoding="utf-8")
            repo = p / "repo"
            repo.mkdir()
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(p),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": str(cfg),
            }
            for scheme in schemes:
                subprocess.run(
                    ["git", "config", "--global", "--add", "url.nopush://.pushInsteadOf", scheme],
                    env=env,
                    check=True,
                )
            subprocess.run(["git", "init", "-q", str(repo)], env=env, check=True)
            subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "https://example.com/a/b.git"], env=env, check=True)
            for sample in (
                "https://github.com/org/repo.git",
                "http://example.com/org/repo.git",
                "ssh://git@github.com/org/repo.git",
                "git+ssh://git@github.com/org/repo.git",
                "git://github.com/org/repo.git",
                "git@github.com:org/repo.git",
            ):
                subprocess.run(["git", "-C", str(repo), "remote", "set-url", "origin", sample], env=env, check=True)
                out = subprocess.run(
                    ["git", "-C", str(repo), "remote", "get-url", "--push", "origin"],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip()
                self.assertTrue(out.startswith("nopush://"), f"{sample} resolved push URL to {out!r}")

    def test_sentinel_uses_src_dir_and_default_route_bind(self):
        src = (ROOT / ".devcontainer/sentinel/sentinel.sh").read_text(encoding="utf-8")
        self.assertNotIn("$SENTINEL_DIR/", src, "Undefined $SENTINEL_DIR in sentinel.sh (use $SENTINEL_SRC_DIR)")
        self.assertIn("ip -4 route show default", src, "resolve_ui_bind should prefer default-route dev over VPN tun0")

    def test_mktemp_templates_have_no_trailing_suffix_after_xxxxxx(self):
        """BusyBox/macOS mktemp rejects templates like XXXXXX.json; use mktemp -d + filename."""
        import subprocess
        res = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "*.sh", "scripts/gcage"],
            capture_output=True, text=True, check=False,
        )
        bad = []
        pat = re.compile(r"\bmktemp\b[^\n;|&]*XXXXXX\.[A-Za-z0-9]+")
        for rel in res.stdout.splitlines():
            p = ROOT / rel.strip()
            if not p.is_file():
                continue
            for idx, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                if line.lstrip().startswith("#"):
                    continue
                if pat.search(line):
                    bad.append(f"{rel}:{idx}: {line.strip()}")
        self.assertEqual(bad, [], "mktemp templates must end in XXXXXX (no .ext suffix)")

    def test_link_folder_portable_path_serializes_posix_and_valid_json_on_windows_paths(self):
        """Windows backslash paths under HOME must serialize as POSIX forward slashes and valid JSON."""
        import importlib.util
        import json
        from pathlib import PureWindowsPath
        from unittest import mock

        spec = importlib.util.spec_from_file_location("link_folder_win_mod", ROOT / "scripts" / "link-folder.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        fake_home = PureWindowsPath(r"C:\Users\alice")
        fake_target = PureWindowsPath(r"C:\Users\alice\AppData\Local\Temp\repo")
        with mock.patch.object(mod.Path, "home", return_value=fake_home):
            portable = mod.to_portable_path(fake_target)
        self.assertEqual(portable, "${localEnv:HOME}/AppData/Local/Temp/repo")
        self.assertNotIn("\\", portable)

        # Also prove raw backslashes in an arbitrary non-HOME path serialize as valid JSON
        dumped = json.dumps(r"source=D:\work\repo,target=/links/repo,type=bind,readonly")
        self.assertEqual(json.loads(dumped), r"source=D:\work\repo,target=/links/repo,type=bind,readonly")
