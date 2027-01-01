#!/usr/bin/env python3
"""Share an arbitrary host folder (e.g. another repo) into the devcontainer.

Run on the HOST, not inside the container. Registers folders in
links/registry.json, creates a bookkeeping symlink under links/<name> (so
`ls links/` shows what's currently shared - the symlink itself isn't what
makes the share work; Docker bind mounts can't follow a host-side symlink
into the container, so the *real* mechanism is that this script regenerates
the "mounts" array in .devcontainer/devcontainer.json to bind-mount the
resolved path directly at /links/<name>).

Docker mounts are fixed at container creation time - there is no way to
hot-add or hot-remove a bind mount on an already-running container. So
"toggle on/off" here means: toggle whether a registered link is INCLUDED the
next time the container is rebuilt/recreated. Every mutating command prints
a reminder of that.

Usage:
  link-folder.py add <host-path> [--name NAME] [--ro|--rw]
  link-folder.py remove <name>
  link-folder.py enable <name>
  link-folder.py disable <name>
  link-folder.py ro <name>
  link-folder.py rw <name>
  link-folder.py sync
  link-folder.py list [--json]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LINKS_DIR = REPO_ROOT / "links"
REGISTRY_PATH = LINKS_DIR / "registry.json"
DEVCONTAINER_JSON = REPO_ROOT / ".devcontainer" / "devcontainer.json"

# Single source of truth for the static mounts every rebuild needs regardless
# of any dynamic links. Keep this in sync by hand when core mounts change -
# devcontainer.json's "mounts" array is fully regenerated from this + the
# enabled entries in links/registry.json every time this script runs.
CORE_MOUNTS = [
    "source=${localEnv:HOME}/.gitconfig,target=/home/vscode/.gitconfig,type=bind,readonly",
    "source=${localWorkspaceFolder}/.devcontainer,target=/workspace/.devcontainer,type=bind,readonly",
    "source=${localWorkspaceFolder}/.git,target=/workspace/.git,type=bind,readonly",
    "source=${localWorkspaceFolder}/scripts,target=/workspace/scripts,type=bind,readonly",
    "source=${localWorkspaceFolder}/control-panel,target=/workspace/control-panel,type=bind,readonly",
    "source=${localWorkspaceFolder}/startup.d,target=/workspace/startup.d,type=bind,readonly",
    "source=${localWorkspaceFolder}/virtual-desktop,target=/workspace/virtual-desktop,type=bind,readonly",
    "source=${localWorkspaceFolder}/install.sh,target=/workspace/install.sh,type=bind,readonly",
    "source=${localWorkspaceFolder}/install.ps1,target=/workspace/install.ps1,type=bind,readonly",
    "source=devc-${localWorkspaceFolderBasename}-bashhistory-${devcontainerId},target=/commandhistory,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-config-${devcontainerId},target=/home/vscode/.claude,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-gh-${devcontainerId},target=/home/vscode/.config/gh,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-multica-${devcontainerId},target=/home/vscode/.multica,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-gemini-${devcontainerId},target=/home/vscode/.gemini,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-cliproxy-${devcontainerId},target=/home/vscode/.cli-proxy-api,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-omniroute-${devcontainerId},target=/home/vscode/.omniroute,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-aistudio2api-${devcontainerId},target=/home/vscode/.aistudio2api,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-geminiweb-${devcontainerId},target=/home/vscode/.geminiweb,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-gflow-${devcontainerId},target=/home/vscode/.gflow,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-kimi-${devcontainerId},target=/home/vscode/.kimi-code,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-grok-${devcontainerId},target=/home/vscode/.grok,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-kiro-${devcontainerId},target=/home/vscode/.kiro,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-kiro-data-${devcontainerId},target=/home/vscode/.local/share/kiro-cli,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-vibe-${devcontainerId},target=/home/vscode/.vibe,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-cursor-${devcontainerId},target=/home/vscode/.cursor,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-trae-${devcontainerId},target=/home/vscode/.trae,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-qoder-cli-${devcontainerId},target=/home/vscode/.config/qoder-cli,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-qoder-ide-${devcontainerId},target=/home/vscode/.config/Qoder,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-qoder-ide-data-${devcontainerId},target=/home/vscode/.qoder,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-t3-code-config-${devcontainerId},target=/home/vscode/.config/t3code-v2,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-t3-code-data-${devcontainerId},target=/home/vscode/.t3,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-trae-ide-${devcontainerId},target=/home/vscode/.config/Trae,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-openwork-${devcontainerId},target=/home/vscode/.config/com.differentai.openwork,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-openwork-config-${devcontainerId},target=/home/vscode/.config/openwork,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-openwork-data-${devcontainerId},target=/home/vscode/.openwork,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-opencode-config-${devcontainerId},target=/home/vscode/.config/opencode,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-opencode-data-${devcontainerId},target=/home/vscode/.local/share/opencode,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-keyrings-${devcontainerId},target=/home/vscode/.local/share/keyrings,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-strix-${devcontainerId},target=/home/vscode/.strix,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-decepticon-${devcontainerId},target=/home/vscode/.decepticon,type=volume",
    "source=devc-${localWorkspaceFolderBasename}-vpn-${devcontainerId},target=/home/vscode/.riseup-vpn,type=volume",
    "source=${localWorkspaceFolder}/shared,target=/shared,type=bind",
    "source=${localWorkspaceFolder}/scratchpad,target=/scratchpad,type=bind",
]

LINK_TARGET_PREFIX = "/links"


def load_registry() -> list[dict]:
    if not REGISTRY_PATH.exists():
        return []
    return json.loads(REGISTRY_PATH.read_text())


def save_registry(entries: list[dict]) -> None:
    LINKS_DIR.mkdir(parents=True, exist_ok=True)
    REGISTRY_PATH.write_text(json.dumps(entries, indent=2) + "\n")


def resolve_host_path(path_str: str) -> Path:
    """Expand ~, ${localEnv:HOME}, and environment variables to an absolute Path."""
    p_str = path_str.replace("${localEnv:HOME}", str(Path.home()))
    return Path(os.path.expandvars(os.path.expanduser(p_str))).resolve()


def to_portable_path(path: Path) -> str:
    """If path is inside the user's home directory, format it as ${localEnv:HOME}/...; otherwise POSIX string."""
    try:
        rel = path.relative_to(Path.home())
        return f"${{localEnv:HOME}}/{rel.as_posix()}"
    except ValueError:
        return path.as_posix()


