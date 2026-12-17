"""Shared declarative profile registry and CLI. Preview never changes switches."""
import argparse
import json
import pathlib
import re
import sys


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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('workspace', type=pathlib.Path)
    parser.add_argument('action', nargs='?', default='show')
    parser.add_argument('name', nargs='?')
    args = parser.parse_args()
    name = args.name if args.action in ('view', 'apply') else args.action
    # Setup recommends lean before a first build. An unrelated profile's
    # configuration error must not prevent this minimal preset from loading.
    only = ('lean',) if name == 'lean' else None
    try:
        profiles = load_profiles(args.workspace, tool_names(args.workspace), only=only)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if args.action in ('show', 'list'):
        for p in profiles.values(): print(f"{p['id']}: {len(p['tools'])} tools — {p['summary']}")
        return
    if name not in profiles: parser.error('Unknown profile: ' + str(name))
    profile = profiles[name]
    if args.action == 'view':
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
