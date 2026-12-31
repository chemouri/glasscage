#!/usr/bin/env python3
"""Helpers for prebuilt GHCR devcontainer configuration and sync checks.

Strictly Python 3.9+ stdlib only.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_IMAGE = "ghcr.io/chemouri/glasscage:latest"


def strip_jsonc_comments(text: str) -> str:
    """Remove `//` line comments and `/* ... */` block comments outside JSON strings."""
    out: List[str] = []
    i = 0
    n = len(text)
    in_str = False
    escaped = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in ("\n", "\r"):
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def load_devcontainer_json(path: pathlib.Path) -> Dict[str, Any]:
    return json.loads(strip_jsonc_comments(path.read_text(encoding="utf-8")))


def make_prebuilt_config(source_path: pathlib.Path, image: str = DEFAULT_IMAGE) -> Dict[str, Any]:
    data = load_devcontainer_json(source_path)
    out: Dict[str, Any] = {}
    inserted_image = False
    for k, v in data.items():
        if k == "build":
            out["image"] = image
            inserted_image = True
        else:
            out[k] = v
    if not inserted_image:
        out["image"] = image
    return out


def _parse_kv_file(path: pathlib.Path) -> Dict[str, str]:
    vals: Dict[str, str] = {}
    if not path.is_file():
        return vals
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, rest = line.partition("=")
        k = k.strip()
        v = rest.split("#", 1)[0].strip().strip('"').strip("'")
        if k:
            vals[k] = v
    return vals


def has_custom_build_overrides(workspace: pathlib.Path) -> Tuple[bool, str]:
    """Return `(True, reason)` when local files customize the image build vs GHCR defaults."""
    dc_dir = workspace / ".devcontainer"
    local_env = _parse_kv_file(dc_dir / "tools.local.env")
    if any(k.startswith("INSTALL_") for k in local_env):
        return True, ".devcontainer/tools.local.env customizes tool switches"
    claude_pin = dc_dir / "claude-version"
    if claude_pin.is_file() and claude_pin.read_text(encoding="utf-8", errors="replace").strip():
        return True, ".devcontainer/claude-version pins Claude Code"
    tools_env = _parse_kv_file(dc_dir / "tools.env")
    # Default GHCR image matches .devcontainer/tools.env (INSTALL_REA=0; all other tools 1).
    expected_zero = {"INSTALL_REA"}
    for k, v in tools_env.items():
        if not k.startswith("INSTALL_"):
            continue
        norm_off = v.lower() in ("0", "false", "no", "off")
        if k in expected_zero:
            if not norm_off:
                return True, f"{k}={v} differs from default prebuilt image"
        else:
            if norm_off:
                return True, f"{k}={v} disables a default prebuilt tool"
    return False, ""


def write_prebuilt_json(workspace: pathlib.Path, out_path: pathlib.Path, image: str = DEFAULT_IMAGE) -> None:
    src = workspace / ".devcontainer" / "devcontainer.json"
    cfg = make_prebuilt_config(src, image=image)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    pw = sub.add_parser("write", help="Write prebuilt override JSON from .devcontainer/devcontainer.json")
    pw.add_argument("--workspace", required=True, type=pathlib.Path)
    pw.add_argument("--out", required=True, type=pathlib.Path)
    pw.add_argument("--image", default=DEFAULT_IMAGE)

    pc = sub.add_parser("can-use-auto", help="Exit 0 if workspace matches default prebuilt image switches")
    pc.add_argument("--workspace", required=True, type=pathlib.Path)

    args = parser.parse_args(argv)
    if args.cmd == "write":
        write_prebuilt_json(args.workspace, args.out, image=args.image)
        return 0
    if args.cmd == "can-use-auto":
        custom, reason = has_custom_build_overrides(args.workspace)
        if custom:
            print(reason)
            return 1
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