def find_entry(entries: list[dict], name: str) -> dict:
    for e in entries:
        if e["name"] == name:
            return e
    print(f"Error: no link named '{name}'. Run `list` to see registered links.", file=sys.stderr)
    sys.exit(1)


def regenerate_devcontainer_mounts(entries: list[dict], check_existence: bool = True) -> None:
    dynamic = []
    for e in entries:
        if not e.get("enabled", True):
            continue
        resolved_p = resolve_host_path(e["path"])
        if check_existence and not resolved_p.exists():
            print(
                f"[!] Warning: host path '{e['path']}' for link '{e['name']}' does not exist, skipping from devcontainer mounts",
                file=sys.stderr,
            )
            continue
        mount_source = to_portable_path(resolved_p).replace("\\", "/")
        mount = f"source={mount_source},target={LINK_TARGET_PREFIX}/{e['name']},type=bind"
        if e.get("ro"):
            mount += ",readonly"
        dynamic.append(mount)

    all_mounts = CORE_MOUNTS + dynamic
    new_array_body = ",\n".join(f"    {json.dumps(m)}" for m in all_mounts)
    new_array = f"[\n{new_array_body}\n  ]"

    text = DEVCONTAINER_JSON.read_text()
    start_key = text.index('"mounts"')
    bracket_open = text.index("[", start_key)

    depth = 0
    in_string = False
    escape = False
    end = None
    for i in range(bracket_open, len(text)):
        c = text[i]
        if in_string:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_string = False
            continue
        if c == '"':
            in_string = True
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                end = i
                break
    if end is None:
        print("Error: could not find the end of the mounts array in devcontainer.json", file=sys.stderr)
        sys.exit(1)

    new_text = text[:bracket_open] + new_array + text[end + 1 :]

    # Safety net: confirm the result still parses as JSONC before writing.
    stripped = re.sub(r"^\s*//.*$", "", new_text, flags=re.MULTILINE)
    try:
        json.loads(stripped)
    except json.JSONDecodeError as e:
        print(f"Error: regenerated devcontainer.json would be invalid JSON ({e}), aborting", file=sys.stderr)
        sys.exit(1)

    DEVCONTAINER_JSON.write_text(new_text)


def rebuild_reminder() -> None:
    print(
        "\n[!] devcontainer.json updated. Docker mounts are fixed at container "
        "creation, so this only takes effect on the NEXT rebuild/recreate "
        "(VS Code: 'Dev Containers: Rebuild Container')."
    )


def cmd_add(args: argparse.Namespace) -> None:
    host_path = resolve_host_path(args.path)
    if not host_path.is_dir():
        print(f"Error: {host_path} is not a directory", file=sys.stderr)
        sys.exit(1)

    name = args.name or host_path.name
    entries = load_registry()
    if any(e["name"] == name for e in entries):
        print(f"Error: a link named '{name}' already exists. Use --name to pick another, or `remove` it first.", file=sys.stderr)
        sys.exit(1)

    ro = not args.rw
    portable_path = to_portable_path(host_path)
    entries.append({"name": name, "path": portable_path, "ro": ro, "enabled": True})
    save_registry(entries)

    LINKS_DIR.mkdir(parents=True, exist_ok=True)
    symlink_path = LINKS_DIR / name
    if symlink_path.is_symlink() or symlink_path.exists():
        symlink_path.unlink()
    try:
        symlink_path.symlink_to(host_path)
    except OSError:
        pass

    regenerate_devcontainer_mounts(entries)
    mode = "read-only" if ro else "read-write"
    print(f"[+] Added '{name}' -> {portable_path} ({mode}). Bookkeeping symlink: links/{name}")
    rebuild_reminder()


