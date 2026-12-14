#!/usr/bin/env python3
"""Refresh OmniRoute's compiled Devin catalog without disabling validation.

Supports the original named catalog export and the anonymous webpack module
shape used by newer releases. Refuses ambiguous/unrecognizable module shapes.
"""
import argparse
import json
import pathlib
import re
import sys


def array_end(source, start):
    depth = 0
    quote = None
    escape = False
    for pos in range(start, len(source)):
        char = source[pos]
        if quote:
            if escape: escape = False
            elif char == '\\': escape = True
            elif char == quote: quote = None
            continue
        if char in ('"', "'", '`'): quote = char
        elif char == '[': depth += 1
        elif char == ']':
            depth -= 1
            if depth == 0: return pos + 1
    raise ValueError('Unterminated catalog array')


def catalog_span(source):
    original = '"DEVIN_MODEL_CATALOG",0,['
    if original in source:
        start = source.index(original) + len(original) - 1
        return start, array_end(source, start)
    # Identify by the model families and export, not a changing webpack ID.
    if '"swe-1-7"' not in source or '"claude-fable-5-1"' not in source:
        return None
    modules = list(re.finditer(r'\d+:\(([a-z]),([a-z]),([a-z])\)=>\{', source))
    for index, match in enumerate(modules):
        end = modules[index + 1].start() if index + 1 < len(modules) else len(source)
        chunk = source[match.end():end]
        export = re.search(r'\.d\([^,]+,\{h:\(\)=>([a-z])\}\)', chunk)
        if not export: continue
        array = re.search(r'\blet ' + re.escape(export[1]) + r'=\[', chunk)
        if not array: continue
        start = match.end() + array.end() - 1
        finish = array_end(source, start)
        if '"swe-1-7"' in source[start:finish] and '"claude-fable-5-1"' in source[start:finish]:
            return start, finish
    # Already patched: stable marker; versioned to avoid guessing unrelated arrays.
    return None


MARKER = '/*gcage-devin-catalog-v2*/'


def find_span(source):
    if MARKER in source:
        start = source.index(MARKER) + len(MARKER)
        return start, array_end(source, start)
    return catalog_span(source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=pathlib.Path)
    parser.add_argument('action', choices=('files', 'count', 'sha', 'apply'))
    args = parser.parse_args()
    found = []
    for file in sorted(args.directory.rglob('*.js')):
        if not file.is_file(): continue
        source = file.read_text()
        span = find_span(source)
        if span: found.append((file, source, span))
    if args.action == 'files':
        print('\n'.join(str(f[0]) for f in found)); return
    if not found: raise ValueError('No recognizable Devin catalog; leave bundle untouched')
    if args.action == 'count':
        _, source, (start, end) = found[0]
        print(len(re.findall(r'(?:\bid:|"id"\s*:)', source[start:end]))); return
    if args.action == 'sha':
        import hashlib
        print(hashlib.sha256(''.join(s[a:b] for _, s, (a, b) in found).encode()).hexdigest()); return
    body = sys.stdin.read()
    # Input is generated JSON, never arbitrary JavaScript.
    models = json.loads(body)
    if not isinstance(models, list) or len(models) < 50 or any(not isinstance(m.get('id'), str) for m in models):
        raise ValueError('Invalid or implausibly small model catalog')
    replacement = json.dumps(models, separators=(',', ':'))
    for file, source, (start, end) in found:
        prefix = '' if source[max(0, start-len(MARKER)):start] == MARKER else MARKER
        updated = source[:start] + prefix + replacement + source[end:]
        # Preserve file mode. Temp replacement avoids partial writes on failure.
        import tempfile, os
        fd, temp = tempfile.mkstemp(dir=file.parent, prefix='.gcage-catalog-')
        try:
            with os.fdopen(fd, 'w') as output: output.write(updated)
            os.chmod(temp, file.stat().st_mode & 0o777)
            os.replace(temp, file)
        finally:
            if os.path.exists(temp): os.unlink(temp)
    print(len(found))


if __name__ == '__main__': main()
