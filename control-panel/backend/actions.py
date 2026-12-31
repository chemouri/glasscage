"""Strictly allowlisted action dispatcher and non-blocking async JobManager.

SECURITY INVARIANT: Zero arbitrary shell execution. Every action maps to a fixed,
validated argv list with `shell=False`. Privileged/interactive host operations
(Wireshark GUI, interactive logins, `gcage destroy`, `gcage shell`, `sudo ufw`
host-port rules, systemd autostart) are intentionally excluded and surfaced
exclusively in the read-only Command Wizard.
"""
from __future__ import annotations

import collections
import pathlib
import re
import secrets
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .collectors import (
    TOOL_BY_ID,
    TOOL_IDS,
    SandboxCollector,
    discover_desktop_apps,
    read_links_registry,
    read_claude_pin,
)
from .profiles import load_profiles
from .versions import UI_UPDATE_TOOLS, PINNED_UPDATE_TOOLS
from .security import (
    DESKTOP_APP_RE,
    HOSTNAME_RE,
    LINK_NAME_RE,
    PROC_NAME_RE,
    VPN_LOCATION_RE,
)

MAX_JOBS_RETAINED = 30
MAX_JOB_LOG_LINES = 600


class ActionError(Exception):
    """Typed validation/execution error mapped to HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class JobRecord:
    id: str
    kind: str
    label: str
    status: str  # queued | running | succeeded | failed
    started_at: float
    finished_at: float | None = None
    exit_code: int | None = None
    logs: collections.deque[str] = field(default_factory=lambda: collections.deque(maxlen=MAX_JOB_LOG_LINES))

    def to_dict(self, *, include_logs: bool = False) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "status": self.status,
            "started_at": int(self.started_at),
            "finished_at": int(self.finished_at) if self.finished_at else None,
            "exit_code": self.exit_code,
            "log_count": len(self.logs),
        }
        if include_logs:
            d["logs"] = list(self.logs)
        return d


class JobManager:
    """Runs long-lived gcage actions asynchronously and broadcasts live logs over SSE."""

    def __init__(
        self,
        workspace: pathlib.Path,
        on_event: Callable[[str, dict[str, Any]], None],
        on_state_change: Callable[[], None],
    ) -> None:
        self.workspace = workspace.resolve()
        self._on_event = on_event
        self._on_state_change = on_state_change
        self._lock = threading.Lock()
        self._jobs: dict[str, JobRecord] = {}
        self._order: collections.deque[str] = collections.deque(maxlen=MAX_JOBS_RETAINED)
        self._lifecycle_lock = threading.Lock()

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._jobs[jid].to_dict(include_logs=False) for jid in reversed(self._order) if jid in self._jobs]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._jobs.get(job_id)
            return rec.to_dict(include_logs=True) if rec else None

    def start_job(
        self,
        kind: str,
        label: str,
        argv: list[str],
        *,
        exclusive_lifecycle: bool = False,
    ) -> dict[str, Any]:
        if exclusive_lifecycle and not self._lifecycle_lock.acquire(blocking=False):
            raise ActionError(409, "Another container lifecycle job is already running")

        job_id = secrets.token_hex(6)
        rec = JobRecord(id=job_id, kind=kind, label=label, status="running", started_at=time.time())
        with self._lock:
            if len(self._order) == MAX_JOBS_RETAINED:
                oldest = self._order[0]
                self._jobs.pop(oldest, None)
            self._order.append(job_id)
            self._jobs[job_id] = rec

        self._on_event("job_update", rec.to_dict(include_logs=False))

        def _runner() -> None:
            try:
                proc = subprocess.Popen(
                    argv,
                    cwd=str(self.workspace),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    shell=False,
                    stdin=subprocess.DEVNULL,
                )
                assert proc.stdout is not None
                for raw in proc.stdout:
                    line = raw.rstrip("\r\n")
                    # Strip ANSI escape codes for crisp UI rendering
                    clean = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", line)
                    with self._lock:
                        rec.logs.append(clean)
                    self._on_event("job_log", {"id": job_id, "line": clean})
                rc = proc.wait()
                with self._lock:
                    rec.exit_code = rc
                    rec.status = "succeeded" if rc == 0 else "failed"
                    rec.finished_at = time.time()
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    rec.logs.append(f"[panel] error: {exc}")
                    rec.exit_code = 1
                    rec.status = "failed"
                    rec.finished_at = time.time()
            finally:
                if exclusive_lifecycle:
                    self._lifecycle_lock.release()
                self._on_state_change()
                self._on_event("job_update", rec.to_dict(include_logs=False))
                self._on_event("state_changed", {"reason": kind, "ts": int(time.time())})

        t = threading.Thread(target=_runner, name=f"devc-job-{job_id}", daemon=True)
        t.start()
        return rec.to_dict(include_logs=False)


class ActionDispatcher:
    """Validated allowlisted command router driving `scripts/gcage` and repo helpers."""

    ALLOWLISTED_SERVICES = frozenset({"sentinel", "display", "cliproxy", "omniroute", "aistudio2api", "geminiweb", "gflow"})
    UPDATE_TOOLS = UI_UPDATE_TOOLS
    PINNED_UPDATES = PINNED_UPDATE_TOOLS
    SERVICE_ACTIONS = frozenset({"start", "stop", "restart"})
    LIFECYCLE_ACTIONS = frozenset({"up", "down", "rebuild", "upgrade", "sync_skills", "backup_secrets", "doctor", "prune"})

    def __init__(self, workspace: pathlib.Path, collector: SandboxCollector, jobs: JobManager) -> None:
        self.workspace = workspace.resolve()
        self.gcage = str(self.workspace / "scripts" / "gcage")
        self.collector = collector
        self.jobs = jobs

    def _run_sync(self, argv: list[str], *, timeout: float = 20.0) -> tuple[int, str]:
        try:
            res = subprocess.run(
                argv,
                cwd=str(self.workspace),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                shell=False,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            combined = (res.stdout + ("\n" + res.stderr if res.stderr else "")).strip()
            clean = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", combined)
            return res.returncode, clean
        except subprocess.TimeoutExpired as exc:
            raise ActionError(504, f"Command timed out after {timeout:.0f}s") from exc
        except OSError as exc:
            raise ActionError(500, f"Execution failed: {exc}") from exc

    # ---- Service controls ----

    def control_service(self, body: dict[str, Any]) -> dict[str, Any]:
        service = str(body.get("service", "")).strip()
        action = str(body.get("action", "")).strip()
        if action not in self.SERVICE_ACTIONS:
            raise ActionError(400, f"Invalid action {action!r}; allowed: start, stop, restart")

        if service in self.ALLOWLISTED_SERVICES:
            argv = [self.gcage, service, action]
            label = f"{service} {action}"
        elif service.startswith("desktop:"):
            app_id = service.removeprefix("desktop:")
            known = {a["id"] for a in discover_desktop_apps(self.workspace)}
            if not DESKTOP_APP_RE.fullmatch(app_id) or app_id not in known:
                raise ActionError(400, f"Unknown desktop app {app_id!r}")
            if action in {'start', 'restart'}:
                state = next((a for a in self.collector.get_services()['desktop_apps'] if a['id'] == app_id), {})
                if not state.get('enabled_in_tools'):
                    raise ActionError(409, 'Enable this desktop tool in Tools & Profiles first')
                if not state.get('installed'):
                    raise ActionError(409, 'Desktop binary is missing; rebuild the container first')
            argv = [self.gcage, "desktop", app_id, action]
            label = f"desktop {app_id} {action}"
        else:
            raise ActionError(400, f"Service {service!r} is not allowlisted")

        job = self.jobs.start_job("service", label, argv)
        return {"ok": True, "job": job}

    def update_tool(self, body: dict[str, Any]) -> dict[str, Any]:
        tool = str(body.get('tool', '')).strip()
        if tool not in self.UPDATE_TOOLS:
            raise ActionError(400, 'This tool has no reviewed UI update command')
        if body.get('confirm') is not True:
            raise ActionError(400, 'Confirm the update before continuing')
        state = next((t for t in self.collector.get_tools()['tools'] if t['id'] == tool), {})
        if not state.get('configured'):
            raise ActionError(409, 'Enable this tool first')
        if state.get('installed') is not True:
            raise ActionError(409, 'Tool is not installed; rebuild first')
        if any(j.get('status') == 'running' for j in self.jobs.list_jobs()):
            raise ActionError(409, 'Wait for the current operation to finish before updating')
        if tool == 'claude' and read_claude_pin(self.workspace):
            raise ActionError(409, 'Claude is pinned; remove the pin before updating')
        mode = 'Reinstall reviewed pin' if tool in self.PINNED_UPDATES else 'Update'
        argv = [self.gcage, 'exec', 'claude', 'update'] if tool == 'claude' else [self.gcage, tool, 'update']
        job = self.jobs.start_job('update', f'{mode}: {tool}', argv)
        return {'ok': True, 'job': job}

    # ---- Security router & isolated tools ----

    def control_security_tool(self, body: dict[str, Any]) -> dict[str, Any]:
        tool = str(body.get("tool", "")).strip()
        action = str(body.get("action", "")).strip()
        plugins_dir = self.workspace / "scripts" / "security-tools"
        known_tools = {p.stem for p in plugins_dir.glob("*.json")} if plugins_dir.is_dir() else set()
        if tool == "router":
            allowed_actions = frozenset({"start", "stop", "restart", "provision", "dispose"})
        elif tool in known_tools:
            allowed_actions = frozenset({"start", "stop", "provision", "dispose"})
        else:
            raise ActionError(400, f"Unknown security tool {tool!r}")
        if action not in allowed_actions:
            raise ActionError(400, f"Invalid action {action!r} for {tool}")
        if action in {"provision", "dispose"} and body.get("confirm") is not True:
            raise ActionError(400, f"{action} requires confirmation")
        argv = [self.gcage, "security-tool", tool, action]
        if action in {"provision", "dispose"}:
            argv.append("--confirm")
        job = self.jobs.start_job("security", f"security-tool {tool} {action}", argv)
        self.collector.invalidate("security_runtime")
        return {"ok": True, "job": job}

    def get_security_router_open_url(self) -> dict[str, Any]:
        rc, out = self._run_sync([self.gcage, "security-tool", "router", "url"], timeout=8.0)
        if rc != 0:
            raise ActionError(500, out or "Could not fetch security router Glasstap URL")
        m = re.search(r"(https?://127\.0\.0\.1:\d+/\?token=[A-Za-z0-9._~-]+)", out)
        if not m:
            raise ActionError(500, "No tokenized security router URL returned (is gcage-sec-router running?)")
        return {"ok": True, "url": m.group(1)}

    # ---- VPN controls ----

    def control_vpn(self, body: dict[str, Any]) -> dict[str, Any]:
        action = str(body.get("action", "")).strip()
        location = str(body.get("location", "")).strip()
        if action == "up":
            argv = [self.gcage, "vpn", "up"]
            if location:
                if not VPN_LOCATION_RE.fullmatch(location):
                    raise ActionError(400, "Invalid VPN location")
                argv.append(location)
            label = f"vpn up {location}".strip()
        elif action == "down":
            argv = [self.gcage, "vpn", "down"]
            label = "vpn down"
        elif action == "switch":
            if not location or not VPN_LOCATION_RE.fullmatch(location):
                raise ActionError(400, "Valid VPN location required")
            argv = [self.gcage, "vpn", "switch", location]
            label = f"vpn switch {location}"
        elif action in {"killswitch_on", "killswitch_off"}:
            state = "on" if action.endswith("_on") else "off"
            argv = [self.gcage, "vpn", "killswitch", state]
            label = f"vpn killswitch {state}"
        elif action in {"autostart_on", "autostart_off"}:
            state = "on" if action.endswith("_on") else "off"
            argv = [self.gcage, "vpn", "autostart", state]
            label = f"vpn autostart {state}"
        else:
            raise ActionError(400, f"Invalid VPN action {action!r}")

        job = self.jobs.start_job("vpn", label, argv)
        return {"ok": True, "job": job}

    # ---- Egress policy ----

    def set_egress_mode(self, body: dict[str, Any]) -> dict[str, Any]:
        mode = str(body.get("mode", "")).strip().lower()
        if mode not in {"enforce", "audit"}:
            raise ActionError(400, "mode must be 'enforce' or 'audit'")
        rc, out = self._run_sync([self.gcage, "egress", mode], timeout=12.0)
        self.collector.invalidate()
        if rc != 0:
            raise ActionError(500, out or f"Failed to set egress mode to {mode}")
        return {"ok": True, "mode": mode, "output": out}

    def test_egress_domain(self, body: dict[str, Any]) -> dict[str, Any]:
        domain = str(body.get("domain", "")).strip()
        process = str(body.get("process", "claude")).strip() or "claude"
        if not domain or len(domain) > 253 or not HOSTNAME_RE.fullmatch(domain):
            raise ActionError(400, "Invalid hostname")
        if not PROC_NAME_RE.fullmatch(process):
            raise ActionError(400, "Invalid process name")
        rc, out = self._run_sync([self.gcage, "egress", "test", domain, process], timeout=10.0)
        upper = out.upper()
        if rc == 0 and ("ALLOWED" in upper or "DEFAULT: ALLOW" in upper):
            verdict = "allowed"
        elif "BLOCKED" in upper or "DEFAULT: BLOCK" in upper or "DEFAULT: DENY" in upper:
            verdict = "blocked"
        else:
            verdict = "unknown"
        return {"ok": True, "domain": domain, "process": process, "verdict": verdict, "output": out}

    # ---- Tools & Profiles ----

    def set_tool(self, body: dict[str, Any]) -> dict[str, Any]:
        tool = str(body.get("tool", "")).strip()
        if tool not in TOOL_BY_ID:
            raise ActionError(400, f"Unknown tool {tool!r}; known: {', '.join(TOOL_IDS)}")
        enabled = bool(body.get("enabled", True))
        sub = "enable" if enabled else "disable"
        rc, out = self._run_sync([self.gcage, "tools", sub, tool], timeout=10.0)
        self.collector.invalidate()
        if rc != 0:
            raise ActionError(500, out or "Failed to update tools.env")
        return {"ok": True, "tool": tool, "enabled": enabled, "output": out}

    def apply_profile(self, body: dict[str, Any]) -> dict[str, Any]:
        preset = str(body.get("preset", "")).strip().lower()
        profiles = load_profiles(self.workspace, TOOL_IDS)
        if preset not in profiles:
            raise ActionError(400, "preset must be one of: " + ", ".join(profiles))
        if body.get('confirm') is not True:
            raise ActionError(400, 'Preview the profile and confirm Apply first')
        rc, out = self._run_sync([self.gcage, "profile", preset], timeout=10.0)
        self.collector.invalidate()
        if rc != 0:
            raise ActionError(500, out or "Failed to apply profile")
        return {"ok": True, "preset": preset, "output": out}

    # ---- Linked folders ----

    def update_link(self, body: dict[str, Any]) -> dict[str, Any]:
        name = str(body.get("name", "")).strip()
        action = str(body.get("action", "")).strip().lower()
        if action not in {"enable", "disable", "ro", "rw"}:
            raise ActionError(400, "action must be one of: enable, disable, ro, rw")
        known = {item["name"] for item in read_links_registry(self.workspace)}
        if not LINK_NAME_RE.fullmatch(name) or name not in known:
            raise ActionError(400, f"Unknown linked folder {name!r}")
        rc, out = self._run_sync([self.gcage, "link", action, name], timeout=10.0)
        self.collector.invalidate()
        if rc != 0:
            raise ActionError(500, out or "Failed to update link")
        return {"ok": True, "name": name, "action": action, "output": out}

    # ---- Dynamic port forwarding ----

    def control_forward(self, body: dict[str, Any]) -> dict[str, Any]:
        action = str(body.get("action", "")).strip().lower()
        if action not in {"add", "remove", "persist", "unpersist", "clean"}:
            raise ActionError(400, "action must be add, remove, persist, unpersist, or clean")
        argv = [self.gcage, "forward", action]
        if action != "clean":
            raw_cp = body.get("container_port")
            try:
                cp = int(raw_cp)
            except (TypeError, ValueError) as exc:
                raise ActionError(400, "container_port must be an integer (1024-65535)") from exc
            if cp < 1024 or cp > 65535:
                raise ActionError(400, "container_port must be in 1024-65535")
            argv.append(str(cp))
            if action in {"add", "persist"} and body.get("host_port") not in (None, ""):
                try:
                    hp = int(body["host_port"])
                except (TypeError, ValueError) as exc:
                    raise ActionError(400, "host_port must be an integer (1024-65535)") from exc
                if hp < 1024 or hp > 65535:
                    raise ActionError(400, "host_port must be in 1024-65535")
                argv.append(str(hp))
        rc, out = self._run_sync(argv, timeout=15.0)
        self.collector.invalidate("forwards")
        if rc != 0:
            raise ActionError(500, out or "forward command failed")
        return {"ok": True, "output": out}

    # ---- Container lifecycle (non-blocking async jobs) ----

    def run_lifecycle(self, body: dict[str, Any]) -> dict[str, Any]:
        action = str(body.get("action", "")).strip().lower()
        if action not in self.LIFECYCLE_ACTIONS:
            raise ActionError(400, f"Lifecycle action {action!r} is not allowlisted")
        if action in {"rebuild", "down"} and body.get("confirm") is not True:
            raise ActionError(400, f"Explicit confirm=true required for {action}")
        mapping = {
            "up": ([self.gcage, "up"], "Start devcontainer (gcage up)", True),
            "down": ([self.gcage, "down"], "Stop devcontainer (gcage down)", True),
            "rebuild": ([self.gcage, "rebuild"], "Rebuild devcontainer (gcage rebuild)", True),
            "upgrade": ([self.gcage, "upgrade"], "Upgrade agent CLIs & gateways (gcage upgrade)", False),
            "sync_skills": ([self.gcage, "sync-skills"], "Sync skills into container (gcage sync-skills)", False),
            "backup_secrets": ([self.gcage, "backup-secrets"], "Backup container secrets (gcage backup-secrets)", False),
            "doctor": ([self.gcage, "doctor", "--check-updates"], "Run prerequisite & system doctor (gcage doctor)", False),
            "prune": ([self.gcage, "prune"], "Prune dangling images (gcage prune)", False),
        }
        argv, label, exclusive = mapping[action]
        job = self.jobs.start_job(f"lifecycle:{action}", label, argv, exclusive_lifecycle=exclusive)
        return {"ok": True, "job": job}

    # ---- On-demand authenticated desktop link ---------------------------

    def get_desktop_open_url(self) -> dict[str, Any]:
        """Mint a tokenized noVNC link through the CLI side channel.

        The desktop gateway serves nothing without a capability token, so the
        panel asks `gcage display url` for a fresh `/open?token=...` link
        instead of hard-coding http://127.0.0.1:7900/.
        """
        rc, out = self._run_sync([self.gcage, "display", "url"], timeout=12.0)
        if rc != 0:
            raise ActionError(500, out or "Unable to retrieve desktop link (is the display running?)")
        m = re.search(r"(https?://127\.0\.0\.1:\d+/open\?token=[A-Za-z0-9._~-]+\S*)", out)
        if not m:
            raise ActionError(500, "Desktop link not found in output")
        return {"ok": True, "url": m.group(1)}

    # ---- On-demand Sentinel Web UI authenticated URL ----

    def get_sentinel_open_url(self) -> dict[str, Any]:
        rc, out = self._run_sync([self.gcage, "sentinel", "url"], timeout=12.0)
        if rc != 0:
            raise ActionError(500, out or "Unable to retrieve Sentinel UI URL")
        m = re.search(r"(https?://127\.0\.0\.1:\d+\S*)", out)
        if not m:
            raise ActionError(500, "Sentinel UI URL not found in output")
        return {"ok": True, "url": m.group(1)}
