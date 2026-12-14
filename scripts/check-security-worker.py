#!/usr/bin/env python3
"""Offline proposed-worker admission checks; not proof of runtime isolation."""
import argparse
import json
import pathlib
import sys


def violations(worker, network, approved_images):
    errors = []
    host = worker.get('HostConfig', {})
    config = worker.get('Config', {})
    if config.get('Image') not in approved_images or '@sha256:' not in config.get('Image', ''):
        errors.append('Image must be an explicitly approved digest')
    if host.get('Privileged'): errors.append('Privileged workers forbidden')
    if host.get('NetworkMode') != network: errors.append('Worker must use the admitted run network')
    for key in ('PidMode', 'IpcMode', 'UTSMode', 'UsernsMode'):
        if host.get(key) == 'host': errors.append(f'{key}=host forbidden')
    if host.get('Devices'): errors.append('Host devices forbidden')
    if host.get('Binds') or any(m.get('Type') == 'bind' for m in worker.get('Mounts', [])):
        errors.append('Host bind mounts require separate operator review; not admitted')
    caps = {str(c).upper().removeprefix('CAP_') for c in host.get('CapAdd') or []}
    if caps - {'NET_RAW', 'NET_BIND_SERVICE'}: errors.append('Unapproved capabilities')
    if 'ALL' not in {str(c).upper() for c in host.get('CapDrop') or []}:
        errors.append('Drop all capabilities before granting approved ones')
    options = host.get('SecurityOpt') or []
    if any('unconfined' in option for option in options): errors.append('Unconfined security profile forbidden')
    if not any(option in ('no-new-privileges', 'no-new-privileges:true') for option in options):
        errors.append('no-new-privileges required')
    if host.get('ExtraHosts'): errors.append('Host aliases forbidden')
    if host.get('PortBindings'): errors.append('Published worker ports forbidden')
    for key in ('Memory', 'NanoCpus', 'PidsLimit'):
        if not isinstance(host.get(key), int) or host[key] <= 0: errors.append(f'Positive {key} budget required')
    if set(worker.get('NetworkSettings', {}).get('Networks', {})) != {network}:
        errors.append('Exactly one admitted network attachment required')
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inspect_json', type=pathlib.Path)
    parser.add_argument('--network', required=True)
    parser.add_argument('--image', action='append', required=True)
    args = parser.parse_args()
    data = json.loads(args.inspect_json.read_text())
    workers = data if isinstance(data, list) else [data]
    errors = [f'worker {i}: {error}' for i, worker in enumerate(workers)
              for error in violations(worker, args.network, args.image)]
    print('\n'.join(errors) if errors else 'Shape admitted; live routing and firewall tests still required')
    return int(bool(errors))


if __name__ == '__main__': sys.exit(main())
