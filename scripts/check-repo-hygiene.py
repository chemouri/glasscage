#!/usr/bin/env python3
"""Repository hygiene guard for CI and pre-publish verification.

Checks:
1. No personal `/links/` bind mounts hardcoded in `.devcontainer/devcontainer.json`.
2. No tracked files under gitignored runtime dirs (`secrets/`, `links/`, `shared/captures/`, `shared/logs/`).
3. No local override files committed (`.devcontainer/brand.local.env`, `.devcontainer/tools.local.env`).
4. Landing site (`docs/site/`) has zero external CDN/font/script links and all local asset paths exist.
"""
from __future__ import annotations

import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def git_tracked_files() -> list[str]:
    res = subprocess.run(
        ["git", "ls-files"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return []
    return [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]


def main() -> int:
    errors: list[str] = []

    # 1. devcontainer.json must not hardcode personal /links/ mounts
    dc = ROOT / ".devcontainer" / "devcontainer.json"
    if dc.is_file():
        dc_text = dc.read_text(encoding="utf-8", errors="replace")
        if re.search(r"target=/links/", dc_text):
            errors.append(".devcontainer/devcontainer.json contains a hardcoded target=/links/ personal bind mount")

    # 2. No tracked secrets / captures / local overrides / private QA reports
    forbidden_prefixes = (
        "secrets/",
        "links/",
        "shared/captures/",
        "shared/logs/",
        "docs/qa/",
        "qa-report/",
        ".agents/",
        "var/",
        "openspec/",
    )
    forbidden_exact = {
        ".devcontainer/brand.local.env",
        ".devcontainer/tools.local.env",
        ".devcontainer/claude-version",
        "AGENTS.local.md",
        "CLAUDE.local.md",
    }
    forbidden_cert_exts = (".crt", ".pem", ".key", ".p12", ".pfx")
    pem_cert_re = re.compile(rb"-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]{40,}")
    priv_key_re = re.compile(rb"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----")
    for f in git_tracked_files():
        if (
            any(f.startswith(p) for p in forbidden_prefixes)
            or f in forbidden_exact
            or f.endswith(".local.env")
            or f.endswith(".local.md")
            or re.match(r"(?:^|/)pi-session-.*\.html$", f)
        ):
            errors.append(f"Forbidden host-specific/sensitive file is tracked in git: {f}")
        if f.lower().endswith(forbidden_cert_exts):
            errors.append(f"Tracked certificate/key file is forbidden (generate locally at runtime): {f}")
        p = ROOT / f
        if p.is_file() and p.stat().st_size < 2_000_000:
            raw = p.read_bytes()
            if pem_cert_re.search(raw):
                errors.append(f"Tracked file contains a PEM certificate block (do not commit root CAs): {f}")
            if priv_key_re.search(raw):
                errors.append(f"Tracked file contains a PEM private key block: {f}")

    gitignore_path = ROOT / ".gitignore"
    if gitignore_path.is_file():
        gi_lines = {ln.strip() for ln in gitignore_path.read_text(encoding="utf-8").splitlines()}
        for required in (".agents/", "docs/qa/", "secrets/", "links/", "shared/captures/", "shared/logs/"):
            if required not in gi_lines:
                errors.append(f".gitignore is missing required hard-ignore entry: {required}")

    # 3. Verify docs/site/ offline integrity (including panel-demo)
    site_dir = ROOT / "docs" / "site"
    for html_file in sorted(site_dir.rglob("*.html")) if site_dir.is_dir() else []:
        html_text = html_file.read_text(encoding="utf-8", errors="replace")
        rel_html = html_file.relative_to(ROOT)
        for tag_re, label in [
            (r'<script[^>]+src=["\'](https?:|//)', "external script"),
            (r'<img[^>]+src=["\'](https?:|//)', "external image"),
        ]:
            if re.search(tag_re, html_text, re.I):
                errors.append(f"{rel_html} contains {label} (must be 100% offline)")
        for m_link in re.finditer(r'<link\b[^>]*href=["\'](https?:|//)[^"\']*["\'][^>]*>', html_text, re.I):
            if re.search(r'\brel=["\']canonical["\']', m_link.group(0), re.I):
                continue
            errors.append(f"{rel_html} contains external stylesheet/font link (must be 100% offline)")
        for m in re.finditer(r'(?:src|href)=["\']([^"\'#?]+)["\']', html_text):
            ref = m.group(1)
            if ref.startswith(("http://", "https://", "mailto:", "data:", "#")):
                continue
            target = (html_file.parent / ref).resolve()
            if not target.is_file():
                errors.append(f"{rel_html} references missing local asset: {ref}")

    if errors:
        print("[hygiene] FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("[hygiene] OK — devcontainer mounts, tracked files, and offline site assets verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
