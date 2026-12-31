#!/usr/bin/env python3
"""Read-only readiness check for an enabled Glasscage sandbox."""
import json
import pathlib
import re
import shutil
import socket
import sys


def enabled_tools(path=pathlib.Path('/workspace/.devcontainer/tools.env')):
    values = {}
    for file in (path, path.with_name('tools.local.env')):
        if not file.exists():
            continue
        for line in file.read_text().splitlines():
            match = re.match(r'\s*INSTALL_([A-Z0-9_]+)\s*=\s*([^#\s]+)', line)
            if match:
                values[match[1].lower().replace('_', '-')] = match[2].lower() not in ('0', 'false', 'no', 'off')
    return values


def check():
    tools = enabled_tools()
    errors = []
    binaries = {'claude': 'claude', 'multica': 'multica', 'agy': 'agy', 'devin': 'devin',
                'kimi': 'kimi', 'grok': 'grok', 'kiro': 'kiro-cli', 'vibe': 'vibe',
                'cursor': 'cursor-agent', 'qoder-cli': 'qodercli', 'deception': 'decepticon',
                'strix': 'strix', 'openhack': 'openhack'}
    for tool, binary in binaries.items():
        if tools.get(tool, True) and not shutil.which(binary):
            errors.append(f'{tool}: missing {binary}')
    # Desktop stack is always present; gateways only when enabled.
    ports = {'display': 7900, 'cliproxy': 8317, 'omniroute': 20128,
             'aistudio2api': 2048, 'sentinel': 8090}
    for service, port in ports.items():
        if service != 'display' and not tools.get(service, True):
            continue
        hosts = ['127.0.0.1']
        if service == 'sentinel':
            for bind_path in ('/run/glasstap-ui.bind', '/run/glassgate-ui.bind'):
                bind_file = pathlib.Path(bind_path)
                if bind_file.is_file():
                    val = bind_file.read_text(encoding='utf-8', errors='replace').strip()
                    if val and val not in hosts:
                        hosts.insert(0, val)
                    break
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.connect(('1.1.1.1', 80))
                    ip = s.getsockname()[0]
                    if ip not in hosts:
                        hosts.append(ip)
            except OSError:
                pass
        ok = False
        for host in hosts:
            try:
                with socket.create_connection((host, port), timeout=1):
                    ok = True
                    break
            except OSError:
                pass
        if not ok:
            errors.append(f'{service}: port {port} not ready')
    for app, default in (('trae-ide', 9335), ('openwork', 9336), ('qoder-ide', 9337)):
        if not tools.get(app, True):
            continue
        # Respect deliberate autostart opt-outs, but verify installed payload.
        conf = pathlib.Path(f'/workspace/scripts/desktop-apps/{app}.conf').read_text()
        install = re.search(r'DESKTOP_INSTALL_DIR="([^"]+)"', conf)
        if not install or not pathlib.Path(install[1]).is_dir():
            errors.append(f'{app}: missing install directory')
            continue
        import os
        prefix = app.upper().replace('-', '_')
        if os.environ.get(prefix + '_AUTOSTART', '1') == '0' or pathlib.Path(f'/shared/logs/desktop-{app}.stopped').exists():
            continue
        port = int(os.environ.get(prefix + '_CDP_PORT', str(default)))
        try:
            import urllib.request
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/json/version', timeout=2) as response:
                if not json.load(response).get('Browser'):
                    errors.append(f'{app}: invalid CDP response')
        except Exception as exc:
            errors.append(f'{app}: CDP not ready ({exc})')
    return errors


if __name__ == '__main__':
    errors = check()
    print('Readiness: ' + ('; '.join(errors) if errors else 'ready'), flush=True)
    sys.exit(bool(errors))
