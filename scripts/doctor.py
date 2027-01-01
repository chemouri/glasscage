#!/usr/bin/env python3
"""Read-only diagnostics for Glasscage prerequisites, shell completions, versions,
security-profile sidecar images, and vendored Glasstap integrity.

Strictly Python 3.9+ stdlib only. Never prints secrets, tokens, or private keys.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _run(args: List[str], *, timeout: float = 6.0) -> Tuple[int, str, str]:
    try:
        res = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", str(exc)


def _check(
    check_id: str,
    category: str,
    label: str,
    status: str,
    detail: str,
    remediation: str = "",
) -> Dict[str, Any]:
    item: Dict[str, Any] = {
        "id": check_id,
        "category": category,
        "label": label,
        "status": status,  # ok | warn | fail | skip
        "detail": detail,
    }
    if remediation:
        item["remediation"] = remediation
    return item


def _parse_semver(value: str) -> Optional[Tuple[int, ...]]:
    m = re.fullmatch(r"v?(\d+(?:\.\d+){1,3})(?:\+[^\s]+)?", (value or "").strip())
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def _is_newer_version(current: str, latest: str) -> bool:
    a = _parse_semver(current)
    b = _parse_semver(latest)
    if a is None or b is None:
        return False
    size = max(len(a), len(b))
    return b + (0,) * (size - len(b)) > a + (0,) * (size - len(a))


def _check_prerequisites() -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []

    if shutil.which("docker"):
        rc, out, err = _run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=8.0)
        if rc == 0 and out:
            checks.append(_check("docker", "prerequisites", "Docker daemon", "ok", f"Running (server {out})"))
        else:
            checks.append(_check(
                "docker", "prerequisites", "Docker daemon", "fail",
                f"Docker CLI found, daemon unreachable ({err or 'exit ' + str(rc)})",
                "Start Docker Engine / Docker Desktop / OrbStack and ensure your user can access the socket.",
            ))
    else:
        checks.append(_check(
            "docker", "prerequisites", "Docker daemon", "fail",
            "docker CLI not found on PATH",
            "Install Docker Engine, Docker Desktop, or OrbStack.",
        ))

    if shutil.which("git"):
        _, out, _ = _run(["git", "--version"])
        checks.append(_check("git", "prerequisites", "Git", "ok", out or "installed"))
    else:
        checks.append(_check("git", "prerequisites", "Git", "fail", "git not found", "Install Git."))

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 9):
        checks.append(_check("python3", "prerequisites", "Python 3.9+", "ok", f"Python {py_ver}"))
    else:
        checks.append(_check(
            "python3", "prerequisites", "Python 3.9+", "fail",
            f"Python {py_ver} is below 3.9",
            "Upgrade to Python 3.9 or newer.",
        ))

    if shutil.which("node"):
        _, out, _ = _run(["node", "--version"])
        m = re.match(r"v?(\d+)", out)
        major = int(m.group(1)) if m else 0
        if major >= 20:
            checks.append(_check("node", "prerequisites", "Node.js 20+", "ok", out or "installed"))
        else:
            checks.append(_check(
                "node", "prerequisites", "Node.js 20+", "warn",
                f"Found {out or 'unknown'} (20+ recommended for @devcontainers/cli)",
                "Upgrade Node.js to 20 LTS or newer.",
            ))
    else:
        checks.append(_check(
            "node", "prerequisites", "Node.js 20+", "warn",
            "node not found on PATH",
            "Install Node.js 20+ and npm (required for @devcontainers/cli).",
        ))

    dc_bin = shutil.which("devcontainer") or (
        str(pathlib.Path.home() / ".local" / "bin" / "devcontainer")
        if (pathlib.Path.home() / ".local" / "bin" / "devcontainer").is_file()
        else None
    )
    if dc_bin:
        _, out, _ = _run([dc_bin, "--version"])
        checks.append(_check("devcontainer", "prerequisites", "Dev Containers CLI", "ok", f"{out or 'installed'} ({dc_bin})"))
    else:
        checks.append(_check(
            "devcontainer", "prerequisites", "Dev Containers CLI", "fail",
            "devcontainer CLI not found",
            "Run: npm install -g @devcontainers/cli",
        ))

    if shutil.which("cosign"):
        _, out, _ = _run(["cosign", "version"])
        ver_line = next((ln.strip() for ln in out.splitlines() if "GitVersion" in ln), out.splitlines()[0] if out else "installed")
        checks.append(_check("cosign", "prerequisites", "Cosign (optional)", "ok", ver_line))
    else:
        checks.append(_check(
            "cosign", "prerequisites", "Cosign (optional)", "skip",
            "Not installed (optional: enables signature verification of prebuilt GHCR images and Glasstap releases)",
            "Install cosign from https://docs.sigstore.dev/cosign/system_config/installation/",
        ))

    return checks


def _check_cli_and_completions(workspace: pathlib.Path) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    home = pathlib.Path.home()
    bin_dir = home / ".local" / "bin"
    expected_bins = ("gcage", "glasscage", "devc")
    missing_bins = [name for name in expected_bins if not (bin_dir / name).exists()]
    on_path = str(bin_dir) in os.environ.get("PATH", "").split(os.pathsep)

    if not missing_bins and on_path:
        checks.append(_check("cli_links", "cli", "CLI symlinks & PATH", "ok", f"gcage, glasscage, devc linked in {bin_dir} and on PATH"))
    elif not missing_bins:
        checks.append(_check(
            "cli_links", "cli", "CLI symlinks & PATH", "warn",
            f"Links exist in {bin_dir}, but {bin_dir} is not on PATH",
            'Add `export PATH="$HOME/.local/bin:$PATH"` to your shell profile.',
        ))
    else:
        checks.append(_check(
            "cli_links", "cli", "CLI symlinks & PATH", "warn",
            f"Missing CLI link(s) in {bin_dir}: {', '.join(missing_bins)}",
            "Run: ./scripts/gcage self-install",
        ))

    bash_comp = home / ".local" / "share" / "bash-completion" / "completions" / "gcage"
    bashrc = home / ".bashrc"
    bashrc_ok = bashrc.is_file() and "# >>> gcage completion >>>" in bashrc.read_text(encoding="utf-8", errors="replace")
    if bash_comp.exists() or bashrc_ok:
        loc = str(bash_comp) if bash_comp.exists() else str(bashrc)
        checks.append(_check("bash_completion", "cli", "Bash auto-completion", "ok", f"Installed ({loc})"))
    else:
        checks.append(_check(
            "bash_completion", "cli", "Bash auto-completion", "warn",
            "Not installed",
            "Run: gcage self-install",
        ))

    zsh_comp = home / ".local" / "share" / "zsh" / "site-functions" / "_gcage"
    zshrc = home / ".zshrc"
    if shutil.which("zsh") or zshrc.is_file():
        if zsh_comp.exists():
            checks.append(_check("zsh_completion", "cli", "Zsh auto-completion", "ok", f"Installed ({zsh_comp})"))
        else:
            checks.append(_check(
                "zsh_completion", "cli", "Zsh auto-completion", "warn",
                "Not installed",
                "Run: gcage self-install",
            ))
    else:
        checks.append(_check("zsh_completion", "cli", "Zsh auto-completion", "skip", "zsh and ~/.zshrc not present"))

    fish_cfg = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or str(home / ".config")) / "fish"
    fish_comp = fish_cfg / "completions" / "gcage.fish"
    if shutil.which("fish") or fish_cfg.is_dir():
        if fish_comp.exists():
            checks.append(_check("fish_completion", "cli", "Fish auto-completion", "ok", f"Installed ({fish_comp})"))
        else:
            checks.append(_check(
                "fish_completion", "cli", "Fish auto-completion", "warn",
                "Not installed",
                "Run: gcage self-install",
            ))
    else:
        checks.append(_check("fish_completion", "cli", "Fish auto-completion", "skip", "fish and ~/.config/fish not present"))

    state_root = pathlib.Path(os.environ.get("XDG_STATE_HOME") or str(home / ".local" / "state"))
    manifest = pathlib.Path(os.environ.get("GCAGE_INTEGRITY_MANIFEST") or str(state_root / "glasscage" / "integrity.sha256"))
    if manifest.is_file():
        lines = manifest.read_text(encoding="utf-8", errors="replace").splitlines()
        header = lines[0] if lines else ""
        if header == f"# repo_root={workspace}":
            bad: List[str] = []
            for ln in lines[1:]:
                if not ln or ln.startswith("#") or "  " not in ln:
                    continue
                exp, rel = ln.split("  ", 1)
                target = workspace / rel
                if not target.is_file():
                    bad.append(f"missing {rel}")
                    break
                actual = hashlib.sha256(target.read_bytes()).hexdigest()
                if actual != exp:
                    bad.append(f"mismatch {rel}")
                    break
            if bad:
                checks.append(_check(
                    "self_integrity", "cli", "CLI self-integrity manifest", "fail",
                    f"Integrity failure: {bad[0]}",
                    "Inspect local changes to scripts/ or control-panel/, then run `gcage self-install` if intentional.",
                ))
            else:
                checks.append(_check("self_integrity", "cli", "CLI self-integrity manifest", "ok", f"Verified ({manifest})"))
        else:
            checks.append(_check(
                "self_integrity", "cli", "CLI self-integrity manifest", "skip",
                f"Manifest targets a different checkout ({header or 'unknown'})",
                "Run `./scripts/gcage self-install` to bind the manifest to this checkout.",
            ))
    else:
        checks.append(_check(
            "self_integrity", "cli", "CLI self-integrity manifest", "warn",
            f"No manifest at {manifest}",
            "Run `./scripts/gcage self-install` to record SHA-256 checksums for host-executed scripts.",
        ))

    return checks


def _check_versions(workspace: pathlib.Path, *, check_updates: bool) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    meta_path = workspace / "metadata.json"
    current = "unknown"
    if meta_path.is_file():
        try:
            current = str(json.loads(meta_path.read_text(encoding="utf-8")).get("version") or "unknown")
        except (OSError, ValueError):
            current = "unknown"
    checks.append(_check("local_version", "version", "Installed Glasscage version", "ok", f"v{current.lstrip('v')}"))

    if not check_updates:
        checks.append(_check(
            "update_check", "version", "Upstream update check", "skip",
            "Skipped (pass --check-updates to query GitHub Releases)",
        ))
        return checks

    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/chemouri/glasscage/releases/latest",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "glasscage-doctor"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            latest = str(json.loads(resp.read().decode("utf-8")).get("tag_name") or "").strip()
        if not latest:
            checks.append(_check("update_check", "version", "Upstream update check", "warn", "No latest release tag returned"))
        elif _is_newer_version(current, latest):
            checks.append(_check(
                "update_check", "version", "Upstream update check", "warn",
                f"Outdated: running v{current.lstrip('v')}, latest is {latest}",
                "Run: gcage update",
            ))
        else:
            checks.append(_check("update_check", "version", "Upstream update check", "ok", f"Up to date ({latest})"))
    except Exception as exc:
        checks.append(_check("update_check", "version", "Upstream update check", "warn", f"Could not query GitHub ({exc})"))
    return checks


def _check_vendored_glasstap(workspace: pathlib.Path) -> List[Dict[str, Any]]:
    bin_dir = workspace / ".devcontainer" / "sentinel" / "bin"
    ver_file = bin_dir / "VERSION"
    if not ver_file.is_file():
        return [_check("vendored_glasstap", "trust", "Vendored Glasstap binaries", "warn", f"Missing {ver_file}")]
    ver = ver_file.read_text(encoding="utf-8").strip()
    bad: List[str] = []
    for arch in ("amd64", "arm64"):
        bp = bin_dir / f"glasstap-linux-{arch}"
        sp = bin_dir / f"glasstap-linux-{arch}.sha256"
        if not bp.is_file() or not sp.is_file():
            bad.append(f"missing {arch} binary or .sha256")
            continue
        expected = sp.read_text(encoding="utf-8").split()[0]
        actual = hashlib.sha256(bp.read_bytes()).hexdigest()
        if actual != expected:
            bad.append(f"sha256 mismatch on {bp.name}")
    if bad:
        return [_check(
            "vendored_glasstap", "trust", "Vendored Glasstap binaries", "fail",
            "; ".join(bad),
            "Refresh binaries via ./scripts/update-glasstap-bin.sh --from-release latest",
        )]
    return [_check("vendored_glasstap", "trust", "Vendored Glasstap binaries", "ok", f"v{ver} (amd64 + arm64 SHA-256 verified)")]


def _check_security_profile_and_container(workspace: pathlib.Path) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []

    dc_path = workspace / ".devcontainer" / "devcontainer.json"
    if dc_path.is_file():
        dc_text = dc_path.read_text(encoding="utf-8", errors="replace")
        has_secrets_mount = "target=/secrets" in dc_text
        required_ro = (".devcontainer", ".git", "scripts", "control-panel", "startup.d", "virtual-desktop")
        missing_ro = [
            rel for rel in required_ro
            if f"target=/workspace/{rel},type=bind,readonly" not in dc_text
        ]
        if has_secrets_mount or missing_ro:
            detail_parts = []
            if has_secrets_mount:
                detail_parts.append("target=/secrets mount present")
            if missing_ro:
                detail_parts.append(f"missing :ro overlays for {', '.join(missing_ro)}")
            checks.append(_check(
                "mount_boundary", "security", "Container read-only trust boundary", "fail",
                "; ".join(detail_parts),
                "Restore read-only overlays and remove /secrets mount in .devcontainer/devcontainer.json.",
            ))
        else:
            checks.append(_check("mount_boundary", "security", "Container read-only trust boundary", "ok", "Host-executed paths mounted :ro; no /secrets mount"))

    # Container running state
    rc, cid, _ = _run(["docker", "ps", "-q", "--filter", f"label=devcontainer.local_folder={workspace}"], timeout=6.0)
    if rc == 0 and cid:
        short_cid = cid.splitlines()[0][:12]
        checks.append(_check("workspace_container", "container", "Workspace container", "ok", f"Running ({short_cid})"))
    else:
        checks.append(_check(
            "workspace_container", "container", "Workspace container", "skip",
            "Not running",
            "Start with: gcage up",
        ))

    # Security sidecar & router checks (read-only via security-runtime.py)
    sec_rt_path = workspace / "scripts" / "security-runtime.py"
    if sec_rt_path.is_file() and shutil.which("docker"):
        try:
            spec = importlib.util.spec_from_file_location("gcage_security_runtime", sec_rt_path)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                helper_img = getattr(mod, "HELPER_IMAGE", "")
                if helper_img:
                    h_rc, _, _ = _run(["docker", "image", "inspect", helper_img], timeout=5.0)
                    if h_rc == 0:
                        checks.append(_check("sec_helper_image", "security", "Security routing helper image", "ok", f"{helper_img} built"))
                    else:
                        checks.append(_check(
                            "sec_helper_image", "security", "Security routing helper image", "warn",
                            f"{helper_img} not built (needed for security profile containers)",
                            "Run `gcage security-tool openhack start` or `gcage security-tool strix start` to build it.",
                        ))
                r_rc, r_state, _ = _run(["docker", "inspect", "-f", "{{.State.Running}}", "gcage-sec-router"], timeout=5.0)
                if r_rc == 0 and r_state == "true":
                    checks.append(_check("sec_router", "security", "Security egress router", "ok", "gcage-sec-router running"))
                elif r_rc == 0:
                    checks.append(_check(
                        "sec_router", "security", "Security egress router", "warn",
                        "gcage-sec-router exists but is stopped",
                        "Run: gcage security-tool router start",
                    ))
                else:
                    checks.append(_check(
                        "sec_router", "security", "Security egress router", "skip",
                        "Not provisioned (optional security profile)",
                        "Run: gcage security-tool router start",
                    ))
                # Read-only drift check if security-runtime exposes check_drift
                drift_fn = getattr(mod, "check_drift", None)
                if callable(drift_fn):
                    drifts = drift_fn(workspace)
                    if drifts:
                        checks.append(_check(
                            "sec_drift", "security", "Security runtime drift", "warn",
                            "; ".join(str(d) for d in drifts[:5]),
                            "Run: gcage security-tool status",
                        ))
                    else:
                        checks.append(_check("sec_drift", "security", "Security runtime drift", "ok", "No drift detected"))
        except Exception as exc:
            checks.append(_check("sec_runtime", "security", "Security runtime checks", "warn", f"Skipped ({exc})"))

    host_ca_glasstap = pathlib.Path.home() / ".config" / "glasstap" / "creds" / "ca" / "ca.crt"
    host_ca_legacy = pathlib.Path.home() / ".config" / "glassgate" / "creds" / "ca" / "ca.crt"
    if host_ca_glasstap.is_file():
        checks.append(_check("host_ca", "trust", "Host Glasstap Root CA", "ok", str(host_ca_glasstap)))
    elif host_ca_legacy.is_file():
        checks.append(_check(
            "host_ca", "trust", "Host Glasstap Root CA", "warn",
            f"Legacy Glassgate CA found at {host_ca_legacy}",
            "Upgrade host proxy to Glasstap and run `gtap ca install`.",
        ))
    else:
        checks.append(_check("host_ca", "trust", "Host Glasstap Root CA", "skip", "No host-side Glasstap CA present (container generates its own)"))

    return checks


def run_doctor(workspace: pathlib.Path, *, check_updates: bool = False) -> Dict[str, Any]:
    ws = workspace.resolve()
    checks: List[Dict[str, Any]] = []
    checks.extend(_check_prerequisites())
    checks.extend(_check_cli_and_completions(ws))
    checks.extend(_check_versions(ws, check_updates=check_updates))
    checks.extend(_check_vendored_glasstap(ws))
    checks.extend(_check_security_profile_and_container(ws))

    counts = {"ok": 0, "warn": 0, "fail": 0, "skip": 0}
    for c in checks:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    overall = "fail" if counts["fail"] > 0 else ("warn" if counts["warn"] > 0 else "ok")
    return {
        "workspace": str(ws),
        "status": overall,
        "summary": counts,
        "checks": checks,
    }


def format_report(report: Dict[str, Any]) -> str:
    marks = {"ok": "[OK]  ", "warn": "[WARN]", "fail": "[FAIL]", "skip": "[SKIP]"}
    lines: List[str] = [
        f"Glasscage Doctor — {report['workspace']}",
        "",
    ]
    current_cat = ""
    for c in report["checks"]:
        if c["category"] != current_cat:
            current_cat = c["category"]
            lines.append(f"== {current_cat.title()} ==")
        mark = marks.get(c["status"], "[?]")
        lines.append(f"  {mark} {c['label']}: {c['detail']}")
        if c.get("remediation") and c["status"] in ("warn", "fail"):
            lines.append(f"         Fix: {c['remediation']}")
    s = report["summary"]
    lines.append("")
    lines.append(f"Summary: {s['ok']} ok, {s['warn']} warn, {s['fail']} fail, {s['skip']} skip  (overall: {report['status'].upper()})")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=pathlib.Path, default=ROOT)
    parser.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON report")
    parser.add_argument("--check-updates", action="store_true", help="Query GitHub Releases for newer Glasscage version")
    args = parser.parse_args(argv)

    report = run_doctor(args.workspace, check_updates=args.check_updates)
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print(format_report(report))
    return 1 if report["summary"]["fail"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
