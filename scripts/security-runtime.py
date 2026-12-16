#!/usr/bin/env python3
"""Operator-owned security-tool environments (Docker + Glassgate router).

Topology:
  - Isolated internal Docker network `gcage-sec-net` (10.234.0.0/24, --internal,
    zero host NAT and zero direct internet route).
  - `gcage-sec-router` attached to `gcage-sec-net` (10.234.0.2) and `bridge`.
    Runs Glassgate v0.5.0 in transparent container-interception mode with
    nftables prerouting + dnsmasq on 10.234.0.2:53 + DROP on raw FORWARD.
    Publishes its Glassgate Web UI on host loopback 127.0.0.1:8092 (default).
  - Dedicated CLI containers (`gcage-sec-strix`, `gcage-sec-decepticon`) run
    outside the general Glasscage devcontainer so the main workspace never
    mounts `/var/run/docker.sock`. Spawned worker sandboxes attach strictly to
    `gcage-sec-net` and route through `gcage-sec-router`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
ROUTER_NAME = 'gcage-sec-router'
SEC_NETWORK = 'gcage-sec-net'
SEC_SUBNET = '10.234.0.0/24'
ROUTER_IP = '10.234.0.2'
ROUTER_UI_PORT = int(os.environ.get('GCAGE_SEC_ROUTER_PORT', '8092'))
DEFAULT_EGRESS_YAML = """version: '1.0'
enabled: true
mode: enforce
default_action: block
allowed_domains:
  - example.com
  - www.example.com
