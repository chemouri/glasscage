"""Shared declarative profile registry and CLI. Preview never changes switches."""
import argparse
import json
import pathlib
import re


def load_profiles(workspace, tools, only=None):
    directory = pathlib.Path(workspace) / '.devcontainer/profiles'
    if not directory.is_dir():
        directory = pathlib.Path(__file__).resolve().parents[2] / '.devcontainer/profiles'
    raw = {}
    for file in sorted(directory.glob('*.json')):
        data = json.loads(file.read_text())
        name = file.stem
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', name):
            raise ValueError(f'Invalid profile name: {name}')
        raw[name] = data
    resolved = {}
    def resolve(name, stack=()):
        if name in resolved: return resolved[name]
        if name in stack: raise ValueError('Profile inheritance cycle: ' + name)
        if name not in raw: raise ValueError('Unknown parent profile: ' + name)
        data = raw[name]
        included = set(resolve(data['extends'], stack + (name,))['tools']) if data.get('extends') else set(tools) if data.get('include') == '*' else set()
        for key in ('include', 'exclude'):
            value = data.get(key, [])
            if value == '*' and key == 'include': continue
            if not isinstance(value, list) or any(t not in tools for t in value):
                raise ValueError(f'{name}: unknown tool or invalid {key}')
            if key == 'include': included.update(value)
            else: included.difference_update(value)
        result = {'id': name, 'label': data.get('label', name), 'summary': data.get('summary', ''),
                  'tools': sorted(included), 'off': set(tools) - included}
        resolved[name] = result
        return result
    return {name: resolve(name) for name in (only if only is not None else raw)}


def tool_names(workspace):
    source = pathlib.Path(workspace) / 'scripts/_tools.sh'
    match = re.search(r'^TOOL_NAMES=\(([^)]+)\)', source.read_text(), re.M)
    return match[1].split()


def _active_tools(workspace, tools):
    """Read active INSTALL_* switch values from tools.env + tools.local.env."""
    flags = {t: False for t in tools}
    for rel in ('.devcontainer/tools.env', '.devcontainer/tools.local.env'):
        path = pathlib.Path(workspace) / rel
        if not path.is_file():
            continue
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            m = re.match(r'^\s*INSTALL_([A-Z0-9_]+)\s*=\s*(\S+)', line)
            if not m:
                continue
            key = m.group(1).lower().replace('_', '-')
            key = {'deception': 'decepticon'}.get(key, key)
            if key in flags:
                flags[key] = m.group(2).strip().strip('"\'') == '1'
    return flags


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('workspace', type=pathlib.Path)
    parser.add_argument('action', nargs='?', default='show')
    parser.add_argument('name', nargs='?')
    parser.add_argument('--json', dest='as_json', action='store_true', help='Emit JSON output for show/list/view')
    args = parser.parse_args()
    name = args.name if args.action in ('view', 'apply') else args.action
    # Setup recommends lean before a first build. An unrelated profile's
    # configuration error must not prevent this minimal preset from loading.
    only = ('lean',) if name == 'lean' else None
    all_tools = tool_names(args.workspace)
    try:
        profiles = load_profiles(args.workspace, all_tools, only=only)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if args.action in ('show', 'list'):
        if args.as_json:
            flags = _active_tools(args.workspace, all_tools)
            enabled_set = {t for t, on in flags.items() if on}
            matched = [pid for pid, p in profiles.items() if set(p['tools']) == enabled_set]
            payload = {
                'workspace': str(args.workspace),
                'active_profile': matched[0] if len(matched) == 1 else 'custom',
                'tools': flags,
                'enabled_tools': sorted(enabled_set),
                'profiles': [
                    {
                        'id': p['id'],
                        'label': p['label'],
                        'summary': p['summary'],
                        'tool_count': len(p['tools']),
                        'tools': p['tools'],
                    }
                    for p in profiles.values()
                ],
            }
            print(json.dumps(payload, indent=2))
            return
        for p in profiles.values(): print(f"{p['id']}: {len(p['tools'])} tools — {p['summary']}")
        return
    if name not in profiles: parser.error('Unknown profile: ' + str(name))
    profile = profiles[name]
    if args.action == 'view':
        if args.as_json:
            print(json.dumps({
                'id': profile['id'],
                'label': profile['label'],
                'summary': profile['summary'],
                'included': profile['tools'],
                'excluded': sorted(profile['off']),
            }, indent=2))
            return
        print(profile['label'] + ': ' + profile['summary'])
        print('Included: ' + ', '.join(profile['tools']))
        print('Excluded: ' + ', '.join(sorted(profile['off'])))
        return
    path = args.workspace / '.devcontainer/tools.env'
    def rewrite(match):
        key = match[2].lower().replace('_', '-')
        key = {'deception': 'decepticon'}.get(key, key)
        return match[1] + ('1' if key in profile['tools'] else '0')
    source = path.read_text()
    source = re.sub(r'(^\s*INSTALL_([A-Z0-9_]+)\s*=\s*)\S+', rewrite, source, flags=re.M)
    path.write_text(source)
    print(f"Applied {name}. Rebuild to change the installed image. tools.local.env overrides remain in effect.")


if __name__ == '__main__': main()
