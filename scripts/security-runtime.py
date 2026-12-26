#!/usr/bin/env python3
"""Operator-owned security-tool environments (Docker + Glassgate router).

Topology:
  - Isolated internal Docker network `gcage-sec-net` (10.234.0.0/24, --internal,
    zero host NAT and zero direct internet route).
  - `gcage-sec-router` attached to `gcage-sec-net` (10.234.0.2) and `bridge`.
    Runs Glassgate v0.5.5 in transparent container-interception mode with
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
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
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
HELPER_IMAGE = 'gcage-sec-helper:1'
# The `docker` wrapper installed in dashboard-tool operator containers (and, via
# the engine patch, in OpenHack's runner image): scripts/security-tools/openhack/
# gcage-docker-shim. Containers started without an explicit --network land on
# gcage-sec-net behind the router.
SHIM_FILE = ROOT / 'scripts/security-tools/openhack/gcage-docker-shim'
DOCKER_SHIM = SHIM_FILE.read_text()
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


def _step(msg: str) -> None:
    print(f'[security-tool] {msg}', flush=True)


def _free_port(exclude: tuple[int, ...] = ()) -> int:
    """Ask the kernel for a free loopback port. Never a hardcoded default: the
    result is persisted per tool (see Runtime.ui_port) and printed by status."""
    for _ in range(50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        if port >= 1024 and port not in exclude:
            return port
    raise RuntimeError('Could not find a free loopback port')


def _port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(('127.0.0.1', port))
        except OSError:
            return False
    return True


def _http_json(url: str, timeout: int = 3) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception:
        return None


def _sha256_of(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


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

    def allow_many(self, domains: list[str]) -> list[str]:
        """Add several domains to the router allowlist with ONE router restart.
        Returns the domains that were newly added."""
        self._ensure_configs()
        pol = self.root / 'egress.yaml'
        txt = pol.read_text()
        added = []
        for domain in domains:
            domain = domain.strip()
            if not re.fullmatch(r'[A-Za-z0-9.*_:-]+', domain):
                raise ValueError(f'Invalid domain: {domain}')
            if f'  - {domain}\n' in txt or domain in added:
                continue
            added.append(domain)
        if added:
            block = ''.join(f'  - {d}\n' for d in added)
            pol.write_text(txt.replace('allowed_domains:\n', 'allowed_domains:\n' + block, 1))
            if _container_state(ROUTER_NAME):
                _run(['docker', 'restart', ROUTER_NAME], capture=True)
                self.wait_ready()
        return added

    def command(self, action: str, extra: list[str]) -> None:
        if action == 'status':
            print(json.dumps(self.status(), indent=2))
        elif action in ('start', 'provision'):
            self.ensure()
            print(json.dumps(self.status(), indent=2))
        elif action == 'stop':
            _run(['docker', 'stop', '--timeout', '15', ROUTER_NAME], check=False)
            print(f'[security-router] Stopped {ROUTER_NAME} (fail-closed: {SEC_NETWORK} has no internet route).')
        elif action == 'restart':
            _run(['docker', 'restart', ROUTER_NAME], capture=True)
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
                    _run(['docker', 'restart', ROUTER_NAME], capture=True)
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
        try:
            _run(['docker', 'network', 'connect', SEC_NETWORK, self.name])
            _run(['docker', 'exec', self.name, 'bash', '-c',
                  'DEBIAN_FRONTEND=noninteractive apt-get update -qq && '
                  'DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends docker.io docker-compose-v2 docker-buildx ca-certificates curl socat iproute2 >/dev/null'])
            sock_gid = _run(['stat', '-c', '%g', '/var/run/docker.sock'], capture=True)
            _run(['docker', 'exec', self.name, 'groupadd', '-f', '-g', sock_gid, 'hostdocker'])
            # Dashboard tools keep their state on the host filesystem: run as the host
            # uid (-o: the image's own 'ubuntu' user may already hold it) so the host
            # user and the devcontainer's secrets backup can still read and write it.
            uid_flags = f'-o -u {os.getuid()} ' if self.plugin.get('ui') else ''
            _run(['docker', 'exec', self.name, 'bash', '-c',
                  f'id securitytool >/dev/null 2>&1 || useradd -m -d {guest_home} -s /bin/bash {uid_flags}-G hostdocker securitytool'])
            _run(['docker', 'exec', self.name, 'chown', '-R', 'securitytool:securitytool', guest_home])
            self._isolate_to_router_network()
        except Exception:
            _run(['docker', 'rm', '-f', self.name], capture=True, check=False)
            raise

        if self.plugin['id'] == 'decepticon':
            self._ensure_decepticon_env()

        if self.plugin.get('router_allow'):
            self.preflight()
        if self.plugin.get('ui'):
            self._configure_dashboard_tool()
            self.start_ui()
        self.command('version')
        print(f'[security-tool] Provisioned {self.name}. Router UI: http://127.0.0.1:{ROUTER_UI_PORT}/', flush=True)
        if self.plugin.get('ui'):
            print(f'[security-tool] {self.plugin["label"]} dashboard: {self.ui_url()}', flush=True)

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

    # ---- dashboard tools (OpenHack): UI port, relay, sidecar, lifecycle ----

    @property
    def ui_name(self) -> str:
        return self.name + '-ui'

    @property
    def state_dir(self) -> pathlib.Path:
        return self.root / '.openhack'

    def _exec(self, args: list[str], *, user: str = 'securitytool', capture: bool = False,
              check: bool = True, timeout: int = 120) -> str:
        guest_home = str(self.root)
        env = ['-e', f'HOME={guest_home}', '-e', f'OPENHACK_HOME={self.state_dir}']
        for k, v in (self.plugin.get('env') or {}).items():
            env += ['-e', f'{k}={v}']
        return _run(['docker', 'exec', '-u', user, '-w', guest_home, *env, self.name, *args],
                    capture=capture, check=check, timeout=timeout)

    def ui_port(self) -> int:
        """The host loopback port of the dashboard, probed once and persisted.

        OpenHack rejects any request whose Host header is not its own
        127.0.0.1:<port>, so the same number is used inside the operator
        container, on the sidecar and on the host. A persisted port is kept
        while our sidecar publishes it or it is still free; otherwise a new
        free one is probed."""
        port_file = self.root / 'ui.port'
        saved = 0
        try:
            saved = int(port_file.read_text().strip())
        except (OSError, ValueError):
            pass
        info = _container_state(self.ui_name)
        if info and saved:
            binding = (info.get('HostConfig', {}).get('PortBindings') or {}).get(f'{saved}/tcp')
            if binding:
                return saved
        if saved and _port_is_free(saved):
            return saved
        port = _free_port()
        port_file.write_text(f'{port}\n')
        return port

    def ui_url(self) -> str:
        return f'http://127.0.0.1:{self.ui_port()}/'

    def ui_healthy(self) -> bool:
        ui = self.plugin.get('ui') or {}
        data = _http_json(f'http://127.0.0.1:{self.ui_port()}{ui.get("health_path", "/")}', timeout=3)
        return bool(data and data.get('app') == ui.get('health_app', data.get('app')))

    def _configure_dashboard_tool(self) -> None:
        """Keep the reviewed pin: no self-update, no telemetry, saved port."""
        port = self.ui_port()
        self._ensure_pentest_docker()
        self._exec(['mkdir', '-p', str(self.state_dir), str(self.root / 'projects'), str(self.root / 'logs')])
        for key, val in (('telemetry', 'off'), ('updateCheck', 'off'), ('port', str(port))):
            self._exec([self.plugin['guest_binary'], 'config', 'set', key, val], capture=True, check=False)

    def _ensure_pentest_docker(self) -> None:
        """Make the operator's docker CLI usable for pentests and routed.

        - docker-buildx: OpenHack builds its images with `docker build --progress`,
          which the distro docker.io CLI rejects without the buildx plugin. The
          operator has no internet, so a throwaway container downloads the deb.
        - the `docker` shim and helper image (see DOCKER_SHIM) that keep pentest
          containers behind gcage-sec-router.
        """
        res = subprocess.run(['docker', 'exec', self.name, 'docker', 'buildx', 'version'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode != 0:
            print('[security-tool] Installing docker-buildx in the operator (deb fetched by a throwaway container; the operator stays isolated)...', flush=True)
            downloader = f'gcage-sec-dl-{secrets.token_hex(6)}'
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = pathlib.Path(tmp)
                try:
                    _run(['docker', 'run', '--name', downloader, 'ubuntu:26.04', 'bash', '-c',
                          'set -e; mkdir -p /out && chmod 0755 /out && '
                          'chown _apt /out 2>/dev/null || true; '
                          'cd /out && apt-get update -qq && '
                          'DEBIAN_FRONTEND=noninteractive apt-get download -qq docker-buildx'],
                         timeout=300)
                    _run(['docker', 'cp', f'{downloader}:/out/.', str(tmp_path)], timeout=120)
                finally:
                    _run(['docker', 'rm', '-f', downloader], capture=True, check=False, timeout=60)
                entries = sorted(tmp_path.iterdir())
                if len(entries) != 1:
                    raise RuntimeError(
                        f'docker-buildx package download produced unexpected files ({len(entries)})'
                    )
                deb = entries[0]
                st = os.lstat(deb)
                if not stat.S_ISREG(st.st_mode) or not (
                    deb.name.startswith('docker-buildx') and deb.name.endswith('.deb')
                ):
                    raise RuntimeError(f'docker-buildx download rejected unexpected artifact: {deb.name}')
                _run(['docker', 'cp', str(deb), f'{self.name}:/tmp/docker-buildx.deb'])
            _run(['docker', 'exec', '-u', '0', self.name, 'bash', '-c',
                  'dpkg -i /tmp/docker-buildx.deb >/dev/null && rm -f /tmp/docker-buildx.deb'])
        if subprocess.run(['docker', 'image', 'inspect', HELPER_IMAGE],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
            print(f'[security-tool] Building {HELPER_IMAGE} (iproute2 for routing pentest containers)...', flush=True)
            subprocess.run(['docker', 'build', '-q', '-t', HELPER_IMAGE, '-'], check=True, text=True, timeout=300,
                           input='FROM ubuntu:26.04\nRUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive '
                                 'apt-get install -y -qq --no-install-recommends iproute2 >/dev/null && '
                                 'rm -rf /var/lib/apt/lists/*\n', stdout=subprocess.DEVNULL)
        _run(['docker', 'exec', '-u', '0', '-e', f'SHIM={DOCKER_SHIM}', self.name, 'bash', '-c',
              'printf "%s" "$SHIM" > /usr/local/bin/docker.new && chmod 0755 /usr/local/bin/docker.new && '
              'mv /usr/local/bin/docker.new /usr/local/bin/docker'])

    def _operator_sec_ip(self) -> str:
        info = _container_state(self.name) or {}
        return ((info.get('NetworkSettings', {}).get('Networks') or {}).get(SEC_NETWORK) or {}).get('IPAddress', '')

    def _tcp_open_in_operator(self, host: str, port: int) -> bool:
        res = subprocess.run(['docker', 'exec', self.name, 'bash', '-c', f'exec 3<>/dev/tcp/{host}/{port}'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return res.returncode == 0

    def _ensure_ui_sidecar(self, port: int) -> None:
        """The operator container sits on an --internal network with no host NAT, so
        it cannot publish a port. A small dual-homed relay does: it publishes
        127.0.0.1:<port> (host loopback only) and forwards to the operator by name."""
        name = self.ui_name
        info = _container_state(name)
        if info:
            if info['Config']['Labels'].get('gcage.security-owner') != self.owner:
                raise RuntimeError('UI relay ownership mismatch; refusing to manage it')
            bound = ((info.get('HostConfig', {}).get('PortBindings') or {}).get(f'{port}/tcp') or [{}])[0].get('HostPort')
            cmd_joined = ' '.join(info['Config'].get('Cmd') or [])
            if bound == str(port) and 'range=' in cmd_joined:
                if not info['State'].get('Running'):
                    _run(['docker', 'start', name], capture=True)
                nets = (info.get('NetworkSettings', {}).get('Networks') or {})
                if SEC_NETWORK not in nets:
                    _run(['docker', 'network', 'connect', SEC_NETWORK, name], check=False)
                return
            _run(['docker', 'rm', '-f', name], capture=True)
        script = (
            'set -e; command -v socat >/dev/null 2>&1 || '
            '(DEBIAN_FRONTEND=noninteractive apt-get update -qq && '
            'DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends socat >/dev/null); '
            'HEX=$(awk \'$2 == "00000000" && $3 != "00000000" { print $3; exit }\' /proc/net/route); '
            'if [ "${#HEX}" -ne 8 ]; then echo "unable to resolve bridge gateway" >&2; exit 1; fi; '
            'GW="$((16#${HEX:6:2})).$((16#${HEX:4:2})).$((16#${HEX:2:2})).$((16#${HEX:0:2}))"; '
            f'exec socat TCP-LISTEN:{port},fork,reuseaddr,range=${{GW}}/32 TCP:{self.name}:{port}'
        )
        _run([
            'docker', 'run', '-d', '--name', name,
            '--label', f'gcage.security-owner={self.owner}',
            '--restart', 'unless-stopped',
            '-p', f'127.0.0.1:{port}:{port}',
            'ubuntu:26.04', 'bash', '-c', script,
        ])
        _run(['docker', 'network', 'connect', SEC_NETWORK, name])

    def start_ui(self) -> None:
        """Idempotently bring up dashboard, in-container relay and host relay."""
        port = self.ui_port()
        guest = self.plugin['guest_binary']
        if not self._tcp_open_in_operator('127.0.0.1', port):
            patched = bool(self.engine_env())
            _step(f'Starting the dashboard on 127.0.0.1:{port} ({"patched, router-aware engine" if patched else "stock engine: run build-images"})...')
            self._exec([guest, 'config', 'set', 'port', str(port)], capture=True, check=False)
            envs = ''.join(f'{e.split("=", 1)[0]}={shlex.quote(e.split("=", 1)[1])} ' for e in self.engine_env())
            self._exec(['sh', '-c', f'mkdir -p logs && {envs}exec {guest} dashboard start --no-open --port {port} >> logs/dashboard.log 2>&1'],
                       check=False)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline and not self._tcp_open_in_operator('127.0.0.1', port):
            time.sleep(1)
        if not self._tcp_open_in_operator('127.0.0.1', port):
            raise RuntimeError(f'{self.plugin["label"]} dashboard did not start (see: gcage openhack logs)')
        _step('Dashboard is listening; checking the in-container and host relays...')
        ip = self._operator_sec_ip()
        if not ip:
            raise RuntimeError(f'{self.name} has no address on {SEC_NETWORK}')
        if not self._tcp_open_in_operator(ip, port):
            _run(['docker', 'exec', '-d', '-u', 'securitytool', self.name, 'socat',
                  f'TCP-LISTEN:{port},bind={ip},fork,reuseaddr', f'TCP:127.0.0.1:{port}'])
        self._ensure_ui_sidecar(port)
        _step(f'Waiting for the dashboard to answer on the host (127.0.0.1:{port})...')
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and not self.ui_healthy():
            time.sleep(1.5)
        self._write_state()
        _step('Dashboard ready.' if self.ui_healthy() else 'WARNING: dashboard did not answer yet; see: gcage openhack logs')

    def stop_ui(self) -> None:
        if self.plugin.get('ui'):
            if _container_state(self.name) and (_container_state(self.name) or {}).get('State', {}).get('Running'):
                _step('Stopping the dashboard (checkpoints running scans)...')
                self._exec([self.plugin['guest_binary'], 'dashboard', 'stop'], capture=True, check=False, timeout=60)
            _step(f'Stopping the host relay {self.ui_name}...')
            _run(['docker', 'stop', '--timeout', '5', self.ui_name], capture=True, check=False)

    def _write_state(self) -> None:
        """Host-side state file the devcontainer's openhack-ctl.sh reads (it has no Docker)."""
        data = {'tool': self.plugin['id'], 'version_pin': self.plugin['version'],
                'ui_port': self.ui_port(), 'ui_url': self.ui_url(), 'updated': int(time.time())}
        tmp = self.root / 'state.json.tmp'
        tmp.write_text(json.dumps(data, indent=2) + '\n')
        tmp.chmod(0o644)
        tmp.replace(self.root / 'state.json')

    def require_running(self) -> None:
        info = self.inspect()
        if not info['State'].get('Running'):
            raise RuntimeError(f'{self.name} is not running; run: gcage {self.plugin["id"]} start')

    def logs(self) -> None:
        self.require_running()
        _run(['docker', 'exec', self.name, 'sh', '-c',
              f'tail -n 80 {self.root}/logs/dashboard.log; for f in {self.state_dir}/dashboard-*.log; do [ -f "$f" ] && echo "== $f" && tail -n 40 "$f"; done; true'],
             check=False)

    def backup(self) -> None:
        """Archive the tool's home (provider keys, scans, findings, notes) to
        <root>/backup, owned by the host user so devcontainer backups can read it."""
        self.require_running()
        bdir = self.root / 'backup'
        guest_archive = f'{bdir}/{self.plugin["id"]}-home.tgz'
        self._exec(['sh', '-c', f'umask 077 && mkdir -p {bdir} && tar czf {guest_archive}.tmp -C {self.root} .openhack && mv {guest_archive}.tmp {guest_archive}'])
        self._exec(['sh', '-c', f'chown {os.getuid()}:{os.getgid()} {bdir} {guest_archive} && chmod 700 {bdir} && chmod 600 {guest_archive}'], user='root')
        print(f'[security-tool] Backed up {self.state_dir} -> {guest_archive}')

    def restore(self, force: bool = False) -> None:
        self.require_running()
        archive = f'{self.root}/backup/{self.plugin["id"]}-home.tgz'
        self._exec(['sh', '-c', f'test -f {archive}'])
        if force:
            self._exec([self.plugin['guest_binary'], 'dashboard', 'stop'], check=False, timeout=60)
            flags = '--overwrite'
        else:
            flags = '--skip-old-files'
        self._exec(['sh', '-c', f'tar xzf {archive} {flags} -C {self.root}'], user='root')
        self._exec(['chown', '-R', 'securitytool:securitytool', str(self.state_dir)], user='root')
        self.start_ui()
        print(f'[security-tool] Restored {self.state_dir} from {archive}')

    def add_project(self, src: str) -> None:
        """Copy a source tree where the operator container can see it."""
        path = pathlib.Path(src).expanduser().resolve()
        if not path.is_dir():
            raise ValueError(f'Not a directory: {src}')
        self.require_running()
        dest = self.root / 'projects' / path.name
        _run(['docker', 'cp', str(path), f'{self.name}:{dest}'])
        _run(['docker', 'exec', '-u', '0', self.name, 'chown', '-R', 'securitytool:securitytool', str(dest)])
        print(f'[security-tool] Copied {path} -> {dest} (choose this folder in the dashboard)')

    def doctor(self) -> int:
        """Print dependency, container, gateway and loopback checks; non-zero on any FAIL."""
        failures = 0

        def row(ok: bool, name: str, detail: str = '') -> None:
            nonlocal failures
            failures += 0 if ok else 1
            print(f'{"ok  " if ok else "FAIL"} {name}' + (f': {detail}' if detail else ''))

        try:
            info = self.inspect()
        except RuntimeError as exc:
            row(False, 'operator container', str(exc))
            return 1
        running = bool(info['State'].get('Running'))
        row(running, 'operator container', f'{self.name} {"running" if running else "stopped"}')
        net_isolated, has_sock = self._boundary_posture(info)
        row(net_isolated, 'network isolation', f'{SEC_NETWORK} only, no bridge/host')
        row(has_sock, 'docker socket (required for pentests)', 'mounted' if has_sock else 'missing')
        rt = self.router.status()
        row(rt['healthy'] and rt['firewall_active'], 'egress router', f'{ROUTER_NAME} healthy={rt["healthy"]} firewall={rt["firewall_active"]}')
        if not running:
            return failures or 1
        try:
            ver = self._exec([self.plugin['guest_binary'], 'version'], capture=True, timeout=30)
            row(ver.strip().endswith(self.plugin['version']), 'version pin', f'{ver.strip()} (pin {self.plugin["version"]})')
        except Exception as exc:
            row(False, 'version pin', str(exc))
        try:
            dk = self._exec([self.plugin['guest_binary'], 'docker', 'status'], capture=True, timeout=30)
            row('can run' in dk, 'docker for pentests (from operator)', dk.strip())
        except Exception as exc:
            row(False, 'docker for pentests (from operator)', str(exc))
        bx = subprocess.run(['docker', 'exec', self.name, 'docker', 'buildx', 'version'],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        row(bx, 'docker buildx (image builds)')
        shim = subprocess.run(['docker', 'exec', self.name, 'grep', '-q', 'gcage-sec-net', '/usr/local/bin/docker'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        row(shim, 'pentest containers routed via router (docker shim)')
        if self.plugin.get('engine'):
            marker = self.patched_engine / '.gcage-patched'
            row(marker.exists(), 'patched engine (router-aware images)', str(self.patched_engine) if marker.exists() else 'run: gcage openhack build-images')
            if marker.exists():
                for name, tag in json.loads(marker.read_text()).items():
                    ok = subprocess.run(['docker', 'image', 'inspect', tag], stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL).returncode == 0
                    row(ok, f'image {name}', tag)
                pid = self._exec(['sh', '-c', 'pid=$(pgrep -f "openhack dashboard" | head -1); '
                                  'tr "\\0" "\\n" < /proc/$pid/environ 2>/dev/null | grep -c ^OPENHACK_PENTEST_ENGINE='],
                                 capture=True, check=False).strip()
                row(pid == '1', 'dashboard runs with the patched engine')
        try:
            cfg = json.loads(self._exec([self.plugin['guest_binary'], 'config', '--json'], capture=True, timeout=30) or '{}')
            row(cfg.get('port') == self.ui_port(), 'saved port matches published port', str(cfg.get('port')))
            row(str(cfg.get('telemetry', 'off')).lower() in ('off', 'false', '0'), 'telemetry off')
            row(str(cfg.get('updateCheck', 'off')).lower() in ('off', 'false', '0'), 'self-update check off (pin is managed by `update`)')
        except Exception as exc:
            row(False, 'config', str(exc))
        port = self.ui_port()
        row(self._tcp_open_in_operator('127.0.0.1', port), 'dashboard listening in operator', f'127.0.0.1:{port}')
        sc = _container_state(self.ui_name)
        row(bool(sc and sc['State'].get('Running')), 'host relay', self.ui_name)
        row(self.ui_healthy(), 'dashboard reachable from host', self.ui_url())
        return failures

    # ---- update lifecycle: reviewed pin, checksum-verified, explicit ----

    # ---- vendored engine patches, prebuilt images, router preflight ----

    IMAGE_SPECS = (
        ('proxy', 'docker/proxy.Dockerfile', 'docker', ('docker/proxy.Dockerfile', 'docker/egress_proxy.py')),
        ('agent', 'docker/agent.Dockerfile', 'docker', ('docker/agent.Dockerfile',)),
        ('runner', 'docker/runner.Dockerfile', '.', ('docker/runner.Dockerfile', 'pyproject.toml', 'prices.json', 'src')),
    )

    @property
    def patched_engine(self) -> pathlib.Path:
        return self.root / ((self.plugin.get('engine') or {}).get('dir', 'engine-gcage'))

    @staticmethod
    def _engine_files(root: pathlib.Path, rel: str) -> list[str]:
        full = root / rel
        if not full.is_dir():
            return [rel]
        out: list[str] = []
        for name in sorted(n.name for n in full.iterdir() if n.name != '__pycache__' and not n.name.endswith('.pyc')):
            out += Runtime._engine_files(root, f'{rel}/{name}')
        return out

    def image_tag(self, root: pathlib.Path, inputs: tuple[str, ...]) -> str:
        """Port of OpenHack's imageTag(): sha256 over each input file's relative
        path and bytes (NUL-separated), first 12 hex digits. The launcher skips any
        image whose local tag already exists, so building with this tag is what
        lets us prebuild."""
        h = hashlib.sha256()
        for f in sorted(f for i in inputs for f in self._engine_files(root, i)):
            h.update(f.encode() + b'\x00')
            h.update((root / f).read_bytes() + b'\x00')
        return h.hexdigest()[:12]

    def image_names(self, root: pathlib.Path) -> dict[str, str]:
        return {name: f'openhack-pentest-{name}:{self.image_tag(root, inputs)}'
                for name, _df, _ctx, inputs in self.IMAGE_SPECS}

    def _router_ca(self) -> str:
        ca = _run(['docker', 'exec', ROUTER_NAME, 'cat', '/gateway/config/creds/ca/ca.crt'], capture=True, check=False)
        if 'BEGIN CERTIFICATE' not in ca:
            raise RuntimeError(f'Could not read the router CA from {ROUTER_NAME}; start the router first')
        return ca.strip() + '\n'

    def prepare_engine(self) -> pathlib.Path:
        """Copy the unpacked engine, apply the vendored patches, drop in the shim and
        the router CA. Every anchor must match exactly once or nothing is built."""
        ver = self.plugin['version']
        src = self.state_dir / 'pentest' / f'engine-{ver}'
        if not (src / '.complete').exists():
            port = self.ui_port()
            _http_json(f'http://127.0.0.1:{port}/api/pentests/setup', timeout=60)  # makes OpenHack unpack its engine
            for _ in range(30):
                if (src / '.complete').exists():
                    break
                time.sleep(1)
        if not (src / '.complete').exists():
            raise RuntimeError(f'OpenHack has not unpacked its engine at {src}; open the Pentests page once and retry')
        spec = json.loads((ROOT / self.plugin['engine']['patches']).read_text())
        if spec['engine_version'] != ver:
            raise RuntimeError(f'Patches are for {spec["engine_version"]}, pin is {ver}: re-validate them for the new release')
        dest = self.patched_engine
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(src, dest, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        sources = {'@shim': DOCKER_SHIM, '@router-ca': self._router_ca()}
        for rel, token in spec['files'].items():
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(sources[token])
            if token == '@shim':
                target.chmod(0o755)
        for edit in spec['edits']:
            f = dest / edit['file']
            text = f.read_text()
            if text.count(edit['anchor']) != 1:
                shutil.rmtree(dest, ignore_errors=True)
                raise RuntimeError(f'Patch anchor not found exactly once in {edit["file"]}: upstream changed, re-validate the patch')
            repl = edit['text'] + edit['anchor'] if edit['where'] == 'before' else edit['anchor'] + edit['text']
            f.write_text(text.replace(edit['anchor'], repl))
        # OpenHack tags an image by hashing only its Dockerfile text, so a changed shim
        # or router CA would keep the old tag. Stamp each edited Dockerfile with a hash of
        # the files it COPYs to force a new tag (and a rebuild) when they change.
        for rel in sorted({e['file'] for e in spec['edits']}):
            used = sorted({u for e in spec['edits'] if e['file'] == rel for u in e.get('uses', [])})
            stamp = hashlib.sha256(''.join(sources[u] for u in used).encode()).hexdigest()[:12]
            f = dest / rel
            f.write_text(f.read_text().rstrip('\n') + f'\n# gcage-patch-id: {stamp}\n')
        return dest

    def build_images(self) -> None:
        """Prebuild the three pentest images from the patched engine under the tags
        OpenHack expects, so the first pentest never builds. Builds run on the host
        daemon at install time (pinned, reviewed Dockerfiles, not engagement traffic)."""
        self.require_running()
        self.router.ensure()
        root = self.prepare_engine()
        names = self.image_names(root)
        for name, dockerfile, context, _inputs in self.IMAGE_SPECS:
            tag = names[name]
            if subprocess.run(['docker', 'image', 'inspect', tag], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0:
                print(f'[security-tool] {tag} already built')
                continue
            print(f'[security-tool] Building {tag} (can take several minutes)...', flush=True)
            _run(['docker', 'build', '-q', '-t', tag, '-f', str(root / dockerfile), str(root / context)], timeout=3600)
        (root / '.gcage-patched').write_text(json.dumps(names, indent=2) + '\n')
        print('[security-tool] Images ready: ' + ', '.join(names.values()))
        self.restart_dashboard()

    def restart_dashboard(self, force: bool = False) -> None:
        """Restart the dashboard so it picks up OPENHACK_PENTEST_ENGINE. Refused while a scan or pentest is running."""
        data = _http_json(f'http://127.0.0.1:{self.ui_port()}/api/health', timeout=3) or {}
        if int(data.get('activeScans', 0) or 0) > 0:
            _step('A scan or pentest is running: leaving the dashboard alone. The patched engine is used after the '
                  'next restart (gcage openhack restart once it finishes).')
            return
        _step('Stopping the dashboard (checkpoints running scans)...')
        self._exec([self.plugin['guest_binary'], 'dashboard', 'stop'], capture=True, check=False, timeout=60)
        self.start_ui()

    def engine_env(self) -> list[str]:
        marker = self.patched_engine / '.gcage-patched'
        return [f'OPENHACK_PENTEST_ENGINE={self.patched_engine}'] if marker.exists() else []

    ROUTER_PREFLIGHT_NOTE = ('the router blocks everything by default; these hosts are the tool\'s own baseline '
                             '(model providers, GitHub releases, Docker registries). Per-engagement hosts '
                             '(your target, your model endpoint) are added with `gcage openhack allow <host>`.')

    def preflight(self) -> list[str]:
        """Seed the router allowlist with the tool's baseline hosts (one restart, idempotent)."""
        added = self.router.allow_many(list(self.plugin.get('router_allow') or []))
        if added:
            print(f'[security-tool] Router preflight: allowed {len(added)} host(s): {", ".join(added)}')
        return added

    def plugin_file(self) -> pathlib.Path:
        return ROOT / 'scripts/security-tools' / f'{self.plugin["id"]}.json'

    def latest_release(self) -> dict:
        repo = self.plugin.get('release_repo')
        if not repo:
            raise ValueError(f'{self.plugin["id"]} has no release_repo; update the plugin pin by hand')
        data = _http_json(f'https://api.github.com/repos/{repo}/releases/latest', timeout=20)
        if not data or not data.get('tag_name'):
            raise RuntimeError('Could not read the latest release from GitHub')
        return {'tag': data['tag_name'], 'version': data['tag_name'].lstrip('v')}

    def update(self, confirm: bool) -> None:
        latest = self.latest_release()
        cur = self.plugin['version']
        print(f'[security-tool] {self.plugin["id"]}: pinned {cur}, latest {latest["version"]}')
        policy = (self.plugin.get('update') or {}).get('policy', 'managed')
        if policy == 'vendored':
            note = (self.plugin.get('update') or {}).get('note', '')
            print(f'[security-tool] Update policy: vendored. {note}')
            if latest['version'] != cur:
                print('[security-tool] A newer upstream release exists; it is picked up, re-validated '
                      '(engine patches, images) and shipped in the next Glasscage release.')
            return
        if latest['version'] == cur:
            print('[security-tool] Already on the latest release.')
            return
        if not confirm:
            print('[security-tool] Re-run with --confirm to verify checksums, rewrite the pin and re-provision '
                  '(state in .openhack is kept). Refused while a scan or pentest is running.')
            return
        if _container_state(self.name):
            self.inspect()
            if (_container_state(self.name) or {})['State'].get('Running'):
                st = self._exec([self.plugin['guest_binary'], 'dashboard', 'status', '--json'], capture=True, check=False)
                try:
                    if int(json.loads(st or '{}').get('activeScans', 0)) > 0:
                        raise RuntimeError('A scan or pentest is running; refusing to update')
                except (ValueError, TypeError):
                    pass
        new = json.loads(self.plugin_file().read_text())
        ver, tag = latest['version'], latest['tag']
        base = f'https://github.com/{self.plugin["release_repo"]}/releases/download/{tag}'
        new['version'], new['release_base'] = ver, base
        names = {'x86_64': 'x64', 'aarch64': 'arm64'}
        for arch, suffix in names.items():
            art = f'openhack-{ver}-linux-{suffix}.tar.gz' if self.plugin['id'] == 'openhack' else None
            if not art:
                raise ValueError('update is only implemented for openhack-style artifacts')
            with urllib.request.urlopen(f'{base}/{art}.sha256', timeout=30) as resp:
                published = resp.read().decode().split()[0].strip().lower()
            if not re.fullmatch(r'[0-9a-f]{64}', published):
                raise ValueError(f'Bad published checksum for {art}')
            new['architectures'][arch] = {'artifact': art, 'member': f'openhack-{ver}-linux-{suffix}/openhack', 'sha256': published}
        mine = new['architectures'].get(platform.machine())
        if not mine:
            raise ValueError(f'Architecture {platform.machine()} not reviewed for {self.plugin["id"]}')
        archive = self.root / mine['artifact']
        tmp = archive.with_suffix('.partial')
        try:
            with urllib.request.urlopen(f'{base}/{mine["artifact"]}', timeout=60) as resp, tmp.open('wb') as out:
                shutil.copyfileobj(resp, out)
            if _sha256_of(tmp) != mine['sha256']:
                raise ValueError('Downloaded archive does not match its published checksum; pin not changed')
            tmp.replace(archive)
        finally:
            tmp.unlink(missing_ok=True)
        for old in self.root.glob('openhack-*.tar.gz'):
            if old.name != archive.name:
                old.unlink(missing_ok=True)
        self.plugin_file().write_text(json.dumps(new, indent=2) + '\n')
        print(f'[security-tool] Pin rewritten to {ver} in {self.plugin_file()} - review and commit it.')
        self.plugin.update(new)
        if _container_state(self.name):
            self.stop_ui()
            _run(['docker', 'rm', '-f', self.ui_name], capture=True, check=False)
            _run(['docker', 'rm', '-f', self.name], capture=True, check=False)
            self.provision()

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
            ui_status = {}
            if self.plugin.get('ui'):
                sidecar = _container_state(self.ui_name)
                ui_status = {
                    'ui_port': self.ui_port(),
                    'ui_url': self.ui_url(),
                    'ui_relay_running': bool(sidecar and sidecar['State'].get('Running')),
                    'ui_healthy': self.ui_healthy() if running else False,
                    'ui_auth': 'none upstream; published on host loopback only',
                }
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
                **ui_status,
            }, indent=2))
        elif action == 'start':
            self.router.ensure()
            if not running:
                _run(['docker', 'start', self.name], capture=True)
            self.wait()
            self._isolate_to_router_network()
            if self.plugin.get('router_allow'):
                self.preflight()
            if self.plugin.get('ui'):
                self._configure_dashboard_tool()
                self.start_ui()
                print(f'[security-tool] {self.plugin["label"]} dashboard: {self.ui_url()}')
        elif action == 'stop':
            if running:
                self.stop_ui()
                _step(f'Stopping the operator container {self.name} (up to 30s)...')
                _run(['docker', 'stop', '--timeout', '30', self.name], capture=True)
                _step('Stopped.')
        elif action == 'dispose':
            if self.plugin.get('ui'):
                _run(['docker', 'rm', '-f', self.ui_name], capture=True, check=False)
            _run(['docker', 'rm', '-f', self.name], capture=True, check=False)
        elif action in ('version', 'help'):
            if not running:
                _run(['docker', 'start', self.name], capture=True)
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
                _run(['docker', 'start', self.name], capture=True)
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
            for k, v in (self.plugin.get('env') or {}).items():
                env_args.extend(['-e', f'{k}={v}'])
            if self.plugin.get('ui'):
                env_args.extend(['-e', f'OPENHACK_HOME={self.state_dir}'])
            for k, v in env.items():
                if k in ('OPENHACK_HOME', 'OPENHACK_TELEMETRY', 'OPENHACK_NO_UPDATE_CHECK'):
                    continue
                if k == 'DECEPTICON_HOME':
                    # The launcher home is managed by this runtime (HOME-based
                    # resolution plus the seeded .decepticon/.env); a stray
                    # exported value would bypass the seeded config entirely.
                    continue
                if k.startswith(('STRIX_', 'DECEPTICON_', 'LLM_', 'OPENHACK_')) or k in ('OPENAI_API_BASE', 'OPENAI_API_KEY'):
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


def check_drift(workspace: pathlib.Path) -> list[str]:
    """Read-only check for pre-hardening sibling security-tool containers."""
    warnings: list[str] = []
    any_running = False
    for p in plugins().values():
        rt = Runtime(workspace, p)
        info = _container_state(rt.name)
        if not info:
            continue
        running = bool((info.get('State') or {}).get('Running'))
        if running:
            any_running = True
            net_isolated, _has_sock = rt._boundary_posture(info)
            if not net_isolated:
                warnings.append(
                    f'{rt.name} is attached to bridge/host (bypassing {ROUTER_NAME}); '
                    f're-isolate with: gcage {p["id"]} start'
                )
        if p.get('ui'):
            ui_info = _container_state(rt.ui_name)
            if ui_info and (ui_info.get('State') or {}).get('Running'):
                cmd_joined = ' '.join((ui_info.get('Config') or {}).get('Cmd') or [])
                if 'range=' not in cmd_joined:
                    warnings.append(
                        f'{rt.ui_name} relay lacks bridge-gateway range= restriction; '
                        f'recreate with: gcage {p["id"]} start'
                    )
    if any_running:
        router_st = RouterManager(workspace).status()
        if not router_st.get('running'):
            warnings.append(
                f'{ROUTER_NAME} is not running while security-tool container(s) are up; '
                f'start with: python3 scripts/security-runtime.py router start'
            )
    return warnings


def main() -> int:
    raw_args = sys.argv[1:]
    if not raw_args:
        print('Usage: security-runtime.py <tool|router|check-drift> <action|args...>', file=sys.stderr)
        return 1
    tool = raw_args[0]
    workspace = ROOT
    for i, a in enumerate(raw_args):
        if a == '--workspace' and i + 1 < len(raw_args):
            workspace = pathlib.Path(raw_args[i + 1])
            break

    if tool == 'check-drift':
        if not shutil.which('docker'):
            return 0
        warnings = check_drift(workspace)
        for w in warnings:
            print(f'[security-tool] WARN: {w}', file=sys.stderr)
        return 1 if (warnings and '--strict' in raw_args) else 0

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

    def _emit_tools_list() -> int:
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
                'label': p.get('label', p['id']),
                'ui_url': rt.ui_url() if (p.get('ui') and running) else None,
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

    if tool == 'list':
        try:
            return _emit_tools_list()
        except Exception as exc:
            print('[security-tool] ' + str(exc), file=sys.stderr)
            return 1

    if tool not in registry:
        print(f'[security-tool] Unknown tool: {tool}', file=sys.stderr)
        return 1

    lifecycle = {'status', 'start', 'stop', 'restart', 'provision', 'dispose', 'version', 'list'}
    action = raw_args[1] if len(raw_args) > 1 else ''
    confirm = '--confirm' in raw_args

    runtime = Runtime(workspace, registry[tool])
    try:
        if action == 'list':
            return _emit_tools_list()
        if action == 'provision':
            if not confirm: raise ValueError('Provision requires --confirm')
            runtime.provision()
        elif action == 'dispose':
            if not confirm: raise ValueError('Dispose requires --confirm')
            runtime.command('dispose')
        elif action in ('status', 'start', 'stop', 'version'):
            runtime.command(action)
        elif action == 'restart' and registry[tool].get('ui'):
            # Dashboard + relay only: the operator container (and its router
            # attachment) stays up, so this takes seconds, not a 30s container stop.
            runtime.require_running()
            runtime.restart_dashboard(force=True)
            print(f'[security-tool] {registry[tool]["label"]} dashboard: {runtime.ui_url()}')
        elif action in ('url', 'ui') and registry[tool].get('ui'):
            print(runtime.ui_url())
        elif action == 'logs' and registry[tool].get('ui'):
            runtime.logs()
        elif action == 'doctor' and registry[tool].get('ui'):
            return 1 if runtime.doctor() else 0
        elif action == 'backup' and registry[tool].get('ui'):
            runtime.backup()
        elif action == 'restore' and registry[tool].get('ui'):
            runtime.restore(force='--force' in raw_args)
        elif action == 'home' and registry[tool].get('ui'):
            print(runtime.state_dir)
        elif action == 'add-project' and registry[tool].get('ui'):
            if len(raw_args) < 3:
                raise ValueError('Usage: add-project <directory>')
            runtime.add_project(raw_args[2])
        elif action == 'build-images' and registry[tool].get('engine'):
            runtime.build_images()
        elif action == 'preflight' and registry[tool].get('router_allow'):
            runtime.preflight()
        elif action == 'allow' and registry[tool].get('router_allow'):
            if len(raw_args) < 3:
                raise ValueError('Usage: allow <host> [host...]')
            added = runtime.router.allow_many([a for a in raw_args[2:] if not a.startswith('--')])
            print('[security-tool] Allowed: ' + (', '.join(added) or 'nothing new'))
        elif action == 'update' and registry[tool].get('release_repo'):
            runtime.update(confirm=confirm)
        else:
            # Any other subcommand or flag (scan, --help, view, auth, bare, etc.) passes to tool binary
            tool_args = raw_args[1:] if len(raw_args) > 1 else []
            if tool_args and tool_args[0] == 'scan' and not registry[tool].get('passthrough_scan'):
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
