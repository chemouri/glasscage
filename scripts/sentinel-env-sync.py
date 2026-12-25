#!/usr/bin/env python3
"""Glassgate (Sentinel) environment variable discovery, snapshot, and restore.

Keeps custom AI / runtime environment variables (referenced from
/var/lib/sentinel/config.yaml or saved in /var/lib/sentinel/sentinel.env)
synced across `gcage backup-secrets` and `gcage restore-secrets` without ever
printing secret values or touching ui.token / ca/.

Strictly Python 3.9+ stdlib only.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
from typing import Dict, Iterable, List, Optional, Set, Tuple

DEFAULT_GLASSGATE_AI_VARS: Tuple[str, ...] = (
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "ANTHROPIC_API_KEY",
    "SYSTEMONE_API_KEY",
    "CLOUDFLARE_API_TOKEN",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
)

KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SAFE_VAL_RE = re.compile(r"^[A-Za-z0-9._:/@+-]+$")
ENV_REF_RE = re.compile(
    r"(?:\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)|\benv:([A-Za-z_][A-Za-z0-9_]*))"
)

CONTAINER_CONFIG_YAML = "/var/lib/sentinel/config.yaml"
CONTAINER_ENV_FILE = "/var/lib/sentinel/sentinel.env"
CONTAINER_GCP_CREDS = "/var/lib/sentinel/creds/google-credentials.json"
ENV_HEADER = "# Glassgate (Sentinel) environment snapshot — mode 0600, never commit\n"


def _strip_yaml_comment(line: str) -> str:
    """Strip unquoted `# ...` comment from a YAML line."""
    in_sq = False
    in_dq = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_dq and ch == "\\":
            escaped = True
            continue
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif ch == "#" and not in_sq and not in_dq:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx]
    return line


def discover_env_vars(config_yaml_text: str) -> Set[str]:
    """Return default Glassgate AI env vars plus any $VAR/${VAR}/env:VAR in config.yaml."""
    found: Set[str] = set(DEFAULT_GLASSGATE_AI_VARS)
    if not config_yaml_text:
        return found
    for raw_line in config_yaml_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        clean = _strip_yaml_comment(raw_line)
        if ":" not in clean:
            continue
        _, _, val_part = clean.partition(":")
        val = val_part.strip()
        if not val:
            continue
        # Only inspect scalar values (ignore block indicators or empty quotes).
        if val in ("|", ">", "|-", ">-", "|+", ">+"):
            continue
        for m in ENV_REF_RE.finditer(val):
            name = m.group(1) or m.group(2) or m.group(3)
            if name and KEY_RE.fullmatch(name):
                found.add(name)
    return found


def parse_env_file(text: str) -> Dict[str, str]:
    """Parse KEY=VALUE env file safely without eval or shell execution."""
    out: Dict[str, str] = {}
    if not text:
        return out
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        if not KEY_RE.fullmatch(key):
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
            val = val[1:-1].replace("'\\''", "'")
        elif len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            inner = val[1:-1]
            # Unescape \", \\, \$ in a single pass
            buf: List[str] = []
            i = 0
            while i < len(inner):
                if inner[i] == "\\" and i + 1 < len(inner) and inner[i + 1] in ('"', "\\", "$"):
                    buf.append(inner[i + 1])
                    i += 2
                else:
                    buf.append(inner[i])
                    i += 1
            val = "".join(buf)
        out[key] = val
    return out


def format_env_file(values: Dict[str, str]) -> str:
    """Format env dict deterministically with safe quoting."""
    lines: List[str] = [ENV_HEADER.rstrip("\n")]
    for key in sorted(values.keys()):
        if not KEY_RE.fullmatch(key):
            continue
        raw = str(values[key]).replace("\r", "").replace("\n", "")
        if not raw:
            continue
        if SAFE_VAL_RE.fullmatch(raw):
            lines.append(f"{key}={raw}")
        else:
            escaped = raw.replace("'", "'\\''")
            lines.append(f"{key}='{escaped}'")
    return "\n".join(lines) + "\n"


def _is_forbidden_creds_path(p: str) -> bool:
    norm = os.path.normpath(p)
    if norm == "/var/lib/sentinel/creds/ui.token" or os.path.basename(norm) == "ui.token":
        return True
    if norm == "/var/lib/sentinel/creds/ca" or norm.startswith("/var/lib/sentinel/creds/ca/"):
        return True
    if "/creds/ca/" in norm or norm.endswith("/creds/ca"):
        return True
    return False


def _docker_read_file(container: str, path: str, *, timeout: float = 5.0) -> Optional[str]:
    try:
        res = subprocess.run(
            ["docker", "exec", "-u", "0", container, "cat", path],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        if res.returncode == 0:
            return res.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _docker_read_bytes(container: str, path: str, *, timeout: float = 5.0) -> Optional[bytes]:
    try:
        res = subprocess.run(
            ["docker", "exec", "-u", "0", container, "cat", path],
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        if res.returncode == 0 and res.stdout:
            return res.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _docker_file_exists(container: str, path: str, *, timeout: float = 4.0) -> bool:
    try:
        res = subprocess.run(
            ["docker", "exec", "-u", "0", container, "test", "-f", path],
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _docker_inspect_env(container: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        res = subprocess.run(
            ["docker", "inspect", container, "--format", "{{json .Config.Env}}"],
            capture_output=True,
            text=True,
            timeout=4.0,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            items = json.loads(res.stdout.strip())
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, str) and "=" in item:
                        k, _, v = item.partition("=")
                        if KEY_RE.fullmatch(k) and v:
                            out[k] = v
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return out


def _docker_vscode_login_env(container: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        res = subprocess.run(
            ["docker", "exec", "-u", "vscode", container, "bash", "-lc", "env -0"],
            capture_output=True,
            timeout=4.0,
            check=False,
        )
        if res.returncode == 0 and res.stdout:
            for chunk in res.stdout.split(b"\x00"):
                if b"=" not in chunk:
                    continue
                k_b, _, v_b = chunk.partition(b"=")
                k = k_b.decode("utf-8", errors="ignore")
                v = v_b.decode("utf-8", errors="replace")
                if KEY_RE.fullmatch(k) and v:
                    out[k] = v
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def _atomic_write_0600(dest: pathlib.Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".sentinel-sync-", dir=str(dest.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, str(dest))
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _write_container_file_0600(container: str, dest_path: str, data: bytes) -> None:
    dest_dir = os.path.dirname(dest_path)
    cmd = [
        "docker", "exec", "-u", "0", "-i", container,
        "sh", "-c",
        (
            'mkdir -p /var/lib/sentinel "$1" && '
            'chmod 700 /var/lib/sentinel "$1" && '
            'tmp="$1/.sync.tmp.$$" && '
            'umask 077 && cat > "$tmp" && '
            'chown 0:0 "$tmp" && chmod 600 "$tmp" && '
            'mv "$tmp" "$2"'
        ),
        "sh",
        dest_dir,
        dest_path,
    ]
    res = subprocess.run(cmd, input=data, capture_output=True, timeout=10.0, check=False)
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Failed to write {dest_path} in {container}: {err}")


def _extract_credentials_file_from_yaml(config_yaml: str) -> Optional[str]:
    for raw_line in config_yaml.splitlines():
        clean = _strip_yaml_comment(raw_line).strip()
        m = re.match(r"^credentials_file\s*:\s*(.+)$", clean)
        if m:
            val = m.group(1).strip().strip('"').strip("'")
            if val and not val.startswith("$") and not val.startswith("env:"):
                return val
    return None


def cmd_snapshot(args: argparse.Namespace) -> int:
    secrets_dir = pathlib.Path(args.secrets_dir)
    sentinel_dir = secrets_dir / "sentinel"
    host_env_path = sentinel_dir / "sentinel.env"

    config_yaml = _docker_read_file(args.container, CONTAINER_CONFIG_YAML) or ""
    container_env_text = _docker_read_file(args.container, CONTAINER_ENV_FILE) or ""
    container_env = parse_env_file(container_env_text)

    host_env: Dict[str, str] = {}
    if host_env_path.is_file():
        try:
            host_env = parse_env_file(host_env_path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            host_env = {}

    target_keys: Set[str] = discover_env_vars(config_yaml) | set(container_env.keys()) | set(host_env.keys())

    # Priority: lowest -> highest
    # 1. existing host secrets/sentinel/sentinel.env
    # 2. host shell os.environ
    # 3. container docker inspect Config.Env + container vscode login shell env
    # 4. container /var/lib/sentinel/sentinel.env
    merged: Dict[str, str] = {}

    def _overlay(source: Dict[str, str]) -> None:
        for k in target_keys:
            v = source.get(k)
            if v:
                merged[k] = v

    _overlay(host_env)
    _overlay(dict(os.environ))
    _overlay(_docker_inspect_env(args.container))
    _overlay(_docker_vscode_login_env(args.container))
    _overlay(container_env)

    # Optionally snapshot GOOGLE_APPLICATION_CREDENTIALS (or credentials_file) JSON
    gcp_path = merged.get("GOOGLE_APPLICATION_CREDENTIALS") or _extract_credentials_file_from_yaml(config_yaml)
    if gcp_path and gcp_path.endswith(".json") and not _is_forbidden_creds_path(gcp_path):
        gcp_bytes: Optional[bytes] = None
        if not gcp_path.startswith("/var/lib/sentinel/creds/"):
            p_host = pathlib.Path(gcp_path)
            if p_host.is_file():
                try:
                    gcp_bytes = p_host.read_bytes()
                except OSError:
                    gcp_bytes = None
            elif _docker_file_exists(args.container, gcp_path):
                gcp_bytes = _docker_read_bytes(args.container, gcp_path)
        if gcp_bytes:
            dest_gcp = sentinel_dir / "creds" / "google-credentials.json"
            _atomic_write_0600(dest_gcp, gcp_bytes)
            if "GOOGLE_APPLICATION_CREDENTIALS" in merged:
                merged["GOOGLE_APPLICATION_CREDENTIALS"] = CONTAINER_GCP_CREDS

    if not merged:
        return 0

    formatted = format_env_file(merged).encode("utf-8")
    _atomic_write_0600(host_env_path, formatted)
    names = ", ".join(sorted(merged.keys()))
    print(f"  synced sentinel/sentinel.env ({len(merged)} var(s): {names})")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    secrets_dir = pathlib.Path(args.secrets_dir)
    sentinel_dir = secrets_dir / "sentinel"
    host_cfg_path = sentinel_dir / "config.yaml"
    host_env_path = sentinel_dir / "sentinel.env"

    if host_cfg_path.is_file():
        try:
            config_yaml = host_cfg_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            config_yaml = ""
    else:
        config_yaml = _docker_read_file(args.container, CONTAINER_CONFIG_YAML) or ""

    container_env_text = _docker_read_file(args.container, CONTAINER_ENV_FILE) or ""
    container_env = parse_env_file(container_env_text)

    snapshot_env: Dict[str, str] = {}
    if host_env_path.is_file():
        try:
            snapshot_env = parse_env_file(host_env_path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            snapshot_env = {}

    target_keys: Set[str] = discover_env_vars(config_yaml) | set(snapshot_env.keys()) | set(container_env.keys())

    merged: Dict[str, str] = {} if args.force else dict(container_env)
    from_snapshot: List[str] = []
    from_host: List[str] = []

    for k in sorted(snapshot_env.keys()):
        v = snapshot_env[k]
        if v:
            merged[k] = v
            from_snapshot.append(k)

    for k in sorted(target_keys):
        hv = os.environ.get(k)
        if hv:
            merged[k] = hv
            from_host.append(k)

    # Check whether a host-side GOOGLE_APPLICATION_CREDENTIALS JSON needs staging
    stage_gcp_bytes: Optional[bytes] = None
    gcp_val = merged.get("GOOGLE_APPLICATION_CREDENTIALS")
    if gcp_val and gcp_val.endswith(".json") and not _is_forbidden_creds_path(gcp_val):
        p_host = pathlib.Path(gcp_val)
        if p_host.is_file() and not _docker_file_exists(args.container, gcp_val):
            try:
                stage_gcp_bytes = p_host.read_bytes()
                merged["GOOGLE_APPLICATION_CREDENTIALS"] = CONTAINER_GCP_CREDS
            except OSError:
                stage_gcp_bytes = None

    if merged == container_env and stage_gcp_bytes is None:
        return 0

    if not merged and not args.force:
        return 0

    names = ", ".join(sorted(merged.keys())) if merged else "(empty)"
    sources: List[str] = []
    if from_snapshot:
        sources.append(f"snapshot:{len(from_snapshot)}")
    if from_host:
        sources.append(f"host env:{len(from_host)}")
    src_note = f" [sources: {', '.join(sources)}]" if sources else ""

    if args.dry_run:
        print(f"  would restore {CONTAINER_ENV_FILE} ({len(merged)} var(s): {names}{src_note})")
        if args.report_changed:
            print("SENTINEL_ENV_CHANGED=1")
        return 0

    if stage_gcp_bytes is not None:
        _write_container_file_0600(args.container, CONTAINER_GCP_CREDS, stage_gcp_bytes)

    payload = format_env_file(merged).encode("utf-8") if merged else ENV_HEADER.encode("utf-8")
    _write_container_file_0600(args.container, CONTAINER_ENV_FILE, payload)
    print(f"  pushed sentinel/sentinel.env -> {CONTAINER_ENV_FILE} ({len(merged)} var(s): {names})")
    if args.report_changed:
        print("SENTINEL_ENV_CHANGED=1")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Snapshot or restore Glassgate environment variables")
    sub = p.add_subparsers(dest="command", required=True)

    ps = sub.add_parser("snapshot", help="Snapshot Glassgate env vars into secrets/sentinel/sentinel.env")
    ps.add_argument("--container", required=True, help="Running devcontainer ID or name")
    ps.add_argument("--secrets-dir", required=True, help="Host secrets/ directory")

    pr = sub.add_parser("restore", help="Restore/merge Glassgate env vars into /var/lib/sentinel/sentinel.env")
    pr.add_argument("--container", required=True, help="Running devcontainer ID or name")
    pr.add_argument("--secrets-dir", required=True, help="Host secrets/ directory")
    pr.add_argument("--dry-run", action="store_true", help="Report planned changes without writing")
    pr.add_argument("--force", action="store_true", help="Drop container-only keys not in snapshot or host env")
    pr.add_argument("--report-changed", action="store_true", help="Emit SENTINEL_ENV_CHANGED=1 marker when changed")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "snapshot":
            return cmd_snapshot(args)
        if args.command == "restore":
            return cmd_restore(args)
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