def cmd_remove(args: argparse.Namespace) -> None:
    entries = load_registry()
    find_entry(entries, args.name)  # validates existence
    entries = [e for e in entries if e["name"] != args.name]
    save_registry(entries)

    symlink_path = LINKS_DIR / args.name
    if symlink_path.is_symlink() or symlink_path.exists():
        symlink_path.unlink()

    regenerate_devcontainer_mounts(entries)
    print(f"[+] Removed '{args.name}'.")
    rebuild_reminder()


def _set_flag(name: str, key: str, value: bool, verb: str) -> None:
    entries = load_registry()
    entry = find_entry(entries, name)
    entry[key] = value
    save_registry(entries)
    regenerate_devcontainer_mounts(entries)
    print(f"[+] {verb} '{name}'.")
    rebuild_reminder()


def cmd_enable(args: argparse.Namespace) -> None:
    _set_flag(args.name, "enabled", True, "Enabled")


def cmd_disable(args: argparse.Namespace) -> None:
    _set_flag(args.name, "enabled", False, "Disabled")


def cmd_ro(args: argparse.Namespace) -> None:
    _set_flag(args.name, "ro", True, "Set read-only:")


def cmd_rw(args: argparse.Namespace) -> None:
    _set_flag(args.name, "ro", False, "Set read-write:")


def cmd_sync(_args: argparse.Namespace) -> None:
    entries = load_registry()
    LINKS_DIR.mkdir(parents=True, exist_ok=True)
    for e in entries:
        resolved = resolve_host_path(e["path"])
        symlink_path = LINKS_DIR / e["name"]
        if resolved.exists():
            if symlink_path.is_symlink() or symlink_path.exists():
                symlink_path.unlink()
            try:
                symlink_path.symlink_to(resolved)
            except OSError:
                pass
    regenerate_devcontainer_mounts(entries)
    print("Synchronized registered links with devcontainer.json mounts.")


def cmd_list(args: argparse.Namespace) -> None:
    entries = load_registry()
    if getattr(args, "as_json", False):
        items = []
        for e in entries:
            resolved = resolve_host_path(e["path"])
            items.append({
                "name": e["name"],
                "source": e["path"],
                "expanded_source": str(resolved),
                "target": f"{LINK_TARGET_PREFIX}/{e['name']}",
                "readonly": bool(e.get("ro")),
                "enabled": bool(e.get("enabled", True)),
                "exists": resolved.exists(),
            })
        print(json.dumps({"links": items, "count": len(items)}, indent=2))
        return
    if not entries:
        print("No shared links registered. Add one with: link-folder.py add <path>")
        return
    print(f"{'NAME':<20} {'STATUS':<10} {'MODE':<10} {'CONTAINER PATH':<24} HOST PATH")
    for e in entries:
        status = "enabled" if e.get("enabled", True) else "disabled"
        mode = "read-only" if e.get("ro") else "read-write"
        resolved = resolve_host_path(e["path"])
        missing_suffix = " [MISSING]" if not resolved.exists() else ""
        print(
            f"{e['name']:<20} {status:<10} {mode:<10} "
            f"{LINK_TARGET_PREFIX + '/' + e['name']:<24} {e['path']}{missing_suffix}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="Share a host folder into the sandbox")
    p_add.add_argument("path", help="Path to the host folder to share")
    p_add.add_argument("--name", help="Name to use (default: folder's basename)")
    p_add.add_argument("--ro", action="store_true", help="Mount read-only (default)")
    p_add.add_argument("--rw", action="store_true", help="Mount read-write (opt-in)")
    p_add.set_defaults(func=cmd_add)

    p_remove = sub.add_parser("remove", help="Unregister a shared link")
    p_remove.add_argument("name")
    p_remove.set_defaults(func=cmd_remove)

    p_enable = sub.add_parser("enable", help="Include a link on the next rebuild")
    p_enable.add_argument("name")
    p_enable.set_defaults(func=cmd_enable)

    p_disable = sub.add_parser("disable", help="Exclude a link on the next rebuild (keeps the registration)")
    p_disable.add_argument("name")
    p_disable.set_defaults(func=cmd_disable)

    p_ro = sub.add_parser("ro", help="Switch a link to read-only")
    p_ro.add_argument("name")
    p_ro.set_defaults(func=cmd_ro)

    p_rw = sub.add_parser("rw", help="Switch a link to read-write")
    p_rw.add_argument("name")
    p_rw.set_defaults(func=cmd_rw)

    p_sync = sub.add_parser("sync", help="Synchronize registry.json with devcontainer.json mounts (skipping missing paths)")
    p_sync.set_defaults(func=cmd_sync)

    p_list = sub.add_parser("list", help="List all registered shared links")
    p_list.add_argument("--json", dest="as_json", action="store_true", help="Output registered links as JSON")
    p_list.set_defaults(func=cmd_list)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
