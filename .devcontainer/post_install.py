#!/usr/bin/env python3
"""Post-install configuration for the devcontainer.

Runs on container creation to set up:
- Onboarding bypass (when CLAUDE_CODE_OAUTH_TOKEN is set)
- Claude settings (bypassPermissions mode)
- Tmux configuration (200k history, mouse support)
- Directory ownership fixes for mounted volumes
- Credential restore from the read-only /secrets mount (Claude, multica, agy)
- Glassgate tool deployment + Root CA generation/trust
- Shipping skills/ into Claude Code and Antigravity (no marketplace)
"""

import contextlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


def setup_onboarding_bypass():
    """Bypass the interactive onboarding wizard when CLAUDE_CODE_OAUTH_TOKEN is set.

    Runs `claude -p` to seed ~/.claude.json with auth state. The subprocess
    writes the config file during startup before the API call completes, so
    a timeout is expected and acceptable. After the subprocess finishes (or
    times out), we check whether ~/.claude.json was populated and only then
    set hasCompletedOnboarding.

    Workaround for https://github.com/anthropics/claude-code/issues/8938.
    """
    token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip()
    if not token:
        print(
            "[post_install] No CLAUDE_CODE_OAUTH_TOKEN set, skipping onboarding bypass",
            file=sys.stderr,
        )
        return

    # When `CLAUDE_CONFIG_DIR` is set, as is done in `devcontainer.json`, `claude` unexpectedly 
    # looks for `.claude.json` in *that* folder, instead of in `~`, contradicting the documentation.
    #  See https://github.com/anthropics/claude-code/issues/3833#issuecomment-3694918874
    claude_json_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home()))
    claude_json = claude_json_dir / ".claude.json"

    print("[post_install] Running claude -p to populate auth state...", file=sys.stderr)
    try:
        result = subprocess.run(
            ["claude", "-p", "ok"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            print(
                f"[post_install] claude -p exited {result.returncode}: "
                f"{result.stderr.strip()}",
                file=sys.stderr,
            )
    except subprocess.TimeoutExpired:
        print(
            "[post_install] claude -p timed out (expected on cold start)",
            file=sys.stderr,
        )
    except (FileNotFoundError, OSError) as e:
        print(
            f"[post_install] Warning: could not run claude ({e}) — "
            "onboarding bypass skipped",
            file=sys.stderr,
        )
        return

    if not claude_json.exists():
        print(
            f"[post_install] Warning: {claude_json} not created by claude -p — "
            "onboarding bypass skipped",
            file=sys.stderr,
        )
        return

    config: dict = {}
    try:
        config = json.loads(claude_json.read_text())
    except json.JSONDecodeError as e:
        print(
            f"[post_install] Warning: {claude_json} has invalid JSON ({e}), "
            "starting fresh",
            file=sys.stderr,
        )

    config["hasCompletedOnboarding"] = True

    claude_json.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    print(
        f"[post_install] Onboarding bypass configured: {claude_json}", file=sys.stderr
    )


def setup_devin_config():
    """Configure Devin CLI to disable telemetry and map swe-2-flash to the free tier."""
    config_file = Path.home() / ".config" / "devin" / "config.json"
    config_file.parent.mkdir(parents=True, exist_ok=True)
    config: dict = {}
    if config_file.exists():
        try:
            config = json.loads(config_file.read_text())
        except Exception:
            pass

    config["disable_telemetry"] = True
    config["telemetry"] = {"enabled": False}

    agent = config.get("agent")
    if not isinstance(agent, dict):
        agent = {}
    pref = agent.get("preferred_family_models")
    if not isinstance(pref, dict):
        pref = {}
    pref["swe-2-flash"] = "swe-2-flash-medium"
    pref["swe-1.6-slow"] = "swe-1-6-slow"
    agent["preferred_family_models"] = pref
    config["agent"] = agent

    config_file.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    print(f"[post_install] Devin config configured: {config_file}", file=sys.stderr)


def setup_claude_settings():
    """Configure Claude Code with bypassPermissions enabled."""
    claude_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
    claude_dir.mkdir(parents=True, exist_ok=True)

    settings_file = claude_dir / "settings.json"

    # Load existing settings or start fresh
    settings = {}
    if settings_file.exists():
        with contextlib.suppress(json.JSONDecodeError):
            settings = json.loads(settings_file.read_text())

    # Set bypassPermissions mode
    if "permissions" not in settings:
        settings["permissions"] = {}
    settings["permissions"]["defaultMode"] = "bypassPermissions"

    # Optional Claude Code version pin (see `devc pin-claude`): when a specific
    # release is pinned, `devc up`/`rebuild` export CLAUDE_DISABLE_AUTOUPDATE=1
    # (surfaced here via containerEnv) and we disable the auto-updater so the pin
    # can't be silently undone. Any other value clears it again, so unpinning and
    # rebuilding re-enables auto-updates. This lives in settings.json's `env`
    # because Claude Code has no dedicated auto-update setting key -
    # DISABLE_AUTOUPDATER is the documented mechanism.
    env_section = settings["env"] if isinstance(settings.get("env"), dict) else {}
    if os.environ.get("CLAUDE_DISABLE_AUTOUPDATE") == "1":
        env_section["DISABLE_AUTOUPDATER"] = "1"
    else:
        env_section.pop("DISABLE_AUTOUPDATER", None)
    if env_section:
        settings["env"] = env_section
    else:
        settings.pop("env", None)

    settings_file.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    print(
        f"[post_install] Claude settings configured: {settings_file}", file=sys.stderr
    )


def setup_tmux_config():
    """Configure tmux with 200k history, mouse support, and vi keys."""
    tmux_conf = Path.home() / ".tmux.conf"

    if tmux_conf.exists():
        print("[post_install] Tmux config exists, skipping", file=sys.stderr)
        return

    config = """\
# 200k line scrollback history
set-option -g history-limit 200000

# Enable mouse support
set -g mouse on

# Use vi keys in copy mode
setw -g mode-keys vi

# Start windows and panes at 1, not 0
set -g base-index 1
setw -g pane-base-index 1

# Renumber windows when one is closed
set -g renumber-windows on

# Faster escape time for vim
set -sg escape-time 10

# True color support
set -g default-terminal "tmux-256color"
set -ag terminal-overrides ",xterm-256color:RGB"

# Terminal features (ghostty, cursor shape in vim)
set -as terminal-features ",xterm-ghostty:RGB"
set -as terminal-features ",xterm*:RGB"
set -ga terminal-overrides ",xterm*:colors=256"
set -ga terminal-overrides '*:Ss=\\E[%p1%d q:Se=\\E[ q'

# Status bar
set -g status-style 'bg=#333333 fg=#ffffff'
set -g status-left '[#S] '
set -g status-right '%Y-%m-%d %H:%M'
"""
    tmux_conf.write_text(config, encoding="utf-8")
    print(f"[post_install] Tmux configured: {tmux_conf}", file=sys.stderr)


def fix_directory_ownership():
    """Fix ownership of mounted volumes that may have root ownership."""
    uid = os.getuid()
    gid = os.getgid()

    # Every named volume from devcontainer.json "mounts" that lands under
    # $HOME must be here (or be pre-created vscode-owned in the Dockerfile).
    # Fresh volumes Docker creates itself come up root:root, and then
    # setup_restored_credentials() below cannot write into them - which is
    # how a rebuild with a changed devcontainerId (the volume names embed a
    # config hash, so any edit to devcontainer.json rotates them) left
    # postCreateCommand failing with PermissionError on ~/.aistudio2api/.env.
    dirs_to_fix = [
        Path.home() / ".claude",
        Path("/commandhistory"),
        Path.home() / ".config" / "gh",
        Path.home() / ".multica",
        Path.home() / ".gemini",
        Path.home() / ".kimi-code",
        Path.home() / ".grok",
        Path.home() / ".riseup-vpn",
        Path.home() / ".cli-proxy-api",
        Path.home() / ".omniroute",
        Path.home() / ".aistudio2api",
        Path.home() / ".geminiweb",
        Path.home() / ".kiro",
        Path.home() / ".local" / "share" / "kiro-cli",
        Path.home() / ".vibe",
        Path.home() / ".cursor",
        Path.home() / ".trae",
        Path.home() / ".config" / "qoder-cli",
        Path.home() / ".config" / "Qoder",
        Path.home() / ".qoder",
        Path.home() / ".config" / "Trae",
        Path.home() / ".config" / "com.differentai.openwork",
        Path.home() / ".config" / "openwork",
        Path.home() / ".openwork",
        Path.home() / ".config" / "opencode",
        Path.home() / ".local" / "share" / "opencode",
        Path.home() / ".local" / "share" / "keyrings",
        Path.home() / ".strix",
        Path.home() / ".decepticon",
    ]

    for dir_path in dirs_to_fix:
        if dir_path.exists():
            try:
                # Use sudo to fix ownership if needed
                stat_info = dir_path.stat()
                if stat_info.st_uid != uid:
                    subprocess.run(
                        ["sudo", "chown", "-R", f"{uid}:{gid}", str(dir_path)],
                        check=True,
                        capture_output=True,
                    )
                    print(
                        f"[post_install] Fixed ownership: {dir_path}", file=sys.stderr
                    )
            except (PermissionError, subprocess.CalledProcessError) as e:
                print(
                    f"[post_install] Warning: Could not fix ownership of {dir_path}: {e}",
                    file=sys.stderr,
                )


def setup_global_gitignore():
    """Set up global gitignore and local git config.

    Since ~/.gitconfig is mounted read-only from host, we create a local
    config file that includes the host config and adds container-specific
    settings like core.excludesfile and delta configuration.

    GIT_CONFIG_GLOBAL env var (set in devcontainer.json) points git to this
    local config as the "global" config.
    """
    home = Path.home()
    gitignore = home / ".gitignore_global"
    local_gitconfig = home / ".gitconfig.local"
    host_gitconfig = home / ".gitconfig"

    # Create global gitignore with common patterns
    patterns = """\
# Claude Code
.claude/

# macOS
.DS_Store
.AppleDouble
.LSOverride
._*

# Python
*.pyc
*.pyo
__pycache__/
*.egg-info/
.eggs/
*.egg
.venv/
venv/
.mypy_cache/
.ruff_cache/

# Node
node_modules/
.npm/

# Editors
*.swp
*.swo
*~
.idea/
.vscode/
*.sublime-*

# Misc
*.log
.env.local
.env.*.local
"""
    gitignore.write_text(patterns, encoding="utf-8")
    print(f"[post_install] Global gitignore created: {gitignore}", file=sys.stderr)

    # Create local git config that includes host config and sets excludesfile + delta
    # Delta config is included here so it works even if host doesn't have it configured
    local_config = f"""\
# Container-local git config
# Includes host config (mounted read-only) and adds container settings

[include]
    path = {host_gitconfig}

[core]
    excludesfile = {gitignore}
    pager = delta

[interactive]
    diffFilter = delta --color-only

[delta]
    navigate = true
    light = false
    line-numbers = true
    side-by-side = false

[merge]
    conflictstyle = diff3

[diff]
    colorMoved = default

[gpg "ssh"]
    program = /usr/bin/ssh-keygen
"""
    local_gitconfig.write_text(local_config, encoding="utf-8")
    print(
        f"[post_install] Local git config created: {local_gitconfig}", file=sys.stderr
    )


def restore_secret(src: Path, dest: Path, mode: int = 0o600):
    """Copy a credential/config file from the read-only /secrets mount into its
    live location, but only if the live copy doesn't already exist - never
    overwrite state the running container has already produced itself.
    """
    if not src.exists():
        return
    if dest.exists():
        print(f"[post_install] {dest} already present, leaving as-is", file=sys.stderr)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(src.read_bytes())
    dest.chmod(mode)
    print(f"[post_install] Restored {dest} from {src}", file=sys.stderr)


def _secret_file_pairs():
    """Parse scripts/_secret_paths.sh - the same list backup-secrets.sh and
    restore-secrets.sh use.

    Parsing bash from Python is not elegant, but the alternative was keeping a
    second copy of the list here, and that copy silently fell behind: Claude's
    oauthAccount file and agy's onboarding state were missing from it, so every
    rebuild asked for a fresh login and replayed onboarding.
    """
    src = Path("/workspace/scripts/_secret_paths.sh")
    if not src.exists():
        return []
    pairs = []
    for line in src.read_text().splitlines():
        m = re.match(r'\s*"([^":]+):([^"]+)"\s*$', line)
        if m:
            pairs.append((m.group(1), m.group(2)))
    return pairs


def _secret_exclusions():
    """Parse SECRET_EXCLUDED_DIRS and SECRET_EXCLUDED_SUFFIXES from _secret_paths.sh."""
    src = Path("/workspace/scripts/_secret_paths.sh")
    dirs: tuple[str, ...] = ("logs", "call_logs", "db_backups", "toolhost/native-runcommand-snapshots")
    suffixes: tuple[str, ...] = (".pid",)
    if not src.exists():
        return dirs, suffixes
    text = src.read_text(encoding="utf-8")
    m_dirs = re.search(r'^\s*SECRET_EXCLUDED_DIRS=\(([^)]*)\)', text, re.M)
    if m_dirs:
        parsed = tuple(re.findall(r'"([^"]+)"', m_dirs.group(1)))
        if parsed:
            dirs = parsed
    m_sfx = re.search(r'^\s*SECRET_EXCLUDED_SUFFIXES=\(([^)]*)\)', text, re.M)
    if m_sfx:
        parsed = tuple(re.findall(r'"([^"]+)"', m_sfx.group(1)))
        if parsed:
            suffixes = parsed
    return dirs, suffixes


def _is_secret_excluded(rel_file: Path, excluded_dirs: tuple[str, ...], excluded_suffixes: tuple[str, ...]) -> bool:
    posix = rel_file.as_posix()
    parts = rel_file.parts
    for ex in excluded_dirs:
        if "/" in ex:
            if posix == ex or posix.startswith(ex + "/") or f"/{ex}/" in f"/{posix}":
                return True
        elif ex in parts:
            return True
    return any(posix.endswith(sfx) for sfx in excluded_suffixes)


def _newest_mtime(path: Path) -> float:
    """Return newest file mtime under a directory (or 0.0 if empty/missing)."""
    if not path.is_dir():
        return 0.0
    newest = 0.0
    for f in path.rglob("*"):
        if f.is_file():
            try:
                newest = max(newest, f.stat().st_mtime)
            except OSError:
                pass
    return newest


def _is_sentinel_root_path(container_path: str) -> bool:
    norm = container_path.rstrip("/")
    return norm == "/var/lib/sentinel" or norm.startswith("/var/lib/sentinel/")


def _is_forbidden_sentinel_cred(rel_file: Path) -> bool:
    posix = rel_file.as_posix().lstrip("./")
    return posix == "ui.token" or posix == "ca" or posix.startswith("ca/") or "/ca/" in f"/{posix}"


def _sudo_path_exists(path: Path) -> bool:
    res = subprocess.run(["sudo", "test", "-e", str(path)], capture_output=True, check=False)
    return res.returncode == 0


def _sudo_dir_has_files(dest_dir: Path) -> bool:
    res = subprocess.run(
        ["sudo", "sh", "-c", 'test -d "$1" && [ -n "$(find "$1" -type f -print -quit 2>/dev/null)" ]', "sh", str(dest_dir)],
        capture_output=True,
        check=False,
    )
    return res.returncode == 0


def _sudo_restore_sentinel_file(src: Path, dest: Path) -> bool:
    if _sudo_path_exists(dest):
        return False
    dest_str = str(dest)
    is_secret = (
        dest_str in ("/var/lib/sentinel/config.yaml", "/var/lib/sentinel/sentinel.env")
        or dest_str.startswith("/var/lib/sentinel/creds/")
    )
    mode = "600" if is_secret else "644"
    script = (
        'mkdir -p /var/lib/sentinel "$(dirname "$1")" && '
        'chmod 700 /var/lib/sentinel && '
        'case "$1" in /var/lib/sentinel/creds/*) chmod 700 /var/lib/sentinel/creds ;; esac && '
        'install -o 0 -g 0 -m "$2" "$3" "$1"'
    )
    res = subprocess.run(
        ["sudo", "sh", "-c", script, "sh", dest_str, mode, str(src)],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 0:
        print(f"[post_install] Restored {dest}", file=sys.stderr)
        return True
    print(f"[post_install] Warning: failed to restore {dest}: {res.stderr.strip()}", file=sys.stderr)
    return False


def _dir_already_initialized(rel: str, dest_dir: Path, env_before: bool) -> bool:
    """True when a directory's persistent volume already holds live state.

    `devc rebuild` preserves named volumes; filling in missing files from
    /secrets/ into an already-initialized gateway/agent directory would
    resurrect tokens the user deliberately deleted in the live container.
    """
    if _is_sentinel_root_path(str(dest_dir)):
        return _sudo_dir_has_files(dest_dir)
    if dest_dir.is_dir():
        for f in dest_dir.rglob("*"):
            if f.is_file():
                return True
    norm = rel.rstrip("/")
    # Judged by the PRE-RUN state (env_before), not by whether the .env exists
    # right now: the .env itself is restored by an earlier SECRET_PATHS entry
    # in this same run, which made a brand-new volume look initialized and
    # silently skipped the account tree (the moved-workspace failure).
    if norm == "aistudio2api/auth" and env_before:
        return True
    if norm in ("kimi/credentials", "kimi/workspace-trust") and (
        Path("/home/vscode/.kimi-code/device_id").is_file()
        or Path("/home/vscode/.kimi-code/config.toml").is_file()
    ):
        return True
    return False


def setup_restored_credentials():
    """Restore every credential/config file listed in _secret_paths.sh from the
    read-only /secrets mount, without clobbering anything the container already
    has.
    """
    secrets_root = Path("/secrets")
    if not secrets_root.is_dir():
        print("[post_install] No /secrets mount, skipping restore", file=sys.stderr)
        return

    pairs = _secret_file_pairs()
    if not pairs:
        print("[post_install] Could not read the secret file list", file=sys.stderr)
        return

    restored = kept = 0
    excluded_dirs, excluded_suffixes = _secret_exclusions()
    # Pre-run snapshot for the aistudio2api/auth guard (see
    # _dir_already_initialized): must be taken before any restore happens.
    a2a_env_before = Path("/home/vscode/.aistudio2api/.env").is_file()
    for container_path, rel in pairs:
        is_sentinel = _is_sentinel_root_path(container_path)
        if container_path.endswith("/"):
            # Directory entry (e.g. the CLIProxyAPI gateway state): only seed
            # fresh/empty volumes so rebuilds never resurrect deleted tokens.
            src_dir = secrets_root / rel.rstrip("/")
            dest_dir = Path(container_path.rstrip("/"))
            if not src_dir.is_dir():
                continue
            if _dir_already_initialized(rel, dest_dir, a2a_env_before):
                kept += 1
                continue
            # If the scratchpad backup is newer than /secrets/cliproxy/, let
            # startup.d/20-cliproxy.sh restore config + keys + OAuth JSONs
            # from the newer scratchpad backup instead of resurrecting stale
            # tokens from /secrets/.
            cliproxy_sb = Path("/scratchpad/cliproxy/backup")
            skip_cliproxy_root = (
                rel.rstrip("/") == "cliproxy"
                and (cliproxy_sb / "config.yaml").is_file()
                and _newest_mtime(cliproxy_sb) > _newest_mtime(src_dir)
            )
            for f in sorted(src_dir.rglob("*")):
                if not f.is_file():
                    continue
                rel_file = f.relative_to(src_dir)
                if _is_secret_excluded(rel_file, excluded_dirs, excluded_suffixes):
                    continue
                if container_path.rstrip("/") == "/var/lib/sentinel/creds" and _is_forbidden_sentinel_cred(rel_file):
                    continue
                if skip_cliproxy_root and len(rel_file.parts) == 1 and (
                    rel_file.name in ("config.yaml", ".management-key", ".api-key")
                    or rel_file.suffix == ".json"
                ):
                    continue
                dest_file = dest_dir / rel_file
                if is_sentinel:
                    if _sudo_restore_sentinel_file(f, dest_file):
                        restored += 1
                    else:
                        kept += 1
                    continue
                if dest_file.exists():
                    kept += 1
                    continue
                dest_file.parent.mkdir(parents=True, exist_ok=True)
                dest_file.write_bytes(f.read_bytes())
                dest_file.chmod(0o700 if (f.stat().st_mode & 0o111) else 0o600)
                restored += 1
                print(f"[post_install] Restored {dest_file}", file=sys.stderr)
            continue

        src = secrets_root / rel
        dest = Path(container_path)
        if not src.exists():
            continue
        if is_sentinel:
            if _sudo_restore_sentinel_file(src, dest):
                restored += 1
            else:
                kept += 1
            continue
        if dest.exists():
            kept += 1
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(src.read_bytes())
        # Owner-only, preserving executable bits so restored binaries stay runnable.
        dest.chmod(0o700 if (src.stat().st_mode & 0o111) else 0o600)
        restored += 1
        print(f"[post_install] Restored {dest}", file=sys.stderr)

    print(
        f"[post_install] Credentials: {restored} restored, {kept} already present",
        file=sys.stderr,
    )
    _mark_claude_onboarded()


def _mark_claude_onboarded():
    """Claude shows the onboarding wizard unless hasCompletedOnboarding is set,
    even when the restored credentials are perfectly valid.
    """
    claude_json = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home())) / ".claude.json"
    if not claude_json.exists():
        return
    try:
        config = json.loads(claude_json.read_text())
    except json.JSONDecodeError:
        return
    if config.get("hasCompletedOnboarding") is True:
        return
    config["hasCompletedOnboarding"] = True
    claude_json.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    print(f"[post_install] Marked onboarding complete: {claude_json}", file=sys.stderr)


def _sentinel_tool_enabled() -> bool:
    """Check INSTALL_SENTINEL env or .devcontainer/tools.env (defaults to True)."""
    env_val = os.environ.get("INSTALL_SENTINEL")
    if env_val is not None and env_val.strip():
        return env_val.strip().strip("\"'").lower() not in ("0", "false", "no", "off")
    tools_env = Path(os.environ.get("TOOLS_ENV_FILE", "/workspace/.devcontainer/tools.env"))
    if not tools_env.is_file():
        return True
    for line in tools_env.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*INSTALL_SENTINEL\s*=\s*([^#\s]+)", line)
        if m:
            val = m.group(1).strip("\"'").lower()
            return val not in ("0", "false", "no", "off")
    return True


def setup_sentinel():
    """Wire up the Glassgate tool (pure-Rust single binary).

    The wrapper and vendored binary stay under /workspace/.devcontainer/sentinel
    (read-only mount); /usr/local/bin/glassgate is installed by Dockerfile
    (or symlinked from the vendored binary as fallback), and /usr/local/bin/sentinel
    symlinks to sentinel.sh so edits take effect immediately.

    Editable policies (/shared/egress.yaml, /shared/rewrites.yaml)
    are seeded once into /shared so host operators and `devc egress` can edit them live,
    while root-only secrets (ui.token, ca.key) live in /var/lib/sentinel/creds (0700).
    """
    src_dir = Path("/workspace/.devcontainer/sentinel")
    if not src_dir.is_dir():
        print("[post_install] No sentinel/ dir found, skipping", file=sys.stderr)
        return

    # Always wire /usr/local/bin/sync-skills and /usr/local/bin/sentinel even if
    # INSTALL_SENTINEL=0 so `devc sentinel status` reports disabled cleanly
    # instead of failing with "sentinel: executable file not found".
    sync_target = Path("/workspace/skills/sync-skills.sh")
    if sync_target.exists():
        subprocess.run(["sudo", "ln", "-sfn", str(sync_target), "/usr/local/bin/sync-skills"], check=False)
        print(f"[post_install] Linked /usr/local/bin/sync-skills -> {sync_target}", file=sys.stderr)

    sentinel_sh = src_dir / "sentinel.sh"
    if sentinel_sh.exists():
        subprocess.run(["sudo", "ln", "-sfn", str(sentinel_sh), "/usr/local/bin/sentinel"], check=False)
        print(f"[post_install] Linked /usr/local/bin/sentinel -> {sentinel_sh}", file=sys.stderr)

    if not _sentinel_tool_enabled():
        print("[post_install] INSTALL_SENTINEL=0: skipping Sentinel daemon setup", file=sys.stderr)
        _ensure_bundled_host_ca_trusted(src_dir)
        return

    shared_dir = Path("/shared")
    for d in (shared_dir / "captures", shared_dir / "logs"):
        d.mkdir(parents=True, exist_ok=True)

    # Seed editable configs once; never clobber user edits.
    for fname in ("egress.yaml", "rewrites.yaml"):
        dest = shared_dir / fname
        src = src_dir / fname
        if src.exists() and not dest.exists():
            dest.write_bytes(src.read_bytes())
            print(f"[post_install] Seeded editable {fname}: {dest}", file=sys.stderr)
        elif dest.exists():
            print(f"[post_install] Keeping existing {dest}", file=sys.stderr)

    # Fallback symlink for glassgate binary if running on an older image
    # built before Dockerfile copied it to /usr/local/bin/glassgate.
    rust_bin = Path("/usr/local/bin/glassgate")
    if not rust_bin.exists():
        arch = subprocess.run(
            ["dpkg", "--print-architecture"], capture_output=True, text=True, check=False
        ).stdout.strip() or "amd64"
        vendored = src_dir / "bin" / f"glassgate-linux-{arch}"
        if vendored.exists():
            subprocess.run(["sudo", "ln", "-sfn", str(vendored), str(rust_bin)], check=False)
            subprocess.run(["sudo", "ln", "-sfn", str(rust_bin), "/usr/local/bin/ggate"], check=False)
            print(f"[post_install] Linked {rust_bin} -> {vendored}", file=sys.stderr)

    if rust_bin.exists():
        _ensure_egress_sentinel_ca_trusted(rust_bin)
    else:
        print(
            "[post_install] Warning: /usr/local/bin/glassgate missing; CA trust skipped",
            file=sys.stderr,
        )
    _ensure_bundled_host_ca_trusted(src_dir)


def _ensure_bundled_host_ca_trusted(src_dir: Path):
    """Install/update the bundled host Glassgate public CA cert if present."""
    bundled = src_dir / "bin" / "glassgate-ca.crt"
    if not bundled.is_file():
        return
    dest = Path("/usr/local/share/ca-certificates/glassgate-host-ca.crt")
    if dest.exists() and dest.read_bytes() == bundled.read_bytes():
        return
    subprocess.run(["sudo", "cp", str(bundled), str(dest)], check=False)
    subprocess.run(["sudo", "chmod", "0644", str(dest)], check=False)
    res = subprocess.run(["sudo", "update-ca-certificates"], capture_output=True, text=True, check=False)
    if res.returncode == 0:
        print(f"[post_install] Trusted bundled host Glassgate CA -> {dest}", file=sys.stderr)
    else:
        print(f"[post_install] Warning: update-ca-certificates failed: {res.stderr.strip()}", file=sys.stderr)


def _ensure_egress_sentinel_ca_trusted(rust_bin: Path):
    """Generate and trust Glassgate's Root CA in the container system trust store.

    Also cleans up any legacy mitmproxy or egress-sentinel CA certs left over from
    older image builds so no duplicate CA entries accumulate.
    """
    env_args = [
        "sudo",
        "env",
        "GLASSGATE_CONTAINER=1",
        "GLASSGATE_CONFIG_DIR=/var/lib/sentinel",
        "GLASSGATE_CREDS_DIR=/var/lib/sentinel/creds",
        "GLASSGATE_CACHE_DIR=/shared",
        "GLASSGATE_POLICY_FILE=/shared/egress.yaml",
        "GLASSGATE_REWRITES_FILE=/shared/rewrites.yaml",
        "SENTINEL_CONTAINER=1",
        "SENTINEL_CONFIG_DIR=/var/lib/sentinel",
        "SENTINEL_CREDS_DIR=/var/lib/sentinel/creds",
        "SENTINEL_CACHE_DIR=/shared",
        "SENTINEL_POLICY_FILE=/shared/egress.yaml",
        "SENTINEL_REWRITES_FILE=/shared/rewrites.yaml",
        str(rust_bin),
        "--no-banner",
        "ca",
        "install",
    ]
    res = subprocess.run(env_args, capture_output=True, text=True, check=False)
    if res.returncode == 0:
        print(f"[post_install] Glassgate CA trusted: {res.stdout.strip()}", file=sys.stderr)
    else:
        print(
            f"[post_install] Warning: glassgate ca install exited {res.returncode}: {res.stderr.strip()}",
            file=sys.stderr,
        )
        return

    removed_legacy = False
    for legacy_cert in (
        Path("/usr/local/share/ca-certificates/mitmproxy.crt"),
        Path("/usr/local/share/ca-certificates/egress-sentinel-ca.crt"),
        Path("/usr/local/share/ca-certificates/egress-sentinel-host-ca.crt"),
    ):
        if legacy_cert.exists():
            subprocess.run(["sudo", "rm", "-f", str(legacy_cert)], check=False)
            print(f"[post_install] Removed legacy CA cert {legacy_cert}", file=sys.stderr)
            removed_legacy = True
    if removed_legacy:
        subprocess.run(["sudo", "update-ca-certificates", "--fresh"], check=False)

    # `sudo ... glassgate ca install` runs with HOME=/root, so it misses the
    # vscode user's Chromium/Electron NSS store (~/.pki/nssdb). Populate it as
    # vscode directly whenever certutil (libnss3-tools) is installed.
    _trust_ca_in_user_nssdb(Path("/usr/local/share/ca-certificates/glassgate-ca.crt"), "Glassgate Root CA")
    _trust_ca_in_user_nssdb(Path("/usr/local/share/ca-certificates/glassgate-host-ca.crt"), "Glassgate Host Root CA")


def _trust_ca_in_user_nssdb(cert_path: Path, nickname: str) -> None:
    if not cert_path.is_file():
        return
    if subprocess.run(["which", "certutil"], capture_output=True, check=False).returncode != 0:
        return
    nss_dir = Path.home() / ".pki" / "nssdb"
    nss_dir.mkdir(parents=True, exist_ok=True)
    if not (nss_dir / "cert9.db").is_file():
        subprocess.run(
            ["certutil", "-d", f"sql:{nss_dir}", "-N", "--empty-password"],
            capture_output=True,
            check=False,
        )
    subprocess.run(
        ["certutil", "-d", f"sql:{nss_dir}", "-D", "-n", nickname],
        capture_output=True,
        check=False,
    )
    res = subprocess.run(
        ["certutil", "-d", f"sql:{nss_dir}", "-A", "-t", "C,,", "-n", nickname, "-i", str(cert_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 0:
        print(f"[post_install] Trusted {nickname} in {nss_dir}", file=sys.stderr)
    else:
        print(
            f"[post_install] Warning: certutil failed for {nickname}: {res.stderr.strip()}",
            file=sys.stderr,
        )


def setup_skills():
    """Ship skills/<name>/SKILL.md into Claude Code and Antigravity - no
    marketplace involved in either direction. Installs the reusable
    /usr/local/bin/sync-skills wrapper (skills/sync-skills.sh) and runs it
    once so skills are live immediately on container creation; re-run it
    manually any time to pick up edits.
    """
    sync_script = Path("/workspace/skills/sync-skills.sh")
    if not sync_script.exists():
        print("[post_install] No skills/sync-skills.sh found, skipping", file=sys.stderr)
        return

    # /usr/local/bin/sync-skills is symlinked by setup_sentinel(); just run it.
    result = subprocess.run(
        ["/usr/local/bin/sync-skills"], capture_output=True, text=True, check=False
    )
    for line in result.stdout.splitlines():
        print(f"[post_install] {line}", file=sys.stderr)
    if result.returncode != 0:
        print(
            f"[post_install] Warning: sync-skills exited {result.returncode}: {result.stderr}",
            file=sys.stderr,
        )


def setup_pkexec_shim():
    """Install the non-SUID pkexec(1) compatibility shim if missing or outdated.

    Keeps existing containers (built before Dockerfile added the shim) working
    without requiring a full image rebuild. Uses dpkg-divert so a later
    `apt-get install pkexec` cannot clobber /usr/bin/pkexec.
    """
    src = Path("/workspace/.devcontainer/bin/pkexec-shim.sh")
    if not src.is_file():
        return

    dest = Path("/usr/local/bin/pkexec")
    usr_bin = Path("/usr/bin/pkexec")
    try:
        needs_copy = not dest.is_file() or dest.read_bytes() != src.read_bytes()
    except OSError:
        needs_copy = True

    if needs_copy:
        res = subprocess.run(
            ["sudo", "-n", "install", "-D", "-m", "0755", str(src), str(dest)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            print(f"[post_install] Warning: failed to install {dest}: {res.stderr.strip()}", file=sys.stderr)
            return
        print(f"[post_install] Installed non-SUID pkexec shim -> {dest}", file=sys.stderr)

    needs_link = not usr_bin.is_symlink() or os.readlink(usr_bin) != str(dest)
    if needs_link:
        subprocess.run(
            ["sudo", "-n", "dpkg-divert", "--local", "--rename", "--add", str(usr_bin)],
            capture_output=True,
            text=True,
            check=False,
        )
        res = subprocess.run(
            ["sudo", "-n", "ln", "-sfn", str(dest), str(usr_bin)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            print(f"[post_install] Linked {usr_bin} -> {dest}", file=sys.stderr)
        else:
            print(f"[post_install] Warning: failed to link {usr_bin}: {res.stderr.strip()}", file=sys.stderr)


def main():
    """Run all post-install configuration."""
    print("[post_install] Starting post-install configuration...", file=sys.stderr)

    setup_onboarding_bypass()
    setup_devin_config()
    setup_claude_settings()
    setup_tmux_config()
    fix_directory_ownership()
    setup_global_gitignore()
    setup_restored_credentials()
    setup_pkexec_shim()
    setup_sentinel()
    setup_skills()

    print("[post_install] Configuration complete!", file=sys.stderr)


if __name__ == "__main__":
    main()
