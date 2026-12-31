"""Non-blocking, cached collectors for the ai-devcontainer-sandbox Control Panel.

All probes run with strict timeouts, `shell=False` fixed argv, and short TTL caches
so the SPA never blocks waiting on Docker or container subcommands.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .profiles import load_profiles
from .versions import check_releases, installed_versions, newer, panel_version, UI_UPDATE_TOOLS, PINNED_UPDATE_TOOLS

# Canonical tool list matching scripts/_tools.sh
TOOL_DEFS: list[dict[str, Any]] = [
    {"id": "claude", "key": "INSTALL_CLAUDE", "label": "Claude Code", "category": "agents", "desc": "Anthropic CLI + plugin marketplaces", "bin": "claude"},
    {"id": "multica", "key": "INSTALL_MULTICA", "label": "Multica", "category": "agents", "desc": "Multi-agent workspace CLI & local daemon", "bin": "multica"},
    {"id": "agy", "key": "INSTALL_AGY", "label": "Antigravity (agy)", "category": "agents", "desc": "Antigravity coding CLI", "bin": "agy"},
    {"id": "devin", "key": "INSTALL_DEVIN", "label": "Devin CLI", "category": "agents", "desc": "Devin autonomous coding CLI", "bin": "devin"},
    {"id": "cliproxy", "key": "INSTALL_CLIPROXY", "label": "CLIProxyAPI", "category": "gateways", "desc": "AI Gateway + WebUI (:8317+, auto-probed)", "bin": "cli-proxy-api", "port": 8317},
    {"id": "omniroute", "key": "INSTALL_OMNIROUTE", "label": "OmniRoute", "category": "gateways", "desc": "Multi-protocol AI Gateway (~3 GB, :20128)", "bin": "omniroute", "port": 20128},
    {"id": "aistudio2api", "key": "INSTALL_AISTUDIO2API", "label": "AIStudio2API", "category": "gateways", "desc": "Google AI Studio Gateway (:2048)", "bin": "aistudio2api", "port": 2048},
    {"id": "gflow", "key": "INSTALL_GFLOW", "label": "gflow-cli", "category": "gateways", "desc": "Google Flow MCP & Image Gateway (:8008+, auto-probed)", "bin": "gflow", "port": 8008},
    {"id": "kimi", "key": "INSTALL_KIMI", "label": "Kimi Code", "category": "agents", "desc": "Kimi Code CLI & WebUI (:58628)", "bin": "kimi", "port": 58628},
    {"id": "grok", "key": "INSTALL_GROK", "label": "Grok CLI", "category": "agents", "desc": "xAI Grok terminal agent", "bin": "grok"},
    {"id": "kiro", "key": "INSTALL_KIRO", "label": "Kiro CLI", "category": "agents", "desc": "AWS Kiro CLI (device-flow login)", "bin": "kiro-cli"},
    {"id": "vibe", "key": "INSTALL_VIBE", "label": "Mistral Vibe", "category": "agents", "desc": "Mistral Vibe CLI (API key login)", "bin": "vibe"},
    {"id": "cursor", "key": "INSTALL_CURSOR", "label": "Cursor CLI", "category": "agents", "desc": "Cursor agent CLI (~1.6 GB)", "bin": "agent"},
    {"id": "qoder-cli", "key": "INSTALL_QODER_CLI", "label": "Qoder CLI", "category": "agents", "desc": "Qoder CLI (opt-in, vendor qodercli)", "bin": "qodercli"},
    {"id": "qoder-ide", "key": "INSTALL_QODER_IDE", "label": "Qoder IDE", "category": "desktop", "desc": "Qoder IDE on :99 (opt-in, CDP :9337)", "bin": "qoder", "path": "/opt/qoder-ide/qoder-ide"},
    {"id": "trae-ide", "key": "INSTALL_TRAE_IDE", "label": "Trae IDE", "category": "desktop", "desc": "Trae intl desktop IDE on :99 (CDP :9335)", "bin": "trae-ide", "path": "/opt/trae-ide/trae"},
    {"id": "openwork", "key": "INSTALL_OPENWORK", "label": "OpenWork", "category": "desktop", "desc": "OpenWork desktop + opencode on :99 (CDP :9336)", "bin": "openwork", "path": "/opt/openwork/openwork"},
    {"id": "t3-code", "key": "INSTALL_T3_CODE", "label": "T3 Code", "category": "desktop", "desc": "T3 Code coding-agent control plane on :99 (CDP :9338, profile: coder)", "bin": "t3-code", "path": "/opt/t3-code/t3code"},
    {"id": "strix", "key": "INSTALL_STRIX", "label": "Strix", "category": "security", "desc": "AI pentest agent (profile: security)", "bin": "strix"},
    {"id": "decepticon", "key": "INSTALL_DECEPTION", "label": "Decepticon", "category": "security", "desc": "Red-team agent (profile: security)", "bin": "decepticon"},
    {"id": "openhack", "key": "INSTALL_OPENHACK", "label": "OpenHack", "category": "security", "desc": "AI source scanner + pentest harness, web dashboard (profile: security)", "bin": "openhack"},
    {"id": "rea", "key": "INSTALL_REA", "label": "REA", "category": "security", "desc": "Reverse-engineering MCP/CLI + Hopper demo + pwntools (profile: security)", "bin": "rea"},
    {"id": "sentinel", "key": "INSTALL_SENTINEL", "label": "Glasstap", "category": "security", "desc": "Pure-Rust L7 MITM proxy, policy guard & WebUI (:8090)", "bin": "glasstap", "port": 8090},
]

TOOL_IDS = tuple(t["id"] for t in TOOL_DEFS)
TOOL_BY_ID = {t["id"]: t for t in TOOL_DEFS}

# The tool-integration skill routes on tool category, so its profile list is
# derived from the catalog rather than restated in the frontend: a category only
# appears once a tool declares it, and each profile names the reference module
# the skill should load. `tests/test_profiles.py` fails if a module is renamed.
INTEGRATION_PROFILE_DEFS = {
    "agents": ("coding CLI", "use-case-coding-cli.md"),
    "gateways": ("AI gateway", "use-case-ai-gateway.md"),
    "desktop": ("desktop GUI app", "use-case-desktop-gui.md"),
    "security": ("security launcher", "use-case-security.md"),
}

PROFILE_PRESETS = load_profiles(pathlib.Path(__file__).resolve().parents[2], TOOL_IDS)


def integration_profiles() -> list[dict[str, Any]]:
    """Integration profiles offered by the panel, in catalog order."""
    profiles = []
    for category in dict.fromkeys(t["category"] for t in TOOL_DEFS):
        label, module = INTEGRATION_PROFILE_DEFS.get(category, (None, None))
        if not label:
            continue
        tools = [t["id"] for t in TOOL_DEFS if t["category"] == category]
        profiles.append({
            "id": category,
            "label": label,
            "module": "skills/tool-integration/references/" + module,
            "tools": tools,
            "tool_count": len(tools),
        })
    return profiles


def _run(cmd: list[str], *, cwd: pathlib.Path | None = None, timeout: float = 5.0) -> tuple[int, str, str]:
    try:
        res = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        return res.returncode, res.stdout, res.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except OSError as exc:
        return 127, "", str(exc)


def _probe_tcp(port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _parse_human_size(text: str) -> int:
    """Parse Docker stats sizes like '1.42GiB', '512MiB', '24.5kB', '0B'."""
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([a-zA-Z]+)\s*$", text.strip())
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2).lower()
    mult = {
        "b": 1,
        "kb": 1000, "kib": 1024,
        "mb": 1000**2, "mib": 1024**2,
        "gb": 1000**3, "gib": 1024**3,
        "tb": 1000**4, "tib": 1024**4,
    }.get(unit, 1)
    return int(val * mult)


def load_brand_config(workspace: pathlib.Path) -> dict[str, Any]:
    """Read brand metadata from .devcontainer/brand.env + optional brand.local.env."""
    brand: dict[str, Any] = {
        "name": "Glasscage",
        "cli": "gcage",
        "aliases": ["glasscage", "devc"],
        "tagline": "Isolated, transparent workstation for CLI and desktop AI tools",
        "repo": "https://github.com/chemouri/glasscage",
        "author": "chemouri",
    }
    key_map = {
        "BRAND_NAME": "name",
        "BRAND_CLI": "cli",
        "BRAND_TAGLINE": "tagline",
        "BRAND_REPO": "repo",
        "BRAND_AUTHOR": "author",
    }
    for fname in ("brand.env", "brand.local.env"):
        p = workspace / ".devcontainer" / fname
        if not p.is_file():
            continue
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            m = re.match(r"^(BRAND_[A-Z0-9_]+)\s*=\s*(.*)$", s)
            if not m:
                continue
            key = m.group(1)
            val = m.group(2).strip().strip("\"'")
            if key == "BRAND_ALIASES":
                brand["aliases"] = [a for a in val.split() if a]
            elif key in key_map and val:
                brand[key_map[key]] = val
    return brand


def parse_tools_env(workspace: pathlib.Path) -> dict[str, bool]:
    """Parse .devcontainer/tools.env + optional tools.local.env (mirrors scripts/_tools.sh)."""
    raw_vals: dict[str, str] = {}
    for fname in ("tools.env", "tools.local.env"):
        path = workspace / ".devcontainer" / fname
        if path.is_file():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"^\s*(INSTALL_[A-Z0-9_]+)\s*=\s*([^#\s]+)", line)
                if m:
                    raw_vals[m.group(1)] = m.group(2).strip("\"'").lower()
    result: dict[str, bool] = {}
    for tool in TOOL_DEFS:
        val = raw_vals.get(tool["key"], "1")
        result[tool["id"]] = val not in {"0", "false", "no", "off"}
    return result


def detect_active_profile(switches: dict[str, bool], profiles=None) -> str:
    off_now = {k for k, v in switches.items() if not v}
    for name, profile in (profiles or PROFILE_PRESETS).items():
        if off_now == profile['off']:
            return name
    return "custom"


def discover_desktop_apps(workspace: pathlib.Path) -> list[dict[str, Any]]:
    """Parse scripts/desktop-apps/*.conf safely (no bash execution)."""
    apps_dir = workspace / "scripts" / "desktop-apps"
    apps: list[dict[str, Any]] = []
    if not apps_dir.is_dir():
        return apps
    for conf in sorted(apps_dir.glob("*.conf")):
        app_id = conf.stem
        text = conf.read_text(encoding="utf-8", errors="replace")
        def _grab(var: str, default: str = "", _text: str = text) -> str:
            m = re.search(rf'^\s*{var}=(?:"([^"]*)"|\'([^\']*)\'|([^#\s]+))', _text, re.M)
            if not m:
                return default
            raw = m.group(1) or m.group(2) or m.group(3) or default
            # Resolve simple ${VAR:-default} shells
            dm = re.match(r"^\$\{[A-Z0-9_]+:-([^}]+)\}$", raw)
            return dm.group(1) if dm else raw

        cdp_raw = _grab("DESKTOP_CDP_PORT", "")
        cdp_port = int(cdp_raw) if cdp_raw.isdigit() else None
        apps.append({
            "id": app_id,
            "display_name": _grab("DESKTOP_DISPLAY_NAME", app_id),
            "protocol": _grab("DESKTOP_URL_PROTOCOL", ""),
            "cdp_port": cdp_port,
            "install_dir": _grab("DESKTOP_INSTALL_DIR", f"/opt/{app_id}"),
            "scratch_dir": _grab("DESKTOP_SCRATCH_DIR", f"/scratchpad/{app_id}"),
        })
    return apps


def _expand_local_env(raw: str) -> str:
    """Expand devcontainer ${localEnv:VAR:default} expressions using host os.environ."""
    def _sub(m: re.Match[str]) -> str:
        var, default = m.group(1), m.group(2) or ""
        return os.environ.get(var) or default
    return re.sub(r"\$\{localEnv:([A-Za-z0-9_]+)(?::([^}]*))?\}", _sub, raw)


def parse_app_ports(
    workspace: pathlib.Path,
    *,
    live_bindings: dict[int, int] | None = None,
) -> list[dict[str, Any]]:
    """Extract loopback appPort mappings from .devcontainer/devcontainer.json (JSONC)."""
    dc_path = workspace / ".devcontainer" / "devcontainer.json"
    if not dc_path.is_file():
        return []
    text = dc_path.read_text(encoding="utf-8", errors="replace")
    block_m = re.search(r'"appPort"\s*:\s*\[(.*?)\]', text, re.S)
    if not block_m:
        return []
    labels_by_cport = {
        8317: "CLIProxyAPI Gateway",
        20128: "OmniRoute Gateway",
        2048: "AIStudio2API Gateway",
        2050: "AIStudio2API Preview",
        8007: "Gemini-Web2API Gateway",
        58627: "Kimi Code Web",
        7900: "Virtual Desktop (noVNC)",
        8090: "Glassgate Web UI",
    }
    expanded_block = _expand_local_env(block_m.group(1))
    ports: list[dict[str, Any]] = []
    for m in re.finditer(r'"(127\.0\.0\.1):([^:"]+):(\d+)"', expanded_block):
        hp_raw = m.group(2)
        cp = int(m.group(3))
        if live_bindings and cp in live_bindings:
            hp = int(live_bindings[cp])
        elif hp_raw.isdigit():
            hp = int(hp_raw)
        else:
            continue
        ports.append({
            "bind": m.group(1),
            "host_port": hp,
            "container_port": cp,
            "label": labels_by_cport.get(cp, f"Port {hp}"),
            "persistent": True,
            "listening": _probe_tcp(hp),
        })
    return ports


def read_claude_pin(workspace: pathlib.Path) -> str | None:
    pin_file = workspace / ".devcontainer" / "claude-version"
    if not pin_file.is_file():
        return None
    for line in pin_file.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            return s
    return None


def read_links_registry(workspace: pathlib.Path) -> list[dict[str, Any]]:
    reg = workspace / "links" / "registry.json"
    if not reg.is_file():
        return []
    try:
        data = json.loads(reg.read_text(encoding="utf-8"))
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        name = str(item["name"])
        raw_path = str(item.get("path", ""))
        expanded = raw_path.replace("${localEnv:HOME}", str(pathlib.Path.home()))
        out.append({
            "name": name,
            "host_path": raw_path,
            "expanded_path": expanded,
            "host_exists": pathlib.Path(expanded).exists(),
            "container_path": f"/links/{name}",
            "ro": bool(item.get("ro", False)),
            "enabled": bool(item.get("enabled", True)),
        })
    return out


def read_skills_catalog(workspace: pathlib.Path) -> list[dict[str, Any]]:
    """Parse skills/*/SKILL.md frontmatter for the Integrations Prompt Hub."""
    skills_dir = workspace / "skills"
    out: list[dict[str, Any]] = []
    if not skills_dir.is_dir():
        return out
    for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
        text = skill_md.read_text(encoding="utf-8", errors="replace")
        name = skill_md.parent.name
        desc = ""
        fm = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
        if fm:
            for line in fm.group(1).splitlines():
                if line.startswith("name:"):
                    name = line.split(":", 1)[1].strip().strip("\"'")
                elif line.startswith("description:"):
                    desc = line.split(":", 1)[1].strip().strip("\"'")
        out.append({
            "id": skill_md.parent.name,
            "name": name,
            "description": desc,
            "path": f"skills/{skill_md.parent.name}/SKILL.md",
        })
    return out


class SandboxCollector:
    """Thread-safe, TTL-cached collector for host + devcontainer telemetry."""

    def __init__(self, workspace: pathlib.Path) -> None:
        self.workspace = workspace.resolve()
        # Report loaded code, not merely the selected workspace checkout.
        self.running_version = panel_version(pathlib.Path(__file__).resolve().parents[2])
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, Any]] = {}
        # Bumped by every invalidate(). A probe that started before a job
        # changed the sandbox must not write its stale answer back into the
        # cache after the job cleared it, or the refresh the job triggers
        # would read the old state (e.g. VPN still down after `vpn up`).
        self._generation = 0

    def invalidate(self, *keys: str) -> None:
        with self._lock:
            self._generation += 1
            if not keys:
                self._cache.clear()
            else:
                for k in keys:
                    self._cache.pop(k, None)

    def _cached(self, key: str, ttl: float, fn) -> Any:
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None and (now - hit[0]) < ttl:
                return hit[1]
            generation = self._generation
        val = fn()
        with self._lock:
            if generation == self._generation:
                self._cache[key] = (time.monotonic(), val)
        return val

    # ---- Container discovery ----

    def find_container(self) -> dict[str, Any]:
        return self._cached("container", 2.5, self._probe_container)

    def _probe_container(self) -> dict[str, Any]:
        label = f"devcontainer.local_folder={self.workspace}"
        rc, out, err = _run(
            ["docker", "ps", "-a", "--filter", f"label={label}", "--format", "{{json .}}"],
            timeout=4.0,
        )
        if rc != 0:
            return {
                "state": "docker_unavailable",
                "running": False,
                "id": None,
                "short_id": None,
                "name": None,
                "image": None,
                "status_text": err.strip() or "Docker unreachable",
                "workspace": str(self.workspace),
            }
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        if not lines:
            return {
                "state": "missing",
                "running": False,
                "id": None,
                "short_id": None,
                "name": None,
                "image": None,
                "status_text": "No container created yet",
                "workspace": str(self.workspace),
            }
        try:
            row = json.loads(lines[0])
        except ValueError:
            return {"state": "unknown", "running": False, "status_text": lines[0], "workspace": str(self.workspace)}

        cid = row.get("ID", "")
        state = (row.get("State") or "").lower()
        running = state == "running"
        mounts_count = 0
        started_at = None
        port_bindings: dict[int, int] = {}
        if cid:
            irc, iout, _ = _run(
                ["docker", "inspect", cid, "--format", "{{.State.StartedAt}}|{{len .Mounts}}|{{json .HostConfig.PortBindings}}"],
                timeout=3.0,
            )
            if irc == 0 and "|" in iout:
                parts = iout.strip().split("|", 2)
                started_at = parts[0]
                if len(parts) > 1 and parts[1].isdigit():
                    mounts_count = int(parts[1])
                if len(parts) > 2 and parts[2]:
                    try:
                        raw_pb = json.loads(parts[2]) or {}
                        for spec, binds in raw_pb.items():
                            cport_s = str(spec).split("/", 1)[0]
                            if cport_s.isdigit() and isinstance(binds, list) and binds:
                                hp_s = str((binds[0] or {}).get("HostPort") or "")
                                if hp_s.isdigit():
                                    port_bindings[int(cport_s)] = int(hp_s)
                    except ValueError:
                        pass

        return {
            "state": state or ("running" if running else "stopped"),
            "running": running,
            "id": cid,
            "short_id": cid[:12],
            "name": row.get("Names"),
            "image": row.get("Image"),
            "status_text": row.get("Status", ""),
            "started_at": started_at,
            "mounts_count": mounts_count,
            "port_bindings": port_bindings,
            "workspace": str(self.workspace),
        }

    def _probe_autostart(self) -> dict[str, Any]:
        unit = pathlib.Path.home() / ".config" / "systemd" / "user" / f"devc-{self.workspace.name}.service"
        installed = unit.is_file()
        enabled = False
        if installed and shutil.which("systemctl"):
            rc, out, _ = _run(["systemctl", "--user", "is-enabled", unit.name], timeout=2.0)
            enabled = rc == 0 and "enabled" in out
        return {"installed": installed, "enabled": enabled, "unit": unit.name}

    # ---- Batched fast in-container probe ----

    def _probe_container_snapshot(self, cid: str) -> dict[str, Any]:
        """Single fast docker-exec script probing services, VPN, display, installed tools, disks & procs."""
        desktop_apps = discover_desktop_apps(self.workspace)
        apps_spec = " ".join(f"{a['id']}:{a['cdp_port'] or 0}:{a['install_dir']}" for a in desktop_apps)

        # Pure read-only inspection script executed inside the container (zero side effects)
        probe_sh = r'''
set +e
python3 - "$@" <<'PY'
import json, os, pathlib, re, shutil, socket, subprocess, sys

def pid_alive(pid_file, fallback_pgrep=None):
    p = pathlib.Path(pid_file)
    if p.is_file():
        try:
            pid = int(p.read_text().strip().splitlines()[0])
            if pid > 1 and pathlib.Path(f"/proc/{pid}").exists():
                return pid
        except Exception:
            pass
    if fallback_pgrep:
        try:
            r = subprocess.run(["pgrep", "-f", fallback_pgrep], capture_output=True, text=True, timeout=1.5)
            if r.returncode == 0 and r.stdout.strip():
                return int(r.stdout.strip().splitlines()[0])
        except Exception:
            pass
    return None

def tcp_open(port):
    if not port:
        return False
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.15):
            return True
    except OSError:
        return False

# 1. Display
disp_backend = "tigervnc"
bf = pathlib.Path("/shared/logs/display-backend.state")
if bf.is_file():
    disp_backend = bf.read_text(errors="replace").strip() or disp_backend
disp_pid = pid_alive("/shared/logs/display-server.pid", "Xtigervnc :99") or pid_alive("/shared/logs/display-xvfb.pid", "Xvfb :99")
novnc_pid = pid_alive("/shared/logs/display-novnc.pid", "novnc-gate\\.py")
res_str = ""
if disp_pid:
    try:
        r = subprocess.run(["xdpyinfo"], env={**os.environ, "DISPLAY": ":99"}, capture_output=True, text=True, timeout=1.2)
        m = re.search(r"dimensions:\s*(\d+x\d+)", r.stdout)
        if m:
            res_str = m.group(1)
    except Exception:
        pass

# 2. Desktop apps
desktop_apps = []
for spec in sys.argv[1:]:
    parts = spec.split(":", 2)
    if len(parts) != 3:
        continue
    aid, cdp_s, idir = parts
    cdp = int(cdp_s) if cdp_s.isdigit() and int(cdp_s) > 0 else None
    installed = pathlib.Path(idir).exists() or bool(shutil.which(aid))
    pid = pid_alive(f"/shared/logs/desktop-{aid}.pid") or pid_alive(f"/shared/logs/{aid}.pid")
    cdp_up = tcp_open(cdp) if cdp else False
    running = bool(pid) or cdp_up
    desktop_apps.append({
        "id": aid, "installed": installed, "running": running,
        "pid": pid, "cdp_port": cdp, "cdp_ready": cdp_up,
    })

# 3. Gateways
gateways = {
    "cliproxy": {
        "running": bool(pid_alive("/shared/logs/cliproxy.pid", "cli-proxy-api")) or tcp_open(8317),
        "installed": bool(shutil.which("cli-proxy-api")) or pathlib.Path("/usr/local/bin/cli-proxy-api").exists(),
        "port": 8318,
    },
    "omniroute": {
        "running": bool(pid_alive("/shared/logs/omniroute.pid", "omniroute")) or tcp_open(20128),
        "installed": bool(shutil.which("omniroute")) or pathlib.Path("/opt/omniroute").exists(),
        "port": 20128,
    },
    "aistudio2api": {
        "running": bool(pid_alive("/shared/logs/aistudio2api.pid", "aistudio2api")) or tcp_open(2048),
        "installed": pathlib.Path("/opt/aistudio2api").exists() or bool(shutil.which("aistudio2api")),
        "port": 2048,
    },
    "geminiweb": {
        "running": bool(pid_alive("/shared/logs/gemini-web2api.pid", "gemini-web2api")) or tcp_open(8007),
        "installed": pathlib.Path("/opt/gemini-web2api").exists() or bool(shutil.which("gemini-web2api")),
        "port": 8007,
    },
    "gflow": {
        "running": bool(pid_alive("/shared/logs/gflow.pid", "gflow")) or tcp_open(8008),
        "installed": pathlib.Path("/opt/gflow/bin/gflow").exists() or bool(shutil.which("gflow")),
        "port": 8008,
    },
    "kimi-web": {
        "running": tcp_open(58627),
        "installed": bool(shutil.which("kimi")),
        "port": 58628,
    },
}

# 4. Glasstap (Egress Guard)
sentinel_pid = (
    pid_alive("/shared/daemon.pid", "glasstap")
    or pid_alive("/shared/daemon.pid", "glassgate")
    or pid_alive("/shared/logs/sentinel.pid")
)
sentinel_ui = tcp_open(8090)
if not sentinel_ui:
    try:
        for _bp in ("/run/glasstap-ui.bind", "/run/glassgate-ui.bind"):
            _bf = pathlib.Path(_bp)
            _bh = _bf.read_text(encoding="utf-8", errors="replace").strip() if _bf.is_file() else ""
            if _bh:
                with socket.create_connection((_bh, 8090), timeout=0.3):
                    sentinel_ui = True
                break
    except OSError:
        pass
sentinel_installed = (
    bool(shutil.which("glasstap"))
    or pathlib.Path("/usr/local/bin/glasstap").exists()
    or bool(shutil.which("glassgate"))
    or pathlib.Path("/usr/local/bin/glassgate").exists()
)

# 5. VPN
vpn_pid = pid_alive("/shared/logs/vpn.pid", "openvpn")
tun0_up = pathlib.Path("/sys/class/net/tun0").exists()
# The dev user's state first: this probe runs as root under docker exec, and a
# root-owned ".riseup-vpn" is debris from a sudo'd vpn-ctl.sh run - reading it
# reports preferences the sandbox is not actually using.
vpn_prefs = {}
for pf in [pathlib.Path("/home/vscode/.riseup-vpn/prefs"),
           pathlib.Path.home() / ".riseup-vpn" / "prefs",
           pathlib.Path("/scratchpad/vpn/backup/prefs")]:
    if pf.is_file():
        for ln in pf.read_text(errors="replace").splitlines():
            if "=" in ln and not ln.strip().startswith("#"):
                k, v = ln.split("=", 1)
                vpn_prefs[k.strip()] = v.strip()
        break
vpn_locations = []
for ef in [pathlib.Path("/home/vscode/.riseup-vpn/eip-service.json"),
           pathlib.Path.home() / ".riseup-vpn" / "eip-service.json",
           pathlib.Path("/scratchpad/vpn/backup/eip-service.json")]:
    if ef.is_file():
        try:
            edata = json.loads(ef.read_text(errors="replace"))
            locs = edata.get("locations") or {}
            for k, v in locs.items():
                if isinstance(v, dict):
                    vpn_locations.append(v.get("name") or k)
            vpn_locations = sorted(set(vpn_locations))
        except Exception:
            pass
        break

# What the kernel is doing, not only what the user asked for. The two drift
# apart on purpose - a teardown disarms the chain but keeps the promise so the
# next connect re-arms it - and reporting the preference as state once showed
# the switch "off" while every outbound packet was being rejected.
vpn_killswitch = False
try:
    vpn_killswitch = subprocess.run(
        ["iptables", "-C", "OUTPUT", "-j", "VPNKILL"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
    ).returncode == 0
except Exception:
    pass

# 6. Installed binaries check for all tools
bin_checks = {
    "claude": bool(shutil.which("claude")),
    "multica": bool(shutil.which("multica")),
    "agy": bool(shutil.which("agy")),
    "devin": bool(shutil.which("devin")),
    "cliproxy": gateways["cliproxy"]["installed"],
    "omniroute": gateways["omniroute"]["installed"],
    "aistudio2api": gateways["aistudio2api"]["installed"],
    "gflow": gateways["gflow"]["installed"],
    "kimi": bool(shutil.which("kimi")),
    "grok": bool(shutil.which("grok")),
    "kiro": bool(shutil.which("kiro-cli")) or bool(shutil.which("kiro")),
    "vibe": bool(shutil.which("vibe")),
    "cursor": bool(shutil.which("agent")) or bool(shutil.which("cursor-agent")),
    "qoder-cli": bool(shutil.which("qodercli")),
    "qoder-ide": pathlib.Path("/opt/qoder-ide/qoder-ide").exists(),
    "trae-ide": pathlib.Path("/opt/trae-ide/trae").exists(),
    "openwork": pathlib.Path("/opt/openwork/openwork").exists(),
    "t3-code": pathlib.Path("/opt/t3-code/t3code").exists(),
    "strix": bool(shutil.which("strix")),
    "decepticon": bool(shutil.which("decepticon")),
    "openhack": bool(shutil.which("openhack")),
    "rea": bool(shutil.which("rea")) or pathlib.Path("/opt/npm-global/bin/rea").exists(),
    "sentinel": sentinel_installed,
}

# 7. Disk usage on key mount points
disks = []
seen_dev = set()
for mp in ["/", "/workspace", "/shared", "/scratchpad"]:
    p = pathlib.Path(mp)
    if not p.exists():
        continue
    try:
        st = os.stat(mp)
        du = shutil.disk_usage(mp)
        disks.append({
            "mount": mp,
            "total_bytes": du.total,
            "used_bytes": du.used,
            "free_bytes": du.free,
            "pct": round((du.used / du.total) * 100, 1) if du.total else 0.0,
            "shared_fs": st.st_dev in seen_dev,
        })
        seen_dev.add(st.st_dev)
    except OSError:
        pass

# 8. Top processes (CPU sorted)
procs = []
try:
    pr = subprocess.run(
        ["ps", "-eo", "pid=,user=,pcpu=,pmem=,rss=,etime=,comm=,args=", "--sort=-pcpu"],
        capture_output=True, text=True, timeout=2.0
    )
    if pr.returncode == 0:
        for ln in pr.stdout.splitlines():
            parts = ln.strip().split(None, 7)
            if len(parts) < 7:
                continue
            comm = parts[6]
            args = parts[7] if len(parts) > 7 else comm
            if comm == "ps" or "python3 - " in args:
                continue
            procs.append({
                "pid": int(parts[0]) if parts[0].isdigit() else 0,
                "user": parts[1],
                "cpu_pct": float(parts[2]),
                "mem_pct": float(parts[3]),
                "rss_kb": int(parts[4]) if parts[4].isdigit() else 0,
                "elapsed": parts[5],
                "comm": comm,
                "args": args[:180],
            })
            if len(procs) >= 25:
                break
except Exception:
    pass

print(json.dumps({
    "display": {
        "running": bool(disp_pid) and bool(novnc_pid),
        "x_running": bool(disp_pid),
        "novnc_running": bool(novnc_pid),
        "backend": disp_backend,
        "resolution": res_str or "1920x1080",
        "port": 7900,
    },
    "desktop_apps": desktop_apps,
    "gateways": gateways,
    "sentinel": {
        "installed": sentinel_installed,
        "running": bool(sentinel_pid) or sentinel_ui,
        "ui_running": sentinel_ui,
        "pid": sentinel_pid,
        "port": 8090,
    },
    "vpn": {
        "connected": bool(vpn_pid) and tun0_up,
        "pid": vpn_pid,
        "tun0": tun0_up,
        "location": vpn_prefs.get("LOCATION", "Amsterdam"),
        "autostart": vpn_prefs.get("AUTOSTART", "1") == "1",
        "killswitch": vpn_killswitch,
        "killswitch_pref": vpn_prefs.get("KILLSWITCH", "0") == "1",
        "locations": vpn_locations or ["Amsterdam", "Miami", "Montreal", "New York City", "Paris", "Seattle"],
    },
    "installed_tools": bin_checks,
    "disks": disks,
    "processes": procs,
}))
PY
'''
        cmd = ["docker", "exec", cid, "bash", "-c", probe_sh, "_"]
        if apps_spec:
            cmd.extend(apps_spec.split())
        rc, out, _ = _run(cmd, timeout=6.0)
        if rc == 0 and out.strip():
            try:
                return json.loads(out.strip())
            except ValueError:
                pass
        return {}

    def container_snapshot(self) -> dict[str, Any]:
        container = self.find_container()
        if not container.get("running") or not container.get("id"):
            return {}
        cid = container["id"]
        return self._cached(f"snap:{cid}", 3.0, lambda: self._probe_container_snapshot(cid))

    # ---- Docker stats (CPU/RAM/Net/Block/PIDs) ----

    def _probe_docker_stats(self, cid: str) -> dict[str, Any]:
        rc, out, _ = _run(
            ["docker", "stats", "--no-stream", "--format", "{{json .}}", cid],
            timeout=5.0,
        )
        if rc != 0 or not out.strip():
            return {}
        try:
            row = json.loads(out.strip().splitlines()[0])
        except ValueError:
            return {}
        cpu_s = str(row.get("CPUPerc", "0%")).rstrip("%")
        mem_p_s = str(row.get("MemPerc", "0%")).rstrip("%")
        mem_usage = str(row.get("MemUsage", "0B / 0B"))
        mem_used_s, _, mem_lim_s = mem_usage.partition("/")
        net_io = str(row.get("NetIO", "0B / 0B"))
        blk_io = str(row.get("BlockIO", "0B / 0B"))
        pids_s = str(row.get("PIDs", "0"))
        return {
            "cpu_pct": round(float(cpu_s), 2) if re.match(r"^[0-9.]+$", cpu_s) else 0.0,
            "mem_pct": round(float(mem_p_s), 2) if re.match(r"^[0-9.]+$", mem_p_s) else 0.0,
            "mem_used_str": mem_used_s.strip(),
            "mem_limit_str": mem_lim_s.strip(),
            "mem_used_bytes": _parse_human_size(mem_used_s),
            "mem_limit_bytes": _parse_human_size(mem_lim_s),
            "net_io": net_io.strip(),
            "block_io": blk_io.strip(),
            "pids": int(pids_s) if pids_s.isdigit() else 0,
        }

    # ---- Egress policy (read directly from host bind-mounted shared/) ----

    def read_egress_summary(self) -> dict[str, Any]:
        policy_file = self.workspace / "shared" / "egress.yaml"
        if not policy_file.is_file():
            policy_file = self.workspace / ".devcontainer" / "sentinel" / "egress.yaml"
        mode = "enforce"
        enabled = True
        default_action = "allow"
        services: list[dict[str, Any]] = []
        if policy_file.is_file():
            try:
                text = policy_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            if text:
                m_mode = re.search(r'^mode:\s*"?([a-zA-Z]+)"?', text, re.M)
                if m_mode:
                    mode = m_mode.group(1).lower()
                m_en = re.search(r'^enabled:\s*"?([a-zA-Z]+)"?', text, re.M)
                if m_en:
                    enabled = m_en.group(1).lower() not in {"false", "0", "no"}
                m_def = re.search(r'^default_action:\s*"?([a-zA-Z]+)"?', text, re.M)
                if m_def:
                    default_action = m_def.group(1).lower()
                # Lightweight YAML service name scan (no PyYAML dependency required)
                cur: dict[str, Any] | None = None
                in_list: str | None = None
                for ln in text.splitlines():
                    sm = re.match(r'^\s*-\s+name:\s*"?([^"#\n]+)"?', ln)
                    if sm:
                        cur = {"name": sm.group(1).strip(), "enabled": True, "allowed": 0, "blocked": 0}
                        services.append(cur)
                        in_list = None
                        continue
                    if cur is not None:
                        if re.match(r'^\s+enabled:\s*(false|no|0)\b', ln, re.I):
                            cur["enabled"] = False
                        elif re.match(r'^\s+allowed_domains:\s*', ln):
                            in_list = "allowed"
                        elif re.match(r'^\s+blocked_domains:\s*', ln):
                            in_list = "blocked"
                        elif re.match(r'^\s+[a-z_]+:', ln):
                            in_list = None
                        elif in_list and re.match(r'^\s+-\s+', ln):
                            cur[in_list] += 1

        viol_file = self.workspace / "shared" / "logs" / "egress-violations.log"
        violations_count = 0
        recent_violations: list[str] = []
        if viol_file.is_file():
            vtext = ""
            try:
                vtext = viol_file.read_text(encoding="utf-8", errors="replace")
            except PermissionError:
                container = self.find_container()
                cid = container.get("id") if container.get("running") else None
                if cid:
                    rc, out, _ = _run(
                        ["docker", "exec", "-u", "0", str(cid), "tail", "-n", "250", "/shared/logs/egress-violations.log"],
                        timeout=3.0,
                    )
                    if rc == 0:
                        vtext = out
            except OSError:
                vtext = ""
            if vtext:
                vlines = [ln for ln in vtext.splitlines() if ln.strip()]
                violations_count = len(vlines)
                recent_violations = vlines[-25:][::-1]

        return {
            "enabled": enabled,
            "mode": mode,
            "default_action": default_action,
            "policy_path": str(policy_file.relative_to(self.workspace)) if policy_file.is_file() else None,
            "services": services,
            "violations_count": violations_count,
            "recent_violations": recent_violations,
        }

    def read_dynamic_forwards(self) -> list[dict[str, Any]]:
        rc, out, _ = _run([str(self.workspace / "scripts" / "forward-port.sh"), "list"], cwd=self.workspace, timeout=3.0)
        forwards: list[dict[str, Any]] = []
        if rc != 0:
            return forwards
        for ln in out.splitlines():
            # Typical lines: 127.0.0.1:3001 -> container:3000  (pid 12345, alive)
            m = re.search(r"127\.0\.0\.1:(\d+)\s*->\s*[^:]+:(\d+)(.*)", ln)
            if m:
                forwards.append({
                    "host_port": int(m.group(1)),
                    "container_port": int(m.group(2)),
                    "detail": m.group(3).strip(),
                    "stale": "stale" in m.group(3).lower() or "dead" in m.group(3).lower(),
                })
        return forwards

    def read_host_ports(self) -> list[str]:
        rc, out, _ = _run([str(self.workspace / "scripts" / "host-port.sh"), "list"], cwd=self.workspace, timeout=3.0)
        if rc != 0:
            return []
        lines = [ln.strip() for ln in out.splitlines() if ln.strip() and not ln.lower().startswith("no host ports")]
        return lines

    # ---- High-level API payload builders ----

    def get_overview(self, security_posture: dict[str, Any], active_jobs: list[dict[str, Any]]) -> dict[str, Any]:
        container = self.find_container()
        switches = parse_tools_env(self.workspace)
        profile = detect_active_profile(switches, load_profiles(self.workspace, TOOL_IDS))
        autostart = self._cached("autostart", 10.0, self._probe_autostart)
        egress = self.read_egress_summary()
        live_bindings = container.get("port_bindings") or {}
        app_ports = parse_app_ports(self.workspace, live_bindings=live_bindings)
        cliproxy_port = live_bindings.get(8317) or next((p["host_port"] for p in app_ports if p["container_port"] == 8317), 8317)
        snap = self.container_snapshot() if container.get("running") else {}
        installed_map = snap.get("installed_tools") or {}

        drift_tools = []
        if container.get("running") and installed_map:
            for tid, want in switches.items():
                have = installed_map.get(tid)
                if have is not None and bool(want) != bool(have):
                    drift_tools.append({"id": tid, "configured": want, "installed": have})

        # Quick deep-links to companion web surfaces
        quick_links = [
            {
                "id": "desktop",
                "label": "Virtual Desktop",
                "sub": "noVNC :7900 · TigerVNC · token",
                "url": "http://127.0.0.1:7900/",
                "port": 7900,
                "up": bool((snap.get("display") or {}).get("running")) if snap else _probe_tcp(7900),
                "kind": "desktop",
                "needs_auth_url": True,
            },
            {
                "id": "sentinel",
                "label": "Glasstap",
                "sub": f"L7 Proxy · {egress['mode'].upper()} · :8090",
                "url": "http://127.0.0.1:8090",
                "port": 8090,
                "up": bool((snap.get("sentinel") or {}).get("ui_running")) if snap else _probe_tcp(8090),
                "kind": "sentinel",
                "needs_auth_url": True,
            },
            {
                "id": "cliproxy",
                "label": "CLIProxyAPI",
                "sub": f"AI Gateway · :{cliproxy_port}",
                "url": f"http://127.0.0.1:{cliproxy_port}/management.html",
                "port": cliproxy_port,
                "up": bool(((snap.get("gateways") or {}).get("cliproxy") or {}).get("running")) if snap else _probe_tcp(cliproxy_port),
                "kind": "gateway",
            },
            {
                "id": "omniroute",
                "label": "OmniRoute",
                "sub": "AI Gateway · :20128",
                "url": "http://127.0.0.1:20128",
                "port": 20128,
                "up": bool(((snap.get("gateways") or {}).get("omniroute") or {}).get("running")) if snap else _probe_tcp(20128),
                "kind": "gateway",
            },
            {
                "id": "aistudio2api",
                "label": "AIStudio2API",
                "sub": "Google AI Studio · :2048",
                "url": "http://127.0.0.1:2048",
                "port": 2048,
                "up": bool(((snap.get("gateways") or {}).get("aistudio2api") or {}).get("running")) if snap else _probe_tcp(2048),
                "kind": "gateway",
            },
            {
                "id": "geminiweb",
                "label": "Gemini-Web2API",
                "sub": "Gemini Web · :8007",
                "url": "http://127.0.0.1:8007",
                "port": 8007,
                "up": bool(((snap.get("gateways") or {}).get("geminiweb") or {}).get("running")) if snap else _probe_tcp(8007),
                "kind": "gateway",
            },
            {
                "id": "gflow",
                "label": "gflow-cli",
                "sub": "Google Flow · :8008",
                "url": "http://127.0.0.1:8008",
                "port": 8008,
                "up": bool(((snap.get("gateways") or {}).get("gflow") or {}).get("running")) if snap else _probe_tcp(8008),
                "kind": "gateway",
            },
            {
                "id": "kimi-web",
                "label": "Kimi Web",
                "sub": "Kimi Code UI · :58628",
                "url": "http://127.0.0.1:58628",
                "port": 58628,
                "up": bool(((snap.get("gateways") or {}).get("kimi-web") or {}).get("running")) if snap else _probe_tcp(58628),
                "kind": "gateway",
            },
        ]

        running_services = sum(1 for q in quick_links if q["up"])
        desktop_running = sum(1 for a in (snap.get("desktop_apps") or []) if a.get("running"))
        vpn_info = snap.get("vpn") or {"connected": False, "location": "Amsterdam"}

        return {
            "ts": int(time.time()),
            "brand": load_brand_config(self.workspace),
            "workspace_name": self.workspace.name,
            "workspace_path": str(self.workspace),
            "container": container,
            "profile": profile,
            "tools_enabled_count": sum(1 for v in switches.values() if v),
            "tools_total_count": len(switches),
            "drift_tools": drift_tools,
            "claude_pin": read_claude_pin(self.workspace),
            "autostart": autostart,
            "egress": {
                "mode": egress["mode"],
                "enabled": egress["enabled"],
                "violations_count": egress["violations_count"],
            },
            "vpn": {
                "connected": bool(vpn_info.get("connected")),
                "location": vpn_info.get("location", "Amsterdam"),
                "killswitch": bool(vpn_info.get("killswitch", False)),
                "killswitch_pref": bool(vpn_info.get("killswitch_pref", False)),
            },
            "running_services_count": running_services + desktop_running,
            "total_services_count": len(quick_links) + len(snap.get("desktop_apps") or []),
            "quick_links": quick_links,
            "app_ports_count": len(app_ports),
            "links_count": len(read_links_registry(self.workspace)),
            "security": security_posture,
            "running_version": self.running_version,
            "active_jobs": active_jobs,
        }

    def get_vitals(self) -> dict[str, Any]:
        container = self.find_container()
        if not container.get("running") or not container.get("id"):
            return {
                "ts": int(time.time()),
                "running": False,
                "stats": None,
                "disks": [],
                "processes": [],
            }
        cid = container["id"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_stats = pool.submit(self._cached, f"stats:{cid}", 2.0, lambda: self._probe_docker_stats(cid))
            f_snap = pool.submit(self.container_snapshot)
            stats = f_stats.result()
            snap = f_snap.result()
        return {
            "ts": int(time.time()),
            "running": True,
            "container_id": container["short_id"],
            "stats": stats,
            "disks": snap.get("disks") or [],
            "processes": snap.get("processes") or [],
        }

    def get_services(self) -> dict[str, Any]:
        container = self.find_container()
        switches = parse_tools_env(self.workspace)
        snap = self.container_snapshot() if container.get("running") else {}
        egress = self.read_egress_summary()
        discovered_apps = discover_desktop_apps(self.workspace)
        live_apps = {a["id"]: a for a in (snap.get("desktop_apps") or [])}

        tool_states = {t['id']: t for t in self.get_tools()['tools']}
        desktop_apps = []
        for app in discovered_apps:
            live = live_apps.get(app["id"], {})
            desktop_apps.append({
                **app,
                "enabled_in_tools": switches.get(app["id"], True),
                "installed": bool(live.get("installed", False)),
                "rebuild_needed": switches.get(app['id'], True) and not bool(live.get('installed', False)),
                "update_pinned": tool_states.get(app['id'], {}).get('update_pinned', False),
                "update_supported": tool_states.get(app['id'], {}).get('update_supported', False),
                "version": tool_states.get(app['id'], {}).get('version'),
                "upstream": tool_states.get(app['id'], {}).get('upstream'),
                "update_available": tool_states.get(app['id'], {}).get('update_available', False),
                "running": bool(live.get("running", False)),
                "cdp_ready": bool(live.get("cdp_ready", False)),
                "pid": live.get("pid"),
            })

        live_bindings = container.get("port_bindings") or {}
        app_ports = parse_app_ports(self.workspace, live_bindings=live_bindings)
        cliproxy_port = live_bindings.get(8317) or next((p["host_port"] for p in app_ports if p["container_port"] == 8317), 8317)
        gflow_port = live_bindings.get(8008) or next((p["host_port"] for p in app_ports if p["container_port"] == 8008), 8008)
        gw_live = snap.get("gateways") or {}
        gateways = [
            {"id": "cliproxy", "label": "CLIProxyAPI", "port": cliproxy_port, "url": f"http://127.0.0.1:{cliproxy_port}/management.html", "controllable": True, "tool": "cliproxy"},
            {"id": "omniroute", "label": "OmniRoute", "port": 20128, "url": "http://127.0.0.1:20128", "controllable": True, "tool": "omniroute"},
            {"id": "aistudio2api", "label": "AIStudio2API", "port": 2048, "url": "http://127.0.0.1:2048", "controllable": True, "tool": "aistudio2api"},
            {"id": "geminiweb", "label": "Gemini-Web2API", "port": 8007, "url": "http://127.0.0.1:8007", "controllable": True, "tool": None},
            {"id": "gflow", "label": "gflow-cli", "port": gflow_port, "url": f"http://127.0.0.1:{gflow_port}", "controllable": True, "tool": "gflow"},
            {"id": "kimi-web", "label": "Kimi Code Web", "port": 58628, "url": "http://127.0.0.1:58628", "controllable": False, "tool": "kimi"},
        ]
        for gw in gateways:
            st = gw_live.get(gw["id"], {})
            gw["running"] = bool(st.get("running", False))
            gw["installed"] = bool(st.get("installed", False))
            gw["enabled_in_tools"] = switches.get(gw["tool"], True) if gw["tool"] else True

        installed_map = snap.get("installed_tools") or {}
        agents = []
        for t in TOOL_DEFS:
            if t["category"] in {"agents", "security"} and t["id"] != "sentinel":
                agents.append({
                    "id": t["id"],
                    "label": t["label"],
                    "category": t["category"],
                    "desc": t["desc"],
                    "enabled_in_tools": switches.get(t["id"], True),
                    "installed": bool(installed_map.get(t["id"], False)),
                })

        return {
            "ts": int(time.time()),
            "container_running": bool(container.get("running")),
            "display": snap.get("display") or {"running": False, "backend": "tigervnc", "resolution": "1920x1080", "port": 7900},
            "desktop_apps": desktop_apps,
            "gateways": gateways,
            "sentinel": {
                **(snap.get("sentinel") or {"installed": False, "running": False, "ui_running": False, "port": 8090}),
                "mode": egress["mode"],
                "violations_count": egress["violations_count"],
                "enabled_in_tools": switches.get("sentinel", True),
            },
            "vpn": snap.get("vpn") or {
                "connected": False, "location": "Amsterdam", "autostart": True, "killswitch": False, "killswitch_pref": False,
                "locations": ["Amsterdam", "Miami", "Montreal", "New York City", "Paris", "Seattle"],
            },
            "security_runtime": self._cached("security_runtime", 4.0, self._probe_security_runtime),
            "agents": agents,
        }

    def _probe_security_runtime(self) -> dict[str, Any]:
        script = self.workspace / "scripts" / "security-runtime.py"
        if not script.is_file():
            return {"router": None, "tools": []}
        rc, out, _ = _run(["python3", str(script), "strix", "list", "--workspace", str(self.workspace)], cwd=self.workspace, timeout=4.0)
        if rc != 0 or not out.strip():
            return {"router": None, "tools": []}
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return {"router": None, "tools": []}

    def _managed_glassgate_version(self):
        path = self.workspace / '.devcontainer/sentinel/bin/VERSION'
        return path.read_text().strip() if path.is_file() else None

    def get_tools(self) -> dict[str, Any]:
        container = self.find_container()
        versions = self._cached('tool_versions', 60, lambda: installed_versions(container.get('id') if container.get('running') else None))
        with self._lock:
            upstream = self._cache.get('upstream_versions', (0, {}))[1]
        switches = parse_tools_env(self.workspace)
        profiles = load_profiles(self.workspace, TOOL_IDS)
        profile = detect_active_profile(switches, profiles)
        snap = self.container_snapshot() if container.get("running") else {}
        installed_map = snap.get("installed_tools") or {}

        live_bindings = container.get("port_bindings") or {}
        app_ports = parse_app_ports(self.workspace, live_bindings=live_bindings)
        cliproxy_port = live_bindings.get(8317) or next((p["host_port"] for p in app_ports if p["container_port"] == 8317), 8317)
        pin = read_claude_pin(self.workspace)
        items = []
        for t in TOOL_DEFS:
            configured = switches.get(t["id"], True)
            installed = installed_map.get(t["id"]) if container.get("running") and installed_map else None
            port = cliproxy_port if t["id"] == "cliproxy" else t.get("port")
            items.append({
                "profiles": [p['id'] for p in profiles.values() if t['id'] in p['tools']],
                "id": t["id"],
                "key": t["key"],
                "label": t["label"],
                "category": t["category"],
                "desc": t["desc"],
                "port": port,
                "configured": configured,
                "installed": installed,
                "update_supported": t['id'] in UI_UPDATE_TOOLS and not (t['id'] == 'claude' and pin),
                "update_blocked": 'Pinned version — remove the Claude pin to update' if t['id'] == 'claude' and pin else None,
                "update_pinned": t['id'] in PINNED_UPDATE_TOOLS,
                "managed_version": self._managed_glassgate_version() if t['id'] == 'sentinel' else None,
                "version": versions.get(t['id']),
                "upstream": upstream.get(t['id'], {'latest': None, 'status': 'not checked'}),
                "update_available": newer(versions.get(t['id']), upstream.get(t['id'], {}).get('latest')),
                "drift": (installed is not None) and (bool(configured) != bool(installed)),
            })

        presets = [
            {
                "id": p["id"],
                "label": p["label"],
                "summary": p["summary"],
                "tools": p['tools'],
                "excluded_tools": sorted(p['off']),
                "enabled_count": len(p['tools']),
                "active": profile == p["id"],
            }
            for p in profiles.values()
        ]
        return {
            "ts": int(time.time()),
            "active_profile": profile,
            "claude_pin": read_claude_pin(self.workspace),
            "presets": presets,
            "tools": items,
            "running_version": self.running_version,
            "gcage_update": {**upstream.get('gcage', {}), 'update_available': newer(self.running_version['version'], upstream.get('gcage', {}).get('latest'))},
            "pending_rebuild_count": sum(1 for i in items if i["drift"]),
        }

    def check_updates(self) -> dict[str, Any]:
        # Manual only: ordinary page refreshes never contact public registries.
        result = self._cached('upstream_versions', 900, check_releases)
        for tool in TOOL_IDS:
            result.setdefault(tool, {'latest': None, 'status': 'not supported'})
        return self.get_tools()

    def get_network(self) -> dict[str, Any]:
        container = self.find_container()
        snap = self.container_snapshot() if container.get("running") else {}
        egress = self.read_egress_summary()
        app_ports = parse_app_ports(self.workspace, live_bindings=container.get("port_bindings") or {})
        forwards = self._cached("forwards", 3.0, self.read_dynamic_forwards)
        host_ports = self._cached("host_ports", 5.0, self.read_host_ports)
        links = read_links_registry(self.workspace)
        return {
            "ts": int(time.time()),
            "container_running": bool(container.get("running")),
            "egress": egress,
            "vpn": snap.get("vpn") or {
                "connected": False, "location": "Amsterdam", "autostart": True, "killswitch": False, "killswitch_pref": False,
                "locations": ["Amsterdam", "Miami", "Montreal", "New York City", "Paris", "Seattle"],
            },
            "app_ports": app_ports,
            "forwards": forwards,
            "host_ports": host_ports,
            "links": links,
        }

    def get_integrations(self) -> dict[str, Any]:
        skills = read_skills_catalog(self.workspace)
        apps = discover_desktop_apps(self.workspace)
        return {
            "ts": int(time.time()),
            "skills": skills,
            "desktop_apps": apps,
            "profiles": integration_profiles(),
            "workspace_name": self.workspace.name,
        }
