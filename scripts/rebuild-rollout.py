#!/usr/bin/env python3
"""Build-first devcontainer rollout. Never removes the old container before health.

The retained container and cold named-volume snapshots allow startup rollback.
Bind mounts (user repositories, scratchpad, shared) are deliberately not rewound.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import pathlib
import subprocess
import sys
import time
import uuid


class Rollout:
    def __init__(self, workspace: pathlib.Path, timeout: int = 180):
        self.workspace = workspace.resolve()
        self.timeout = timeout
        self.tag = "gcage-rollout-" + uuid.uuid4().hex[:12]
        self.directory = self.workspace / "scratchpad" / "gcage" / "rebuild" / self.tag
        self.old = ""
        self.candidate = ""
        self.was_running = False
        self.stopped = False
        self.snapshots: list[tuple[str, str]] = []
        self.relays: list[tuple[str, str]] = []
        self.image = self.tag + ":candidate"

    def run(self, args: list[str], *, capture: bool = False, timeout: int | None = None,
            input: str | None = None) -> str:
        result = subprocess.run(args, check=True, text=True, input=input,
                                stdout=subprocess.PIPE if capture else None,
                                timeout=timeout)
        return result.stdout.strip() if capture else ""

    def phase(self, message: str) -> None:
        print(f"[gcage rebuild] {message}", flush=True)

    def inspect(self, container: str) -> dict:
        return json.loads(self.run(["docker", "inspect", container], capture=True))[0]

    def candidates(self) -> list[str]:
        return self.run(["docker", "ps", "-aq", "--filter", f"label=gcage.rollout={self.tag}"], capture=True).split()

    def prepare(self) -> dict:
        ids = self.run(["docker", "ps", "-aq", "--filter",
                        f"label=devcontainer.local_folder={self.workspace}"], capture=True).split()
        if len(ids) > 1:
            raise RuntimeError("Multiple workspace containers found; resolve them before rebuilding")
        self.old = ids[0] if ids else ""
        if self.old:
            self.was_running = self.inspect(self.old)["State"]["Running"]
            self.remember_relays()
        self.phase("Building candidate image; current services and relays remain untouched")
        self.run(["devcontainer", "build", "--workspace-folder", str(self.workspace),
                  "--image-name", self.image])
        config = json.loads(self.run(["devcontainer", "read-configuration", "--workspace-folder",
                                     str(self.workspace)], capture=True))["configuration"]
        if "dockerComposeFile" in config:
            raise RuntimeError("Safe rollout currently supports Dockerfile/image devcontainers, not Compose")
        # Freeze substitutions (including named volume IDs) before using a new
        # rollout label. The image already contains the devcontainer Features.
        for key in ("build", "dockerFile", "context", "features", "configFilePath"):
            config.pop(key, None)
        # A built devcontainer image embeds lifecycle hooks/mounts as metadata.
        # Clear that metadata in a tiny derived image: the frozen configuration
        # below is authoritative, so hooks must not run twice during cutover.
        runtime_image = self.image + '-runtime'
        self.run(['docker', 'build', '--tag', runtime_image, '-'],
                 input=f'FROM {self.image}\nLABEL devcontainer.metadata="[]"\n')
        self.image = runtime_image
        config["image"] = self.image
        self.phase("Preflight: candidate image can execute without production ports or volumes")
        self.run(["docker", "run", "--rm", "--network", "none", "--entrypoint", "/bin/sh",
                  self.image, "-ec", "command -v bash; command -v python3; command -v tar; id vscode"], timeout=60)
        return config

    def snapshot(self) -> None:
        if not self.old:
            return
        seen = set()
        for mount in self.inspect(self.old)["Mounts"]:
            if mount["Type"] != "volume" or mount["Name"] in seen:
                continue
            name = mount["Name"]
            seen.add(name)
            archive = f"volume-{len(self.snapshots)}.tar"
            self.run(["docker", "run", "--rm", "--pull=never", "--network", "none",
                      "-v", f"{name}:/state:ro", "-v", f"{self.directory}:/backup",
                      "--user", "0", "--entrypoint", "bash", self.image, "-ec",
                      'tar --numeric-owner -cpf "$1" -C /state .; chmod 600 "$1"; chown "$2:$3" "$1"',
                      "_", f"/backup/{archive}", str(os.getuid()), str(os.getgid())])
            self.snapshots.append((name, archive))

    def health(self) -> None:
        self.phase("Health checks: waiting for enabled services")
        deadline = time.monotonic() + self.timeout
        last = ""
        while time.monotonic() < deadline:
            state = self.inspect(self.candidate)["State"]
            if not state["Running"]:
                raise RuntimeError("Candidate exited during startup")
            if state.get("Health", {}).get("Status") == "unhealthy":
                raise RuntimeError("Candidate Docker healthcheck reports unhealthy")
            try:
                self.run(["docker", "exec", self.candidate, "python3",
                          "/workspace/scripts/rebuild-health.py"], timeout=15)
                # A second passing sample avoids accepting a transient startup.
                time.sleep(2)
                self.run(["docker", "exec", self.candidate, "python3",
                          "/workspace/scripts/rebuild-health.py"], timeout=15)
                return
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                last = str(exc)
                time.sleep(2)
        raise RuntimeError(f"Candidate readiness timed out after {self.timeout}s: {last}")

    def relay(self, action: str) -> None:
        self.run([str(self.workspace / "scripts" / "forward-port.sh"), action])

    def remember_relays(self) -> None:
        if not self.old:
            return
        info = self.inspect(self.old)
        ips = {n.get('IPAddress') for n in info.get('NetworkSettings', {}).get('Networks', {}).values()}
        root = pathlib.Path(os.environ.get('XDG_RUNTIME_DIR', '/tmp')) / 'devc-forward-ports'
        for target in root.glob('*.target'):
            address, _, port = target.read_text().strip().rpartition(':')
            if address in ips and port.isdigit() and target.stem.isdigit():
                self.relays.append((port, target.stem))

    def release_relays(self) -> None:
        for _, host in self.relays:
            self.run([str(self.workspace / 'scripts/forward-port.sh'), 'remove', host])

    def restore_relays(self) -> None:
        self.relay('sync-appport')
        mappings = self.run(['docker', 'port', self.candidate or self.old], capture=True).splitlines()
        for port, host in self.relays:
            if any(line.endswith(':' + host) for line in mappings):
                continue
            self.run([str(self.workspace / 'scripts/forward-port.sh'), 'add', port, host])

    def rollback(self) -> None:
        self.phase("Rolling back: retaining old container and restoring named-volume snapshots")
        # Candidate can exist even when `devcontainer up` returned failure.
        self.release_relays()
        for candidate in self.candidates():
            self.run(["docker", "rm", "-f", candidate])
        for name, archive in self.snapshots:
            self.run(["docker", "run", "--rm", "--pull=never", "--network", "none",
                      "-v", f"{name}:/state", "-v", f"{self.directory}:/backup:ro",
                      "--user", "0", "--entrypoint", "bash", self.image, "-ec",
                      'find /state -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +; '
                      'tar --numeric-owner -xpf "$1" -C /state', "_", f"/backup/{archive}"])
        if self.old and self.was_running:
            self.run(["docker", "start", self.old])
            # docker start does not run Dev Containers postStartCommand.
            # Rehydrate the old sandbox's service processes explicitly.
            self.run(['docker', 'exec', '-u', 'vscode', self.old, 'bash', '-ec',
                      'if [ -f /workspace/.devcontainer/startup.sh ]; then '
                      'bash /workspace/.devcontainer/startup.sh; fi'], timeout=600)
            self.candidate = ''
            self.restore_relays()
        self.phase("Rolled back; bind-mounted repositories/scratchpad/shared were not rewound")

    def execute(self) -> None:
        self.directory.mkdir(parents=True, mode=0o700)
        config = self.prepare()
        override = self.directory / "candidate.json"
        override.write_text(json.dumps(config, indent=2) + "\n")
        override.chmod(0o600)
        try:
            self.phase("Switching: stopping old container (retained for rollback)")
            self.stopped = True
            if self.old and self.was_running:
                self.run(["docker", "stop", "--timeout", "30", self.old])
            self.phase("Snapshotting cold named volumes before candidate startup")
            self.snapshot()
            self.release_relays()
            self.run(["devcontainer", "up", "--workspace-folder", str(self.workspace),
                      "--override-config", str(override),
                      "--id-label", f"devcontainer.local_folder={self.workspace}",
                      "--id-label", f"gcage.rollout={self.tag}"], timeout=self.timeout + 600)
            ids = self.candidates()
            if len(ids) != 1:
                raise RuntimeError("Expected exactly one rollout candidate")
            self.candidate = ids[0]
            self.health()
            # Relays must succeed before committing the cutover. Temporarily
            # stopped old container is excluded by forward-port's running query.
            self.restore_relays()
        except BaseException:
            if self.stopped:
                try:
                    self.rollback()
                except BaseException as exc:
                    self.phase(f"ROLLBACK INCOMPLETE: {exc}; old={self.old}; snapshots={self.directory}")
            raise
        self.phase("Ready: committing rollout")
        if self.old:
            self.run(["docker", "rm", self.old])
        self.phase(f"Complete: candidate {self.candidate}; recovery snapshots retained in {self.directory}")
        # Do not leave the pinned image override in read-only workspace config.
        # Candidate metadata contains its own config; keep override for diagnosis.


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=pathlib.Path)
    parser.add_argument("--timeout", type=int, default=int(os.environ.get("GCAGE_REBUILD_TIMEOUT", "180")))
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("timeout must be positive")
    root = args.workspace.resolve() / "scratchpad" / "gcage" / "rebuild"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / "rebuild.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another rebuild is active for this workspace", file=sys.stderr)
            return 1
        try:
            import signal
            def interrupted(signum, frame):
                raise KeyboardInterrupt(f"signal {signum}")
            signal.signal(signal.SIGTERM, interrupted)
            Rollout(args.workspace, args.timeout).execute()
        except (Exception, KeyboardInterrupt) as exc:
            print(f"[gcage rebuild] Failed: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