blocked_domains: []
services: []
"""
DEFAULT_ROUTER_CONFIG = """proxy_bind: 0.0.0.0
ui_bind: 0.0.0.0
ui_port: 8090
http_proxy_port: 8080
socks5_port: 1080
transparent_port: 8443
transparent_all_ports: true
logging_mode: full
auto_passthrough_on_tls_error: false
"""


def plugins() -> dict[str, dict]:
    result = {}
    for file in sorted((ROOT / 'scripts/security-tools').glob('*.json')):
        data = json.loads(file.read_text())
        if data.get('id') != file.stem or not re.fullmatch(r'[a-z][a-z0-9-]*', file.stem):
            raise ValueError('Invalid security plugin identity')
        if data.get('runtime') not in ('incus-vm-offline', 'docker-cli-container'):
            raise ValueError('Unsupported runtime type')
        result[file.stem] = data
    return result


def _run(args: list[str], *, capture: bool = False, timeout: int = 120, check: bool = True) -> str:
    res = subprocess.run(
        args,
        check=check,
        text=True,
        timeout=timeout,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    return res.stdout.strip() if capture else ''


def _container_state(name: str) -> dict | None:
    out = _run(['docker', 'inspect', name], capture=True, check=False)
    if not out:
        return None
    try:
        items = json.loads(out)
        return items[0] if items else None
    except json.JSONDecodeError:
        return None


def _ensure_sec_network() -> None:
    res = subprocess.run(['docker', 'network', 'inspect', SEC_NETWORK],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if res.returncode != 0:
        _run(['docker', 'network', 'create', '--internal', '--subnet', SEC_SUBNET, SEC_NETWORK])


class RouterManager:
    def __init__(self, workspace: pathlib.Path) -> None:
        self.workspace = workspace.resolve()
        self.root = self.workspace / 'scratchpad/security-tools/router'
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _ensure_configs(self) -> None:
        cfg = self.root / 'config.yaml'
        if not cfg.exists():
            cfg.write_text(DEFAULT_ROUTER_CONFIG)
        pol = self.root / 'egress.yaml'
        if not pol.exists():
            pol.write_text(DEFAULT_EGRESS_YAML)

    def ensure(self) -> None:
        _ensure_sec_network()
        self._ensure_configs()
        info = _container_state(ROUTER_NAME)
        if info:
            if not info['State'].get('Running'):
                _run(['docker', 'start', ROUTER_NAME])
            nets = info.get('NetworkSettings', {}).get('Networks', {})
            if SEC_NETWORK not in nets:
                _run(['docker', 'network', 'connect', '--ip', ROUTER_IP, SEC_NETWORK, ROUTER_NAME], check=False)
            self.wait_ready()
            return

        arch = 'arm64' if platform.machine() in ('aarch64', 'arm64') else 'amd64'
        glassgate = self.workspace / f'.devcontainer/sentinel/bin/glassgate-linux-{arch}'
        if not glassgate.exists():
            raise RuntimeError(f'Glassgate binary missing at {glassgate}')

        pid_file = self.root / 'cache/daemon.pid'
        if pid_file.exists():
            pid_file.unlink(missing_ok=True)

        print(f'[security-router] Provisioning {ROUTER_NAME} (Glassgate on {SEC_NETWORK} {ROUTER_IP}, UI 127.0.0.1:{ROUTER_UI_PORT})...', flush=True)
        startup = (
            'set -e; '
            'if ! command -v nft >/dev/null 2>&1 || ! command -v dnsmasq >/dev/null 2>&1 || ! command -v socat >/dev/null 2>&1; then '
            'DEBIAN_FRONTEND=noninteractive apt-get update -qq && '
            'DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends nftables dnsmasq iproute2 socat >/dev/null; '
            'fi; '
            'for i in $(seq 1 20); do ip -4 addr show | grep -q 10.234.0.2 && break; sleep 0.5; done; '
            'IFACE=$(ip -o -4 addr show | awk \'/10\\.234\\.0\\.2/{print $2; exit}\'); '
            '[ -n "$IFACE" ] && dnsmasq --interface="$IFACE" --bind-interfaces --port=53 --no-resolv --server=127.0.0.11 --log-facility=/gateway/cache/dnsmasq.log || true; '
            'rm -f /gateway/cache/daemon.pid; '
            'exec /glassgate --no-banner start --config /gateway/config.yaml '
            '--transparent --containers --all-ports --strict-ports --ui-bind 0.0.0.0 --ui-port 8090'
        )
        _run([
            'docker', 'run', '-d', '--name', ROUTER_NAME,
            '--cap-add', 'NET_ADMIN', '--cap-add', 'NET_RAW',
            '--sysctl', 'net.ipv4.ip_forward=1',
            '--restart', 'unless-stopped',
            '-p', f'127.0.0.1:{ROUTER_UI_PORT}:8090',
            '-v', f'{glassgate}:/glassgate:ro',
            '-v', f'{self.root}:/gateway',
            '-e', 'GLASSGATE_CONTAINER=1',
            '-e', 'GLASSGATE_CONFIG_DIR=/gateway/config',
            '-e', 'GLASSGATE_CACHE_DIR=/gateway/cache',
            '-e', 'GLASSGATE_POLICY_FILE=/gateway/egress.yaml',
            'ubuntu:26.04', 'bash', '-c', startup,
        ])
        _run(['docker', 'network', 'connect', '--ip', ROUTER_IP, SEC_NETWORK, ROUTER_NAME])
        self.wait_ready()

    def wait_ready(self, timeout: int = 90) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            tok = self.token()
            if tok:
                try:
                    req = urllib.request.Request(
                        f'http://127.0.0.1:{ROUTER_UI_PORT}/api/control/status',
                        headers={'Authorization': f'Bearer {tok}'},
                    )
                    with urllib.request.urlopen(req, timeout=2) as resp:
                        if resp.status == 200:
                            # Enforce fail-closed raw FORWARD drop so nothing bypasses Glassgate
                            _run(['docker', 'exec', ROUTER_NAME, 'nft', 'add', 'chain', 'inet', 'glassgate',
                                  'sec_forward_drop', '{ type filter hook forward priority 10; policy drop; }'], check=False)
                            return
                except Exception:
                    pass
            time.sleep(1.5)
        raise RuntimeError(f'{ROUTER_NAME} did not become ready on 127.0.0.1:{ROUTER_UI_PORT} within {timeout}s')

    def token(self) -> str:
        out = _run(['docker', 'exec', ROUTER_NAME, 'cat', '/gateway/config/creds/ui.token'], capture=True, check=False)
        return out.strip()

    def status(self) -> dict:
        info = _container_state(ROUTER_NAME)
        running = bool(info and info['State'].get('Running'))
        ui_port = ROUTER_UI_PORT
        if info:
            pb = (info.get('HostConfig', {}).get('PortBindings') or {}).get('8090/tcp') or []
            if pb and pb[0].get('HostPort'):
                ui_port = int(pb[0]['HostPort'])
        healthy = False
        firewall_active = False
        flows_count = 0
        if running:
            tok = self.token()
            if tok:
                try:
                    req = urllib.request.Request(
                        f'http://127.0.0.1:{ui_port}/api/control/status',
                        headers={'Authorization': f'Bearer {tok}'},
                    )
                    with urllib.request.urlopen(req, timeout=2) as resp:
                        st = json.loads(resp.read().decode())
                        healthy = True
                        firewall_active = bool((st.get('firewall') or {}).get('active'))
                    req2 = urllib.request.Request(
                        f'http://127.0.0.1:{ui_port}/api/flows?limit=50',
                        headers={'Authorization': f'Bearer {tok}'},
                    )
                    with urllib.request.urlopen(req2, timeout=2) as resp2:
                        fd = json.loads(resp2.read().decode())
                        flows_count = len(fd.get('flows', fd if isinstance(fd, list) else []))
                except Exception:
                    pass
        return {
            'name': ROUTER_NAME,
            'exists': info is not None,
            'running': running,
            'healthy': healthy,
            'firewall_active': firewall_active,
            'network': SEC_NETWORK,
            'router_ip': ROUTER_IP,
            'ui_port': ui_port,
            'ui_url': f'http://127.0.0.1:{ui_port}/',
            'policy_file': str(self.root / 'egress.yaml'),
            'recent_flows': flows_count,
        }

    def command(self, action: str, extra: list[str]) -> None:
        if action == 'status':
            print(json.dumps(self.status(), indent=2))
        elif action in ('start', 'provision'):
            self.ensure()
            print(json.dumps(self.status(), indent=2))
        elif action == 'stop':
            _run(['docker', 'stop', '--time', '15', ROUTER_NAME], check=False)
            print(f'[security-router] Stopped {ROUTER_NAME} (fail-closed: {SEC_NETWORK} has no internet route).')
        elif action == 'restart':
            _run(['docker', 'restart', ROUTER_NAME])
            self.wait_ready()
            print(json.dumps(self.status(), indent=2))
        elif action == 'url':
            st = self.status()
            if not st['running']:
                raise RuntimeError(f'{ROUTER_NAME} is not running')
            tok = self.token()
            print(f"http://127.0.0.1:{st['ui_port']}/?token={tok}")
        elif action == 'token':
            print(self.token())
        elif action == 'flows':
            st = self.status()
            tok = self.token()
            if not tok:
                raise RuntimeError(f'{ROUTER_NAME} is not running')
            req = urllib.request.Request(
                f"http://127.0.0.1:{st['ui_port']}/api/flows?limit=25",
                headers={'Authorization': f'Bearer {tok}'},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode())
            flows = data.get('flows', data if isinstance(data, list) else [])
            for f in flows:
                print(f"{f.get('verdict','?'):8s} {str(f.get('status_code','')):>4s}  {f.get('method',''):6s} {f.get('host','')}{f.get('path','')}")
        elif action == 'allow':
            if not extra:
                raise ValueError('Usage: router allow <domain>')
            domain = extra[0].strip()
            if not re.fullmatch(r'[A-Za-z0-9.*_:-]+', domain):
                raise ValueError(f'Invalid domain: {domain}')
            pol = self.root / 'egress.yaml'
            self._ensure_configs()
            txt = pol.read_text()
            if f'  - {domain}' not in txt:
                txt = txt.replace('allowed_domains:\n', f'allowed_domains:\n  - {domain}\n', 1)
                pol.write_text(txt)
                if _container_state(ROUTER_NAME):
                    _run(['docker', 'restart', ROUTER_NAME])
                    self.wait_ready()
            print(f'[security-router] Allowed domain: {domain}')
        elif action == 'dispose':
            _run(['docker', 'rm', '-f', ROUTER_NAME], check=False)
            print(f'[security-router] Removed {ROUTER_NAME}.')
        else:
            raise ValueError(f'Unknown router action: {action}')


def _detect_omniroute(workspace: pathlib.Path) -> tuple[str | None, str | None]:
    cid = _run(['docker', 'ps', '-q', '--filter', f'label=devcontainer.local_folder={workspace}'], capture=True, check=False)
    cid = cid.splitlines()[0].strip() if cid else ''
    if not cid:
        return None, None
    ip = _run(['docker', 'inspect', cid, '--format', '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'], capture=True, check=False)
    key = _run(['docker', 'exec', '-u', 'vscode', cid, 'sh', '-c', 'cat "$HOME/.omniroute/.api-key" 2>/dev/null || true'], capture=True, check=False)
    if ip and key:
        return f'http://{ip}:20128/v1', key.strip()
    return None, None


def _gateway_credentials(workspace: pathlib.Path) -> tuple[str | None, str | None]:
    """Resolve the OpenAI-compatible gateway base URL and API key for
    Decepticon. Caller-provided environment wins (OPENAI_API_BASE with
    LLM_API_KEY / OPENAI_API_KEY), then auto-detection from the
    devcontainer's OmniRoute install. No hardcoded fallbacks: when neither
    source yields a complete pair nothing is seeded, and the launcher runs
    its own onboard flow.
    """
    base = os.environ.get('OPENAI_API_BASE') or None
    key = (os.environ.get('LLM_API_KEY') or os.environ.get('OPENAI_API_KEY')) or None
    if not (base and key):
        detected_base, detected_key = _detect_omniroute(workspace)
        base = base or detected_base
        key = key or detected_key
    return base, key


class Runtime:
    def __init__(self, workspace: pathlib.Path, plugin: dict) -> None:
        self.workspace = workspace.resolve()
        self.plugin = plugin
        self.owner = hashlib.sha256(str(self.workspace).encode()).hexdigest()[:12] + '-' + plugin['id']
        self.name = 'gcage-sec-' + plugin['id']
        self.router = RouterManager(self.workspace)
        self.root = self.workspace / 'scratchpad/security-tools' / plugin['id']
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def inspect(self) -> dict:
        info = _container_state(self.name)
        if not info:
            raise RuntimeError('Container does not exist')
        if info['Config']['Labels'].get('gcage.security-owner') != self.owner:
            raise RuntimeError('Container ownership mismatch; refusing to manage it')
        return info

    def wait(self) -> None:
        for _ in range(40):
            try:
                _run(['docker', 'exec', self.name, 'true'], timeout=4)
                return
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                time.sleep(1.5)
        raise RuntimeError('Container not ready')

    def provision(self) -> None:
        artifact = self.plugin['architectures'].get(platform.machine())
        if not artifact:
            raise ValueError(f'Architecture {platform.machine()} not reviewed for {self.plugin["id"]}')

        if _container_state(self.name):
            raise RuntimeError('Container already exists; use status/start or dispose explicitly')

        archive = self.root / artifact['artifact']
        if not archive.exists():
            url = self.plugin['release_base'] + '/' + artifact['artifact']
            tmp = archive.with_suffix('.partial')
            try:
                with urllib.request.urlopen(url, timeout=60) as response, tmp.open('wb') as output:
                    shutil.copyfileobj(response, output)
                tmp.replace(archive)
            finally:
                tmp.unlink(missing_ok=True)

        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if digest != artifact['sha256']:
            raise ValueError('Release artifact checksum mismatch')

        binary = self.root / 'payload'
        if artifact.get('format', 'tar.gz') == 'binary':
            shutil.copyfile(archive, binary)
        else:
            with tarfile.open(archive) as package:
                member = package.getmember(artifact['member'])
                if not member.isfile():
                    raise ValueError('Expected a regular binary archive member')
                with package.extractfile(member) as source, binary.open('wb') as output:
                    shutil.copyfileobj(source, output)
        if binary.read_bytes()[:4] != b'\x7fELF':
            raise ValueError('Expected ELF binary')
        binary.chmod(0o755)

        self.router.ensure()

        print(f'[security-tool] Provisioning CLI container {self.name}...', flush=True)
        env_args = []
        if self.plugin['id'] == 'strix':
            env_args = ['-e', f'STRIX_DOCKER_SANDBOX_NETWORK={SEC_NETWORK}']

        guest_home = str(self.root)
        _run([
            'docker', 'run', '-d', '--name', self.name,
            '--cap-add', 'NET_ADMIN',
            '--label', f'gcage.security-owner={self.owner}',
            '--restart', 'unless-stopped',
            '-v', '/var/run/docker.sock:/var/run/docker.sock',
            '-v', f'{binary}:{self.plugin["guest_binary"]}:ro',
            '-v', f'{self.root}:{guest_home}',
            *env_args,
            'ubuntu:26.04', 'sleep', 'infinity',
        ])
        _run(['docker', 'network', 'connect', SEC_NETWORK, self.name])
        _run(['docker', 'exec', self.name, 'bash', '-c',
              'DEBIAN_FRONTEND=noninteractive apt-get update -qq && '
              'DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends docker.io docker-compose-v2 ca-certificates curl socat iproute2 >/dev/null'])
        sock_gid = _run(['stat', '-c', '%g', '/var/run/docker.sock'], capture=True)
        _run(['docker', 'exec', self.name, 'groupadd', '-f', '-g', sock_gid, 'hostdocker'])
        _run(['docker', 'exec', self.name, 'bash', '-c',
              f'id securitytool >/dev/null 2>&1 || useradd -m -d {guest_home} -s /bin/bash -G hostdocker securitytool'])
        _run(['docker', 'exec', self.name, 'chown', '-R', 'securitytool:securitytool', guest_home])
        self._isolate_to_router_network()

        if self.plugin['id'] == 'decepticon':
            self._ensure_decepticon_env()

        self.command('version')
        print(f'[security-tool] Provisioned {self.name}. Router UI: http://127.0.0.1:{ROUTER_UI_PORT}/', flush=True)

    def _isolate_to_router_network(self) -> None:
        """Disconnect default bridge and force default route + DNS through gcage-sec-router."""
        info = _container_state(self.name) or {}
        nets = info.get('NetworkSettings', {}).get('Networks', {}) or {}
        if SEC_NETWORK not in nets:
            _run(['docker', 'network', 'connect', SEC_NETWORK, self.name], check=False)
        if 'bridge' in nets:
            _run(['docker', 'network', 'disconnect', 'bridge', self.name], check=False)
        _run([
            'docker', 'exec', '-u', '0', self.name, 'sh', '-c',
            f'(command -v ip >/dev/null 2>&1 && ip route replace default via {ROUTER_IP} || true) && '
            f'printf "nameserver {ROUTER_IP}\\n" > /etc/resolv.conf',
        ], check=False)
        ca = _run(['docker', 'exec', ROUTER_NAME, 'sh', '-c',
                   'cat /gateway/config/creds/ca/ca.crt 2>/dev/null || true'], capture=True, check=False)
        if ca and 'BEGIN CERTIFICATE' in ca:
            _run(['docker', 'exec', '-u', '0', '-e', f'CA_PEM={ca}', self.name, 'sh', '-c',
                  'printf "%s\\n" "$CA_PEM" > /usr/local/share/ca-certificates/glassgate-sec-router.crt && '
                  'update-ca-certificates >/dev/null 2>&1 || true'], check=False)

    @staticmethod
    def _boundary_posture(info: dict | None) -> tuple[bool, bool]:
        if not info:
            return False, False
        mounts = info.get('Mounts') or []
        has_host_sock = any(m.get('Source') == '/var/run/docker.sock' for m in mounts)
        nets = set((info.get('NetworkSettings', {}).get('Networks') or {}).keys())
        net_isolated = (SEC_NETWORK in nets) and ('bridge' not in nets) and ('host' not in nets)
        return net_isolated, has_host_sock

    def _decepticon_home(self) -> pathlib.Path:
        # The launcher resolves its runtime home as $HOME/.decepticon (the exec
        # environment carries no DECEPTICON_HOME) and every exec path sets HOME
        # to <root>, so the config the launcher reads must live at
        # <root>/.decepticon/.env — seeding <root>/.env leaves the launcher
        # blind: it drops into the onboard wizard and doctor's config/auth
        # checks fail.
        return self.root / '.decepticon'

    def _ensure_decepticon_env(self) -> None:
        """Idempotently seed and refresh the Decepticon launcher config.

        Seeds <root>/.decepticon/.env when absent — gateway credentials
        resolved from the environment or OmniRoute auto-detection, plus
        per-install random stack credentials (LITELLM_MASTER_KEY,
        LITELLM_SALT_KEY, POSTGRES_PASSWORD, NEO4J_PASSWORD) so a fresh
        install never carries the compose defaults that trigger the legacy
        credential migration. Refreshes the auto-seeded gateway base when
        the devcontainer bridge IP drifted, and fills operator defaults for
        an existing .env. A CUSTOM_OPENAI_API_BASE that does not match the
        auto-seeded 172.17.x pattern is treated as user configuration and
        left alone.
        """
        home = self._decepticon_home()
        base, key = _gateway_credentials(self.workspace)
        seed = ''
        if base and key:
            stack = {
                'LITELLM_MASTER_KEY': 'sk-' + secrets.token_urlsafe(24),
                'LITELLM_SALT_KEY': secrets.token_urlsafe(24),
                'POSTGRES_PASSWORD': secrets.token_urlsafe(18),
                'NEO4J_PASSWORD': secrets.token_urlsafe(18),
            }
            seed = (
                f'CUSTOM_OPENAI_API_BASE={base}\n'
                f'CUSTOM_OPENAI_API_KEY={key}\n'
                'CUSTOM_OPENAI_MODEL=dva/swe-2-flash-medium\n'
                f'OPENAI_COMPAT_GATEWAY_API_BASE={base}\n'
                f'OPENAI_COMPAT_GATEWAY_API_KEY={key}\n'
                'OPENAI_COMPAT_GATEWAY_MODEL=dva/swe-2-flash-medium\n'
                'DECEPTICON_AUTH_PRIORITY=custom_openai_api\n'
                f'DECEPTICON_HOME={home}\n'
                'AUTO_UPDATE=false\n'
                'DO_NOT_TRACK=1\n'
                + ''.join(f'{k}={v}\n' for k, v in stack.items())
            )
        else:
            print('[security-tool] No LLM gateway credentials for Decepticon '
                  '(set OPENAI_API_BASE + LLM_API_KEY, or start OmniRoute); '
                  'skipping the config seed.', file=sys.stderr)
        script = (
            'mkdir -p "$H" && '
            'if [ ! -f "$H/.env" ] && [ -n "$SEED" ]; then '
            'printf \'%s\' "$SEED" > "$H/.env" && chmod 0600 "$H/.env"; '
            'elif [ -n "$BASE" ] && [ -f "$H/.env" ] '
            '&& grep -q \'^CUSTOM_OPENAI_API_BASE=http://172[.]17[.]\' "$H/.env" '
            '&& ! grep -q "^CUSTOM_OPENAI_API_BASE=$BASE$" "$H/.env"; then '
            'sed -i -e "s|^CUSTOM_OPENAI_API_BASE=.*|CUSTOM_OPENAI_API_BASE=$BASE|" '
            '-e "s|^OPENAI_COMPAT_GATEWAY_API_BASE=.*|OPENAI_COMPAT_GATEWAY_API_BASE=$BASE|" "$H/.env"; '
            'fi; '
            # Operator defaults for an existing .env: fill only when absent,
            # never overwrite. AUTO_UPDATE=false keeps the container on the
            # reviewed, checksum-pinned release instead of prompting to
            # self-update; DO_NOT_TRACK=1 skips the one-time telemetry
            # re-consent prompt and keeps telemetry off in the operator
            # container.
            'if [ -f "$H/.env" ]; then '
            'for pair in "AUTO_UPDATE=false" "DO_NOT_TRACK=1"; do '
            'k="${pair%%=*}"; '
            'grep -q "^$k=" "$H/.env" || printf \'%s\\n\' "$pair" >> "$H/.env"; '
            'done; '
            'fi; '
            # Suppress the one-time "Star Decepticon on GitHub?" prompt with
            # the operator-blessed sentinel (starprompt.AckFileName).
            'touch "$H/.starred"'
        )
        _run(['docker', 'exec', '-u', 'securitytool',
              '-e', f'H={home}', '-e', f'BASE={base or ""}', '-e', f'SEED={seed}',
              self.name, 'bash', '-c', script])

    # The launcher probes its own loopback for stack services whose Compose
    # ports publish on the docker host's loopback: Neo4j 7474 (legacy
    # credential rotation) and LangGraph 2024 (readiness). Those publishes
    # are unreachable from this container's network namespace, so bridge
    # them: attach this container to the Compose network and forward the
    # container's loopback ports to the compose service DNS names.
    DECEPTICON_LOOPBACK_FORWARDS = {'7474': 'neo4j:7474', '2024': 'langgraph:2024'}

    def _decepticon_compose_network(self) -> str | None:
        out = _run(['docker', 'network', 'ls', '--format', '{{.Name}}'], capture=True, check=False)
        for name in out.splitlines():
            if name.endswith('_decepticon-net'):
                return name
        return None

    def _ensure_decepticon_socat(self) -> None:
        have = _run(['docker', 'exec', self.name, 'bash', '-c', 'command -v socat || true'],
                    capture=True, check=False)
        if have.strip():
            return
        _run(['docker', 'exec', '-u', '0', self.name, 'bash', '-c',
              'DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends socat >/dev/null 2>&1 || '
              '(DEBIAN_FRONTEND=noninteractive apt-get update -qq >/dev/null && '
              'DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends socat >/dev/null)'])

    def _loopback_forwarded(self, port: str) -> bool:
        res = subprocess.run(['docker', 'exec', self.name, 'bash', '-c',
                              f'exec 3<>/dev/tcp/127.0.0.1/{port}'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return res.returncode == 0

    def _ensure_decepticon_bridge(self) -> bool:
        """Attach to the Compose network and forward the launcher's loopback
        probes to the stack services. Returns True once every forward is up;
        False while the stack network does not exist yet (fresh install,
        before the first `compose up`)."""
        network = self._decepticon_compose_network()
        if not network:
            return False
        info = _container_state(self.name) or {}
        attached = (info.get('NetworkSettings', {}).get('Networks', {}) or {})
        if network not in attached:
            _run(['docker', 'network', 'connect', network, self.name], check=False)
        self._ensure_decepticon_socat()
        for port, target in self.DECEPTICON_LOOPBACK_FORWARDS.items():
            if self._loopback_forwarded(port):
                continue
            _run(['docker', 'exec', '-d', '-u', 'securitytool', self.name,
                  'socat', f'TCP-LISTEN:{port},bind=127.0.0.1,fork,reuseaddr', f'TCP:{target}'],
                 check=False)
        return all(self._loopback_forwarded(p) for p in self.DECEPTICON_LOOPBACK_FORWARDS)

    def _start_decepticon_bridge_watcher(self, stop_event: threading.Event) -> threading.Thread:
        """Keep bridging while the tool runs: on a fresh install the Compose
        network only appears mid-boot, after the launcher's own compose up."""
        def _loop() -> None:
            while not stop_event.is_set():
                try:
                    if self._ensure_decepticon_bridge():
                        return
                except Exception:
                    pass
                stop_event.wait(1.0)
        t = threading.Thread(target=_loop, daemon=True)
        t.start()
        return t

    def _start_sandbox_route_watcher(self, stop_event: threading.Event) -> threading.Thread:
        """Watch for newly spawned Strix/Decepticon worker containers on gcage-sec-net
        and point their default route + DNS at gcage-sec-router (10.234.0.2)."""
        configured: set[str] = {ROUTER_NAME, self.name}

        def _loop() -> None:
            while not stop_event.is_set():
                out = _run(['docker', 'ps', '-q', '--filter', f'network={SEC_NETWORK}'], capture=True, check=False)
                for cid in out.splitlines():
                    cid = cid.strip()
                    if not cid or cid in configured:
                        continue
                    cname = _run(['docker', 'inspect', cid, '--format', '{{.Name}}'], capture=True, check=False).lstrip('/')
                    if cname in (ROUTER_NAME, self.name) or cname.startswith('gcage-sec-'):
                        configured.add(cid)
                        continue
                    res = subprocess.run(
                        ['docker', 'exec', '-u', '0', cid, 'sh', '-c',
                         f'ip route replace default via {ROUTER_IP} && printf "nameserver {ROUTER_IP}\\n" > /etc/resolv.conf'],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                    if res.returncode == 0:
                        configured.add(cid)
                stop_event.wait(0.8)

        t = threading.Thread(target=_loop, daemon=True)
        t.start()
        return t

    def command(self, action: str, extra_args: list[str] | None = None) -> None:
        extra_args = extra_args or []
        guest_home = str(self.root)
        info: dict | None = None
        try:
            info = self.inspect()
            running = bool(info['State'].get('Running'))
            status = 'Running' if running else 'Stopped'
        except RuntimeError:
            status = 'Not created'
            running = False

        net_isolated, has_host_sock = self._boundary_posture(info)
        router_st = self.router.status()
        if action == 'status':
            print(json.dumps({
                'tool': self.plugin['id'],
                'instance': self.name,
                'status': status,
                'version_pin': self.plugin['version'],
                'network': SEC_NETWORK,
                'network_isolated': net_isolated,
                'host_docker_socket': has_host_sock,
                'router_running': router_st['running'],
                'router_healthy': router_st['healthy'],
                'router_firewall_active': router_st['firewall_active'],
                'router_ui': router_st['ui_url'],
                'scan_ready': (
                    running and net_isolated and (not has_host_sock)
                    and router_st['healthy'] and router_st['firewall_active']
                ),
            }, indent=2))
        elif action == 'start':
            self.router.ensure()
            if not running:
                _run(['docker', 'start', self.name])
            self.wait()
            self._isolate_to_router_network()
        elif action == 'stop':
            if running:
                _run(['docker', 'stop', '--time', '30', self.name])
        elif action == 'dispose':
            _run(['docker', 'rm', '-f', self.name], check=False)
        elif action in ('version', 'help'):
            if not running:
                _run(['docker', 'start', self.name])
                self.wait()
            env_args = [
                '-e', f'HOME={guest_home}',
                '-e', f'TERM={os.environ.get("TERM", "xterm-256color")}',
                '-e', f'COLORTERM={os.environ.get("COLORTERM", "truecolor")}',
                '-e', f'COLORFGBG={os.environ.get("COLORFGBG", "15;0")}',
            ]
            _run(['docker', 'exec', '-u', 'securitytool', '-w', guest_home, *env_args, self.name,
                  self.plugin['guest_binary'], '--version' if action == 'version' else '--help'])
        elif action == 'scan':
            self.router.ensure()
            if not running:
                _run(['docker', 'start', self.name])
                self.wait()
            self._isolate_to_router_network()
            if self.plugin['id'] == 'decepticon':
                # Seed/refresh the launcher config at its resolved home before
                # any subcommand runs: without <root>/.decepticon/.env the
                # launcher drops into the onboard wizard (huh light ramp on a
                # dark terminal) and doctor's config/auth checks fail.
                self._ensure_decepticon_env()
                # Bridge the launcher's loopback probes (Neo4j rotation,
                # LangGraph readiness) to the DinD sibling stack; the watcher
                # below retries once the Compose network appears mid-boot.
                self._ensure_decepticon_bridge()
            env_args = [
                '-e', f'HOME={guest_home}',
                '-e', f'HTTP_PROXY=http://{ROUTER_IP}:8080',
                '-e', f'HTTPS_PROXY=http://{ROUTER_IP}:8080',
                '-e', 'NO_PROXY=127.0.0.1,localhost',
                '-e', f'TERM={os.environ.get("TERM", "xterm-256color")}',
                '-e', f'COLORTERM={os.environ.get("COLORTERM", "truecolor")}',
                '-e', f'COLORFGBG={os.environ.get("COLORFGBG", "15;0")}',
            ]
            # Auto-wire OmniRoute + Devin SWE-2 Flash Medium when caller didn't override
            env = dict(os.environ)
            if not env.get('OPENAI_API_BASE') or not env.get('LLM_API_KEY'):
                base, key = _detect_omniroute(self.workspace)
                if base and key:
                    env.setdefault('OPENAI_API_BASE', base)
                    env.setdefault('LLM_API_KEY', key)
                    env.setdefault('OPENAI_API_KEY', key)
            if self.plugin['id'] == 'strix':
                env.setdefault('STRIX_LLM', 'openai/dva/swe-2-flash-medium')
                env.setdefault('LLM_PREFLIGHT_TIMEOUT', '60')
            for k, v in env.items():
                if k == 'DECEPTICON_HOME':
                    # The launcher home is managed by this runtime (HOME-based
                    # resolution plus the seeded .decepticon/.env); a stray
                    # exported value would bypass the seeded config entirely.
                    continue
                if k.startswith(('STRIX_', 'DECEPTICON_', 'LLM_')) or k in ('OPENAI_API_BASE', 'OPENAI_API_KEY'):
                    env_args.extend(['-e', f'{k}={v}'])

            stop_ev = threading.Event()
            watcher = self._start_sandbox_route_watcher(stop_ev)
            bridge_watcher = None
            if self.plugin['id'] == 'decepticon':
                bridge_watcher = self._start_decepticon_bridge_watcher(stop_ev)
            try:
                tty_flags = ['-it'] if sys.stdin.isatty() else ['-i']
                print(f'[security-tool] Running {self.plugin["id"]} (router UI: {router_st["ui_url"]})...', flush=True)
                rc = subprocess.run([
                    'docker', 'exec', *tty_flags, '-u', 'securitytool', '-w', guest_home,
                    *env_args, self.name, self.plugin['guest_binary'], *extra_args,
                ]).returncode
                if rc != 0:
                    raise SystemExit(rc)
            finally:
                stop_ev.set()
                watcher.join(timeout=2)
                if bridge_watcher is not None:
                    bridge_watcher.join(timeout=2)
        else:
            raise RuntimeError(f'Unknown action: {action}')


def main() -> int:
    raw_args = sys.argv[1:]
    if not raw_args:
        print('Usage: security-runtime.py <tool|router> <action|args...>', file=sys.stderr)
        return 1
    tool = raw_args[0]
    workspace = ROOT
    for i, a in enumerate(raw_args):
        if a == '--workspace' and i + 1 < len(raw_args):
            workspace = pathlib.Path(raw_args[i + 1])
            break

    if tool == 'router':
        action = raw_args[1] if len(raw_args) > 1 else 'status'
        extra = raw_args[2:] if len(raw_args) > 2 else []
        try:
            RouterManager(workspace).command(action, extra)
            return 0
        except Exception as exc:
            print('[security-router] ' + str(exc), file=sys.stderr)
            return 1

    registry = plugins()
    if tool not in registry:
        print(f'[security-tool] Unknown tool: {tool}', file=sys.stderr)
        return 1

    lifecycle = {'status', 'start', 'stop', 'restart', 'provision', 'dispose', 'version', 'list'}
    action = raw_args[1] if len(raw_args) > 1 else ''
    confirm = '--confirm' in raw_args

    runtime = Runtime(workspace, registry[tool])
    try:
        if action == 'list':
            router_st = RouterManager(workspace).status()
            items = []
            for p in registry.values():
                rt = Runtime(workspace, p)
                info = _container_state(rt.name)
                running = bool(info and info['State'].get('Running'))
                net_isolated, has_host_sock = rt._boundary_posture(info)
                items.append({
                    'id': p['id'],
                    'version': p['version'],
                    'runtime': 'docker-router',
                    'status': 'Running' if running else ('Stopped' if info else 'Not created'),
                    'network_isolated': net_isolated,
                    'host_docker_socket': has_host_sock,
                    'scan_ready': (
                        running and net_isolated and (not has_host_sock)
                        and router_st['healthy'] and router_st['firewall_active']
                    ),
                })
            print(json.dumps({'router': router_st, 'tools': items}, indent=2))
            return 0
        if action == 'provision':
            if not confirm: raise ValueError('Provision requires --confirm')
            runtime.provision()
        elif action == 'dispose':
            if not confirm: raise ValueError('Dispose requires --confirm')
            runtime.command('dispose')
        elif action in ('status', 'start', 'stop', 'version'):
            runtime.command(action)
        else:
            # Any other subcommand or flag (scan, --help, view, auth, bare, etc.) passes to tool binary
            tool_args = raw_args[1:] if len(raw_args) > 1 else []
            if tool_args and tool_args[0] == 'scan':
                tool_args = tool_args[1:]
            runtime.command('scan', tool_args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1
    except (Exception, KeyboardInterrupt) as exc:
        print('[security-tool] ' + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
