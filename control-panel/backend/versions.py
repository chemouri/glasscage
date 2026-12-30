"""Bounded, read-only version discovery. Never execute desktop binaries."""
import concurrent.futures
import json
import re
import subprocess
import urllib.request

# Only reviewed, public release endpoints; no user-controlled URLs or tokens.
UI_UPDATE_TOOLS = frozenset({'claude', 'cliproxy', 'omniroute', 'aistudio2api', 'gflow', 'kimi', 'grok', 'kiro', 'vibe', 'cursor', 'qoder-cli', 'strix', 'decepticon', 'rea', 'trae-ide', 'openwork', 'qoder-ide'})
PINNED_UPDATE_TOOLS = frozenset({'trae-ide', 'openwork', 'qoder-ide', 'qoder-cli'})

RELEASES = {
    'gcage': ('github', 'chemouri/glasscage'),
    'cliproxy': ('github', 'router-for-me/CLIProxyAPI'),
    'openwork': ('github', 'different-ai/openwork'),
    'claude': ('npm', '@anthropic-ai/claude-code'),
    'omniroute': ('npm', 'omniroute'),
    'rea': ('npm', 'rea-agents'),
    'qoder-cli': ('qoder', ''),
    'gflow': ('pypi', 'gflow-cli'),
}


def release(tool):
    kind, name = RELEASES[tool]
    if kind == 'github':
        url = f'https://api.github.com/repos/{name}/releases/latest'
    elif kind == 'npm':
        url = 'https://registry.npmjs.org/' + name.replace('/', '%2f') + '/latest'
    elif kind == 'pypi':
        url = f'https://pypi.org/pypi/{name}/json'
    else:
        url = 'https://qoder-ide.oss-accelerate.aliyuncs.com/qodercli/channels/manifest.json'
    req = urllib.request.Request(url, headers={'User-Agent': 'Glasscage-version-check', 'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=4) as response:
            data = json.loads(response.read(1024 * 1024))
        info = data.get('info') if isinstance(data.get('info'), dict) else {}
        version = data.get('tag_name') or data.get('version') or data.get('latest') or info.get('version')
        return {'latest': version, 'status': 'checked'}
    except Exception:
        return {'latest': None, 'status': 'unavailable'}


def check_releases():
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(RELEASES))) as pool:
        results = list(pool.map(release, RELEASES))
        return {name: results[idx] for idx, name in enumerate(RELEASES)}


def newer(current, latest):
    def parts(value):
        match = re.fullmatch(r'v?(\d+(?:\.\d+){1,3})(?:\+[^\s]+)?', value or '')
        return tuple(map(int, match[1].split('.'))) if match else None
    a, b = parts(current), parts(latest)
    if a is None or b is None:
        return False
    size = max(len(a), len(b))
    return b + (0,) * (size - len(b)) > a + (0,) * (size - len(a))


def panel_version(root):
    try:
        version = json.loads((root / 'metadata.json').read_text()).get('version', 'unknown')
    except Exception:
        version = 'unknown'
    try:
        commit = subprocess.check_output(['git', '-C', str(root), 'rev-parse', '--short', 'HEAD'], text=True, timeout=2).strip()
    except Exception:
        commit = 'unknown'
    import hashlib
    fingerprint = hashlib.sha256()
    for file in (root / 'control-panel/devc_panel.py', root / 'control-panel/backend/collectors.py', root / 'control-panel/backend/versions.py'):
        if file.is_file():
            fingerprint.update(file.read_bytes())
    return {'version': version, 'commit': commit, 'source': str(root), 'build_id': fingerprint.hexdigest()[:10]}


# Runs inside the container once, with one-second deadlines per CLI probe.
# File metadata is preferred for desktop apps (never run --version on Electron).
PROBE = r'''
import json,pathlib,re,subprocess,concurrent.futures
commands={'claude':['claude','--version'],'multica':['multica','--version'],'agy':['agy','--version'],'devin':['devin','--version'],'kimi':['kimi','--version'],'grok':['grok','--version'],'kiro':['kiro-cli','--version'],'vibe':['vibe','--version'],'cursor':['cursor-agent','--version'],'qoder-cli':['qodercli','--version'],'strix':['strix','--version'],'decepticon':['decepticon','--version'],'rea':['rea','--version'],'sentinel':['glassgate','--no-banner','version']}
def probe(item):
 name,cmd=item
 try:
  result=subprocess.run(cmd,text=True,capture_output=True,timeout=1)
  match=re.search(r'\b\d+\.\d+(?:\.\d+)?(?:\+[a-z0-9]+)?',result.stdout)
  return name,match[0] if result.returncode==0 and match else None
 except Exception:return name,None
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: out=dict(pool.map(probe,commands.items()))
for name,path,key in [('qoder-ide','/opt/qoder-ide/resources/app/package.json','version'),('trae-ide','/opt/trae-ide/resources/app/product.json','tronBuildVersion'),('openwork','/opt/openwork/resources/sidecars/versions.json','openwork-server')]:
 try:
  data=json.loads(pathlib.Path(path).read_text());v=data.get(key);out[name]=v.get('version') if isinstance(v,dict) else v
 except Exception:out[name]=None
for name,patterns in [('omniroute',['/opt/npm-global/lib/node_modules/omniroute/package.json','/opt/omniroute/**/omniroute/package.json']),('rea',['/opt/npm-global/lib/node_modules/rea-agents/package.json']),('cliproxy',['/opt/cliproxy/**/VERSION'])]:
 val=None
 for pattern in patterns:
  try:
   files=list(pathlib.Path('/').glob(pattern.lstrip('/')))
   if files:
    p=files[0];val=json.loads(p.read_text()).get('version') if p.suffix=='.json' else p.read_text().strip()
    if val:break
  except Exception:pass
 if val or name not in out:out[name]=val
if not out.get('cliproxy'):
 try:
  r=subprocess.run(['cli-proxy-api','--version'],text=True,capture_output=True,timeout=1)
  m=re.search(r'Version:\s*v?(\d+\.\d+(?:\.\d+)?)',r.stdout+'\n'+r.stderr,re.I)
  if m:out['cliproxy']=m.group(1)
 except Exception:pass
try:
 files=list(pathlib.Path('/opt/gflow/lib').glob('python*/site-packages/gflow_cli-*.dist-info/METADATA'))
 if files:
  m=re.search(r'^Version:\s*(\S+)',files[0].read_text(),re.M)
  if m:out['gflow']=m.group(1)
except Exception:pass
if not out.get('gflow'):
 try:
  r=subprocess.run(['gflow','--version'],text=True,capture_output=True,timeout=2)
  m=re.search(r'\b\d+\.\d+(?:\.\d+)?',r.stdout+'\n'+r.stderr)
  if m:out['gflow']=m.group(0)
 except Exception:pass
print(json.dumps(out))
'''


def installed_versions(container):
    if not container:
        return {}
    try:
        result = subprocess.run(['docker', 'exec', '-u', 'vscode', container, 'python3', '-c', PROBE],
                                text=True, capture_output=True, timeout=6, check=True)
        return json.loads(result.stdout)
    except Exception:
        return {}
