import importlib.util
import json
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('security_runtime', ROOT / 'scripts/security-runtime.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class SecurityRuntimeTests(unittest.TestCase):
    def test_plugins_are_pinned(self):
        reg = module.plugins()
        self.assertIn('strix', reg)
        self.assertIn('decepticon', reg)
        self.assertEqual(reg['strix']['version'], '1.8.1')
        self.assertEqual(reg['decepticon']['version'], '2.2.2')
        self.assertEqual(len(reg['strix']['architectures']['x86_64']['sha256']), 64)
        self.assertEqual(len(reg['decepticon']['architectures']['x86_64']['sha256']), 64)

    def test_ownership_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = module.Runtime(pathlib.Path(tmp), module.plugins()['strix'])
            data = {'Config': {'Labels': {'gcage.security-owner': runtime.owner}}, 'State': {'Running': True}}
            with patch.object(module, '_container_state', return_value=data):
                self.assertTrue(runtime.inspect()['State']['Running'])
            data['Config']['Labels']['gcage.security-owner'] = 'other-session'
            with patch.object(module, '_container_state', return_value=data):
                with self.assertRaises(RuntimeError):
                    runtime.inspect()

    def test_router_allow_rejects_shell_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            rm = module.RouterManager(pathlib.Path(tmp))
            with self.assertRaises(ValueError):
                rm.command('allow', ['example.com; rm -rf /'])

    def test_decepticon_env_seeds_launcher_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = module.Runtime(pathlib.Path(tmp), module.plugins()['decepticon'])
            calls = []

            def fake_run(args, **kwargs):
                calls.append(args)

            saved = {k: os.environ.pop(k) for k in
                     ('OPENAI_API_BASE', 'LLM_API_KEY', 'OPENAI_API_KEY') if k in os.environ}
            try:
                with patch.object(module, '_detect_omniroute',
                                  return_value=('http://172.17.0.9:20128/v1', 'sk-test-key')):
                    with patch.object(module, '_run', side_effect=fake_run):
                        runtime._ensure_decepticon_env()
            finally:
                os.environ.update(saved)
            self.assertEqual(len(calls), 1)
            argv = calls[0]
            self.assertEqual(argv[:4], ['docker', 'exec', '-u', 'securitytool'])
            self.assertIn(runtime.name, argv)
            home = runtime.root / '.decepticon'
            seed = next(a for a in argv if a.startswith('SEED='))[len('SEED='):]
            self.assertIn('CUSTOM_OPENAI_API_BASE=http://172.17.0.9:20128/v1', seed)
            self.assertIn('CUSTOM_OPENAI_API_KEY=sk-test-key', seed)
            self.assertIn(f'DECEPTICON_HOME={home}\n', seed)
            self.assertIn('AUTO_UPDATE=false', seed)
            self.assertIn('DO_NOT_TRACK=1', seed)
            # Credentials must come from the CLI/detection, never hardcoded.
            self.assertFalse(any('sk-5705f33039d74c21' in a for a in argv))
            # Fresh installs get random stack credentials so the legacy
            # credential migration and the default-credential guard never
            # see the compose fallbacks.
            seed_map = dict(line.split('=', 1) for line in seed.strip().split('\n') if '=' in line)
            self.assertTrue(seed_map['LITELLM_MASTER_KEY'].startswith('sk-'))
            self.assertNotEqual(seed_map['LITELLM_MASTER_KEY'], 'sk-decepticon-master')
            self.assertNotEqual(seed_map['LITELLM_SALT_KEY'], 'sk-decepticon-salt-change-me')
            self.assertNotEqual(seed_map['NEO4J_PASSWORD'], 'decepticon-graph')
            self.assertNotEqual(seed_map['POSTGRES_PASSWORD'], 'decepticon')
            self.assertEqual(next(a for a in argv if a.startswith('H='))[len('H='):], str(home))
            self.assertEqual(next(a for a in argv if a.startswith('BASE='))[len('BASE='):],
                             'http://172.17.0.9:20128/v1')
            script = argv[-1]
            self.assertIn('"$H/.env"', script)
            self.assertIn('chmod 0600 "$H/.env"', script)
            self.assertIn('[ -n "$SEED" ]', script)
            # The refresh branch must only touch auto-seeded 172.17.x gateways.
            self.assertIn("'^CUSTOM_OPENAI_API_BASE=http://172[.]17[.]'", script)
            # Operator prompts stay suppressed on an existing .env: keys are
            # filled only when absent, and the star-prompt sentinel is touched.
            self.assertIn('"AUTO_UPDATE=false" "DO_NOT_TRACK=1"', script)
            self.assertIn('grep -q "^$k=" "$H/.env" ||', script)
            self.assertIn('touch "$H/.starred"', script)

    def test_gateway_credentials_env_overrides_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = pathlib.Path(tmp)
            saved = {k: os.environ.pop(k) for k in
                     ('OPENAI_API_BASE', 'LLM_API_KEY', 'OPENAI_API_KEY') if k in os.environ}
            try:
                os.environ['OPENAI_API_BASE'] = 'http://10.9.9.9:1/v1'
                os.environ['LLM_API_KEY'] = 'sk-from-env'
                base, key = module._gateway_credentials(workspace)
                self.assertEqual((base, key), ('http://10.9.9.9:1/v1', 'sk-from-env'))

                os.environ.pop('LLM_API_KEY')
                with patch.object(module, '_detect_omniroute',
                                  return_value=('http://172.17.0.9:20128/v1', 'sk-detected')):
                    base, key = module._gateway_credentials(workspace)
                self.assertEqual((base, key), ('http://10.9.9.9:1/v1', 'sk-detected'))

                os.environ.pop('OPENAI_API_BASE')
                with patch.object(module, '_detect_omniroute', return_value=(None, None)):
                    self.assertEqual(module._gateway_credentials(workspace), (None, None))
            finally:
                os.environ.update(saved)
                for k in ('OPENAI_API_BASE', 'LLM_API_KEY', 'OPENAI_API_KEY'):
                    if k not in saved:
                        os.environ.pop(k, None)

    def test_decepticon_env_seed_skipped_without_credentials(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = module.Runtime(pathlib.Path(tmp), module.plugins()['decepticon'])
            calls = []

            def fake_run(args, **kwargs):
                calls.append(args)

            saved = {k: os.environ.pop(k) for k in
                     ('OPENAI_API_BASE', 'LLM_API_KEY', 'OPENAI_API_KEY') if k in os.environ}
            try:
                with patch.object(module, '_detect_omniroute', return_value=(None, None)):
                    with patch.object(module, '_run', side_effect=fake_run):
                        runtime._ensure_decepticon_env()
            finally:
                os.environ.update(saved)
            self.assertEqual(len(calls), 1)
            argv = calls[0]
            self.assertEqual(next(a for a in argv if a.startswith('SEED=')), 'SEED=')
            script = argv[-1]
            self.assertIn('[ ! -f "$H/.env" ] && [ -n "$SEED" ]', script)

    def test_decepticon_loopback_forwards_cover_launcher_probes(self):
        self.assertEqual(module.Runtime.DECEPTICON_LOOPBACK_FORWARDS,
                         {'7474': 'neo4j:7474', '2024': 'langgraph:2024'})

    def test_provision_disconnects_default_bridge_and_sets_router_route(self):
        source = (ROOT / 'scripts/security-runtime.py').read_text()
        self.assertIn("'docker', 'network', 'disconnect', 'bridge'", source)
        self.assertIn("ip route replace default via {ROUTER_IP}", source)
        self.assertIn("HTTP_PROXY=http://{ROUTER_IP}:8080", source)

    def test_status_never_claims_scan_ready_with_bridge_or_host_dockersock(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = module.Runtime(pathlib.Path(tmp), module.plugins()['strix'])
            fake_info = {
                'Config': {'Labels': {'gcage.security-owner': runtime.owner}},
                'State': {'Running': True},
                'Mounts': [{'Source': '/var/run/docker.sock', 'Destination': '/var/run/docker.sock'}],
                'NetworkSettings': {'Networks': {'bridge': {}, 'gcage-sec-net': {}}},
            }
            fake_router = {
                'running': True, 'healthy': True, 'firewall_active': True,
                'ui_url': 'http://127.0.0.1:8092/',
            }
            import io
            from contextlib import redirect_stdout
            buf = io.StringIO()
            with patch.object(module, '_container_state', return_value=fake_info):
                with patch.object(runtime.router, 'status', return_value=fake_router):
                    with redirect_stdout(buf):
                        runtime.command('status')
            payload = json.loads(buf.getvalue())
            self.assertFalse(payload['scan_ready'])
            self.assertTrue(payload['host_docker_socket'])
            self.assertFalse(payload['network_isolated'])

    def test_provision_cleans_up_container_on_failure_before_isolation(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            runtime = module.Runtime(pathlib.Path(tmp), module.plugins()['strix'])
            calls = []
            # Seed a fake cached artifact matching the pinned sha256? Easier: patch tarfile/hashlib.
            art = runtime.plugin['architectures']['x86_64']
            archive = runtime.root / art['artifact']
            archive.write_bytes(b'fake')
            binary = runtime.root / 'payload'
            binary.write_bytes(b'\x7fELFrest')

            def fake_run(args, **kwargs):
                calls.append(list(args))
                if args[:2] == ['docker', 'exec']:
                    raise subprocess.CalledProcessError(1, args)
                return ''

            import io
            class FakeMember:
                def isfile(self):
                    return True
            class FakeTar:
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def getmember(self, name): return FakeMember()
                def extractfile(self, m): return io.BytesIO(b'\x7fELFbinary')

            class FakeDigest:
                def hexdigest(self): return art['sha256']

            with patch.object(module, '_container_state', return_value=None), \
                 patch.object(module.platform, 'machine', return_value='x86_64'), \
                 patch.object(module.hashlib, 'sha256', return_value=FakeDigest()), \
                 patch.object(module.tarfile, 'open', return_value=FakeTar()), \
                 patch.object(runtime.router, 'ensure'), \
                 patch.object(module, '_run', side_effect=fake_run):
                with self.assertRaises(subprocess.CalledProcessError):
                    runtime.provision()
            self.assertIn(['docker', 'rm', '-f', runtime.name], calls)

    def test_check_drift_flags_unisolated_containers_missing_range_and_stopped_router(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            states = {
                'gcage-sec-strix': {
                    'State': {'Running': True},
                    'NetworkSettings': {'Networks': {'bridge': {}, 'gcage-sec-net': {}}},
                    'Mounts': [],
                },
                'gcage-sec-openhack': {
                    'State': {'Running': True},
                    'NetworkSettings': {'Networks': {'gcage-sec-net': {}}},
                    'Mounts': [],
                },
                'gcage-sec-openhack-ui': {
                    'State': {'Running': True},
                    'Config': {'Cmd': ['bash', '-c', 'exec socat TCP-LISTEN:55903,fork,reuseaddr TCP:gcage-sec-openhack:55903']},
                },
            }
            with patch.object(module, '_container_state', side_effect=lambda n: states.get(n)), \
                 patch.object(module.RouterManager, 'status', return_value={'running': False}):
                warnings = module.check_drift(ws)
            joined = '\n'.join(warnings)
            self.assertIn('gcage-sec-strix', joined)
            self.assertIn('gcage-sec-openhack-ui', joined)
            self.assertIn('gcage-sec-router', joined)
            self.assertNotIn('gcage-sec-openhack is attached', joined)

            # Clean state -> zero warnings.
            clean_states = {
                'gcage-sec-openhack': {
                    'State': {'Running': True},
                    'NetworkSettings': {'Networks': {'gcage-sec-net': {}}},
                    'Mounts': [],
                },
                'gcage-sec-openhack-ui': {
                    'State': {'Running': True},
                    'Config': {'Cmd': ['bash', '-c', 'exec socat TCP-LISTEN:55903,fork,reuseaddr,range=${GW}/32 TCP:gcage-sec-openhack:55903']},
                },
            }
            with patch.object(module, '_container_state', side_effect=lambda n: clean_states.get(n)), \
                 patch.object(module.RouterManager, 'status', return_value={'running': True}):
                self.assertEqual(module.check_drift(ws), [])


class OpenHackPluginTests(unittest.TestCase):
    def test_openhack_pin_matches_release_layout(self):
        plugin = module.plugins()['openhack']
        self.assertEqual(plugin['version'], '2.1.1')
        for arch, suffix in (('x86_64', 'x64'), ('aarch64', 'arm64')):
            art = plugin['architectures'][arch]
            self.assertEqual(art['artifact'], f'openhack-2.1.1-linux-{suffix}.tar.gz')
            self.assertEqual(art['member'], f'openhack-2.1.1-linux-{suffix}/openhack')
            self.assertRegex(art['sha256'], r'^[0-9a-f]{64}$')
        self.assertIn('2.1.1', plugin['release_base'])
        self.assertTrue(plugin['passthrough_scan'])
        self.assertEqual(plugin['env']['OPENHACK_TELEMETRY'], 'off')
        self.assertEqual(plugin['env']['OPENHACK_NO_UPDATE_CHECK'], '1')

    def test_free_port_is_probed_not_hardcoded(self):
        ports = {module._free_port() for _ in range(5)}
        self.assertTrue(all(p >= 1024 for p in ports))
        self.assertNotIn(6969, ports)

    def test_ui_port_is_persisted_and_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = module.Runtime(pathlib.Path(tmp), module.plugins()['openhack'])
            with patch.object(module, '_container_state', return_value=None):
                first = runtime.ui_port()
                self.assertEqual(runtime.ui_port(), first)
                self.assertEqual(runtime.ui_url(), f'http://127.0.0.1:{first}/')
            self.assertEqual(int((runtime.root / 'ui.port').read_text()), first)

    def test_ui_port_reprobed_when_saved_port_is_taken(self):
        import socket
        with tempfile.TemporaryDirectory() as tmp:
            runtime = module.Runtime(pathlib.Path(tmp), module.plugins()['openhack'])
            with socket.socket() as busy:
                busy.bind(('127.0.0.1', 0))
                busy.listen(1)
                taken = busy.getsockname()[1]
                (runtime.root / 'ui.port').write_text(f'{taken}\n')
                with patch.object(module, '_container_state', return_value=None):
                    self.assertNotEqual(runtime.ui_port(), taken)

    def test_published_port_is_loopback_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = module.Runtime(pathlib.Path(tmp), module.plugins()['openhack'])
            calls = []
            with patch.object(module, '_container_state', return_value=None):
                with patch.object(module, '_run', side_effect=lambda a, **k: calls.append(a) or ''):
                    runtime._ensure_ui_sidecar(41234)
            run = next(c for c in calls if c[:3] == ['docker', 'run', '-d'])
            self.assertIn('127.0.0.1:41234:41234', run)
            self.assertFalse(any(a.startswith('0.0.0.0') for a in run))
            cmd_text = run[-1]
            self.assertIn('range=${GW}/32', cmd_text)
            self.assertIn('/proc/net/route', cmd_text)

    def test_docker_shim_routes_unnetworked_runs_and_leaves_named_networks(self):
        shim = module.DOCKER_SHIM
        self.assertIn('--network "$NET" --dns "$ROUTER"', shim)
        self.assertIn('if has_net "$@"; then exec "$REAL" run "$@"; fi', shim)
        self.assertIn('if has_net "$@"; then exec "$REAL" create "$@"; fi', shim)
        self.assertIn(module.HELPER_IMAGE, shim)
        self.assertIn(module.ROUTER_IP, shim)
        self.assertIn('/usr/local/bin/docker.real', shim)
        self.assertIn('/usr/bin/docker', shim)

    def test_openhack_is_vendored_with_preflight_hosts(self):
        plugin = module.plugins()['openhack']
        self.assertEqual(plugin['update']['policy'], 'vendored')
        for host in ('github.com', 'ghcr.io', 'registry-1.docker.io', 'api.openai.com'):
            self.assertIn(host, plugin['router_allow'])

    def test_engine_patches_match_pin_and_anchors_are_unique(self):
        plugin = module.plugins()['openhack']
        spec = json.loads((module.ROOT / plugin['engine']['patches']).read_text())
        self.assertEqual(spec['engine_version'], plugin['version'])
        self.assertEqual({e['file'] for e in spec['edits']}, {'docker/runner.Dockerfile', 'docker/agent.Dockerfile'})
        self.assertTrue(all(e['where'] in ('before', 'after') and e['anchor'].endswith('\n') for e in spec['edits']))

    def test_image_tag_is_content_hash_of_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = module.Runtime(pathlib.Path(tmp), module.plugins()['openhack'])
            root = pathlib.Path(tmp) / 'eng'
            (root / 'docker').mkdir(parents=True)
            (root / 'docker/agent.Dockerfile').write_text('FROM x\n')
            first = runtime.image_tag(root, ('docker/agent.Dockerfile',))
            self.assertRegex(first, r'^[0-9a-f]{12}$')
            (root / 'docker/agent.Dockerfile').write_text('FROM y\n')
            self.assertNotEqual(first, runtime.image_tag(root, ('docker/agent.Dockerfile',)))

    def test_allow_many_adds_once_and_rejects_bad_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            rm = module.RouterManager(pathlib.Path(tmp))
            with patch.object(module, '_container_state', return_value=None):
                self.assertEqual(rm.allow_many(['a.example', 'b.example']), ['a.example', 'b.example'])
                self.assertEqual(rm.allow_many(['a.example']), [])
                with self.assertRaises(ValueError):
                    rm.allow_many(['x; rm -rf /'])

    def test_update_refuses_without_confirm_and_keeps_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugin = dict(module.plugins()['openhack'])
            runtime = module.Runtime(pathlib.Path(tmp), plugin)
            before = runtime.plugin_file().read_text()
            with patch.object(runtime, 'latest_release', return_value={'tag': 'v9.9.9', 'version': '9.9.9'}):
                runtime.update(confirm=False)
            self.assertEqual(runtime.plugin_file().read_text(), before)

    def test_ensure_pentest_docker_no_world_writable_dir_and_cleans_up(self):
        import stat
        import subprocess
        source = (ROOT / 'scripts/security-runtime.py').read_text(encoding='utf-8')
        self.assertNotIn('0o777', source)

        with tempfile.TemporaryDirectory() as tmp:
            runtime = module.Runtime(pathlib.Path(tmp), module.plugins()['openhack'])
            calls = []
            observed_modes = []

            def fake_subproc_run(args, **kwargs):
                class Res:
                    returncode = 1 if args[:4] == ['docker', 'exec', runtime.name, 'docker'] else 0
                return Res()

            def fake_run(args, **kwargs):
                calls.append(list(args))
                if args[:2] == ['docker', 'cp'] and ':/out/.' in args[2]:
                    dest = pathlib.Path(args[3])
                    observed_modes.append(stat.S_IMODE(os.stat(dest).st_mode))
                    (dest / 'docker-buildx_0.30.1-0ubuntu1_amd64.deb').write_bytes(b'fake-deb')
                return ''

            with patch.object(module.subprocess, 'run', side_effect=fake_subproc_run):
                with patch.object(module, '_run', side_effect=fake_run):
                    runtime._ensure_pentest_docker()

            dl_run = next(c for c in calls if c[:2] == ['docker', 'run'])
            self.assertNotIn('-v', dl_run)
            self.assertNotIn('--rm', dl_run)
            name_idx = dl_run.index('--name')
            dl_name = dl_run[name_idx + 1]
            self.assertTrue(dl_name.startswith('gcage-sec-dl-'))
            self.assertEqual(observed_modes, [0o700])
            self.assertIn(['docker', 'rm', '-f', dl_name], calls)
            self.assertTrue(any(
                c[:2] == ['docker', 'cp'] and c[3] == f'{runtime.name}:/tmp/docker-buildx.deb'
                for c in calls
            ))
            self.assertTrue(any(
                c[:4] == ['docker', 'exec', '-u', '0'] and 'dpkg -i /tmp/docker-buildx.deb' in c[-1]
                for c in calls
            ))

    def test_ensure_pentest_docker_cleans_up_on_download_and_copy_failures(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            runtime = module.Runtime(pathlib.Path(tmp), module.plugins()['openhack'])

            def fake_subproc_run(args, **kwargs):
                class Res:
                    returncode = 1 if args[:4] == ['docker', 'exec', runtime.name, 'docker'] else 0
                return Res()

            # Case 1: docker run fails -> downloader container still removed
            calls = []
            def fail_on_download(args, **kwargs):
                calls.append(list(args))
                if args[:2] == ['docker', 'run']:
                    raise subprocess.CalledProcessError(1, args)
                return ''

            with patch.object(module.subprocess, 'run', side_effect=fake_subproc_run):
                with patch.object(module, '_run', side_effect=fail_on_download):
                    with self.assertRaises(subprocess.CalledProcessError):
                        runtime._ensure_pentest_docker()
            dl_name = calls[0][calls[0].index('--name') + 1]
            self.assertIn(['docker', 'rm', '-f', dl_name], calls)

            # Case 2: docker cp from downloader fails -> downloader container still removed
            calls.clear()
            def fail_on_copy(args, **kwargs):
                calls.append(list(args))
                if args[:2] == ['docker', 'cp']:
                    raise subprocess.CalledProcessError(1, args)
                return ''

            with patch.object(module.subprocess, 'run', side_effect=fake_subproc_run):
                with patch.object(module, '_run', side_effect=fail_on_copy):
                    with self.assertRaises(subprocess.CalledProcessError):
                        runtime._ensure_pentest_docker()
            dl_name = calls[0][calls[0].index('--name') + 1]
            self.assertIn(['docker', 'rm', '-f', dl_name], calls)

            # Case 3: symlink or extra/unexpected artifact rejected before copy/dpkg
            for label, populate in (
                ('symlink', lambda d: os.symlink('/etc/passwd', d / 'docker-buildx_1_amd64.deb')),
                ('directory', lambda d: (d / 'docker-buildx_1_amd64.deb').mkdir()),
                ('multiple', lambda d: (
                    (d / 'docker-buildx_1_amd64.deb').write_bytes(b'a'),
                    (d / 'extra.deb').write_bytes(b'b'),
                )),
                ('wrong_name', lambda d: (d / 'malicious.deb').write_bytes(b'a')),
                ('empty', lambda d: None),
            ):
                with self.subTest(case=label):
                    calls.clear()
                    def populate_copy(args, **kwargs):
                        calls.append(list(args))
                        if args[:2] == ['docker', 'cp'] and ':/out/.' in args[2]:
                            populate(pathlib.Path(args[3]))
                        return ''
                    with patch.object(module.subprocess, 'run', side_effect=fake_subproc_run):
                        with patch.object(module, '_run', side_effect=populate_copy):
                            with self.assertRaises(RuntimeError):
                                runtime._ensure_pentest_docker()
                    dl_name = calls[0][calls[0].index('--name') + 1]
                    self.assertIn(['docker', 'rm', '-f', dl_name], calls)
                    self.assertFalse(any(
                        'dpkg -i' in ' '.join(c) for c in calls
                    ))

    def test_list_subcommand_returns_json(self):
        import io
        fake_router = {
            'running': True,
            'healthy': True,
            'firewall_active': True,
            'container': 'gcage-sec-router',
        }
        buf = io.StringIO()
        with (
            patch.object(module.RouterManager, 'status', return_value=fake_router),
            patch.object(module, '_container_state', return_value=None),
            patch.object(module.sys, 'argv', ['security-runtime.py', 'list', '--workspace', str(ROOT)]),
            patch('sys.stdout', buf),
        ):
            rc = module.main()
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload['router'], fake_router)
        ids = {t['id'] for t in payload['tools']}
        self.assertTrue({'decepticon', 'openhack', 'strix'}.issubset(ids))
