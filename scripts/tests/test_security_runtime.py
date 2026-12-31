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
                    def populate_copy(args, _populate=populate, **kwargs):
                        calls.append(list(args))
                        if args[:2] == ['docker', 'cp'] and ':/out/.' in args[2]:
                            _populate(pathlib.Path(args[3]))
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

    def test_docker_shim_fails_fast_when_helper_missing_and_entrypoint_guards_route(self):
        shim = module.DOCKER_SHIM
        self.assertIn('ensure_helper || exit 1', shim)
        self.assertIn('if ! route "$cid"; then', shim)
        self.assertIn('"$REAL" rm -f "$cid"', shim)
        self.assertIn('gcage openhack start', shim)

        patches = json.loads((ROOT / 'scripts/security-tools/openhack/engine-patches.json').read_text())
        ep_edit = next(e for e in patches['edits'] if 'ENTRYPOINT' in e['anchor'])
        self.assertIn('no default route via gcage-sec-router', ep_edit['text'])
        self.assertIn('exit 1', ep_edit['text'])

    def test_openhack_readiness_and_drift_surface_missing_helper_and_stale_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            rt = module.Runtime(ws, module.plugins()['openhack'])
            # Missing helper + missing .gcage-patched -> actionable warnings in both
            # _readiness_report and check_drift.
            running_openhack = {
                'State': {'Running': True},
                'NetworkSettings': {'Networks': {'gcage-sec-net': {}}},
                'Mounts': [{'Source': '/var/run/docker.sock'}],
            }
            fake_router = {'running': True, 'healthy': True, 'firewall_active': True}

            with patch.object(module, '_image_exists', return_value=False):
                helper_ok, engine_ok, warnings = rt._readiness_report(
                    running=True,
                    net_isolated=True,
                    router_st=fake_router,
                    ui_healthy=True,
                    check_dashboard=False,
                )
            self.assertFalse(helper_ok)
            self.assertFalse(engine_ok)
            joined = '\n'.join(warnings)
            self.assertIn(module.HELPER_IMAGE, joined)
            self.assertIn('gcage openhack start', joined)
            self.assertIn('gcage openhack build-images', joined)

            # check_drift also flags missing helper image when openhack is running.
            (rt.root / 'engine-gcage').mkdir(parents=True, exist_ok=True)
            with patch.object(module, '_container_state', side_effect=lambda n: running_openhack if n == 'gcage-sec-openhack' else None), \
                 patch.object(module.RouterManager, 'status', return_value=fake_router), \
                 patch.object(module, '_image_exists', return_value=False):
                drift = '\n'.join(module.check_drift(ws))
            self.assertIn(module.HELPER_IMAGE, drift)
            self.assertIn('gcage openhack start', drift)

    def test_openhack_start_auto_rebuilds_when_patched_engine_missing_or_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = module.Runtime(pathlib.Path(tmp), module.plugins()['openhack'])
            info = {
                'Config': {'Labels': {'gcage.security-owner': rt.owner}},
                'State': {'Running': True},
                'Mounts': [{'Source': '/var/run/docker.sock'}],
                'NetworkSettings': {'Networks': {'gcage-sec-net': {}}},
            }
            with patch.object(module, '_container_state', return_value=info), \
                 patch.object(rt.router, 'ensure'), \
                 patch.object(rt.router, 'status', return_value={'running': True, 'healthy': True, 'firewall_active': True, 'ui_url': 'http://127.0.0.1:8092/'}), \
                 patch.object(rt, 'wait'), \
                 patch.object(rt, '_isolate_to_router_network'), \
                 patch.object(rt, 'preflight'), \
                 patch.object(rt, '_configure_dashboard_tool'), \
                 patch.object(rt, 'start_ui'), \
                 patch.object(rt, '_engine_status', return_value=(False, 'missing image')), \
                 patch.object(rt, 'build_images') as mock_build:
                rt.command('start')
            mock_build.assert_called_once()

    def test_allow_is_exact_by_default_and_subdomains_is_opt_in(self):
        import yaml
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(module, '_container_state', return_value=None), \
                 patch.object(module.sys, 'argv', ['security-runtime.py', 'openhack', 'allow', 'example.org', '--workspace', tmp]):
                self.assertEqual(module.main(), 0)
            pol = yaml.safe_load((pathlib.Path(tmp) / 'scratchpad/security-tools/router/egress.yaml').read_text())
            self.assertIn('example.org', pol['allowed_domains'])
            self.assertNotIn('*.example.org', pol['allowed_domains'])

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(module, '_container_state', return_value=None), \
                 patch.object(module.sys, 'argv', ['security-runtime.py', 'openhack', 'allow', 'wide.org', '--subdomains', '--workspace', tmp]):
                self.assertEqual(module.main(), 0)
            pol = yaml.safe_load((pathlib.Path(tmp) / 'scratchpad/security-tools/router/egress.yaml').read_text())
            self.assertIn('wide.org', pol['allowed_domains'])
            self.assertIn('*.wide.org', pol['allowed_domains'])

    def test_allow_host_validation_rejects_ports_schemes_and_odd_dots(self):
        self.assertEqual(module._normalize_allow_host('Example.ORG.'), 'example.org')
        self.assertEqual(module._normalize_allow_host('[::1]'), '::1')
        for bad in ('a.com:443', 'https://a.com', '.x.org', 'a..b', 'a b', '*', '*.'):
            with self.assertRaises(ValueError, msg=bad):
                module._normalize_allow_host(bad)
        self.assertEqual(module._expand_allow_hosts(['a.org', '1.2.3.4', '*.b.org'], subdomains=True),
                         ['a.org', '*.a.org', '1.2.3.4', '*.b.org'])

    def test_add_allowed_domains_handles_ui_rewritten_policies(self):
        import yaml
        cases = [
            "version: '1.0'\nallowed_domains: []\nblocked_domains: []\n",
            "allowed_domains: [a.com, 'b.com']\nservices: []\n",
            "allowed_domains:\n- a.com\nblocked_domains: []\n",
            "allowed_domains:\n  - a.com\n  # note\n  - \"*.b.com\"\n\nmode: enforce\n",
            "mode: enforce\n",
        ]
        for text in cases:
            new, added = module._add_allowed_domains(text, ['x.org', '*.x.org', 'a.com'])
            before, after = yaml.safe_load(text), yaml.safe_load(new)
            self.assertIn('x.org', after['allowed_domains'], text)
            self.assertIn('*.x.org', after['allowed_domains'], text)
            self.assertEqual(after['allowed_domains'].count('a.com'), 1, text)
            self.assertEqual({k: v for k, v in after.items() if k != 'allowed_domains'},
                             {k: v for k, v in before.items() if k != 'allowed_domains'}, text)
            self.assertEqual(set(added), {'x.org', '*.x.org', 'a.com'} - set(before.get('allowed_domains') or []))
        with self.assertRaises(ValueError):
            module._add_allowed_domains('allowed_domains: [\n  a.com ]\n', ['x.org'])

    def test_allow_many_hot_reloads_live_router_without_restart_and_verifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            rm = module.RouterManager(pathlib.Path(tmp))
            live = {'State': {'Running': True}}
            policy = {'yaml': 'allowed_domains: []\n'}
            calls = []

            def api(method, path, body=None, timeout=10):
                calls.append((method, path))
                if method == 'GET':
                    doms = module._parse_allowed_domains(policy['yaml'])[0]
                    return {'yaml': policy['yaml'], 'policy': {'allowed_domains': doms}}
                if path.endswith('/validate'):
                    return {'valid': True}
                policy['yaml'] = body['yaml']
                return {'ok': True}

            with patch.object(module, '_container_state', return_value=live), \
                 patch.object(rm, '_api', side_effect=api), \
                 patch.object(rm, 'sync_ip_redirects', return_value=[]) as sync, \
                 patch.object(module, '_run') as mock_run:
                self.assertEqual(rm.allow_many(['t.example']), ['t.example'])
            sync.assert_called_once()
            self.assertIn(('PUT', '/api/policy'), calls)
            self.assertFalse(any('restart' in c.args[0] for c in mock_run.call_args_list))

            # A router that accepts the PUT but does not activate the entry must fail loudly.
            def lying_api(method, path, body=None, timeout=10):
                if method == 'GET':
                    return {'yaml': 'allowed_domains: []\n', 'policy': {'allowed_domains': []}}
                return {'valid': True} if path.endswith('/validate') else {'ok': True}

            with patch.object(module, '_container_state', return_value=live), \
                 patch.object(rm, '_api', side_effect=lying_api), \
                 patch.object(rm, 'sync_ip_redirects', return_value=[]):
                with self.assertRaises(RuntimeError):
                    rm.allow_many(['t2.example'])

    def test_set_router_default_route_falls_back_to_helper_when_ip_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = module.Runtime(pathlib.Path(tmp), module.plugins()['strix'])
            calls = []

            class FakeRes:
                returncode = 1

            with patch.object(module.subprocess, 'run', return_value=FakeRes()), \
                 patch.object(module, '_ensure_helper_image') as mock_helper, \
                 patch.object(module, '_run', side_effect=lambda a, **k: calls.append(list(a)) or ''):
                rt._set_router_default_route_and_dns()

            mock_helper.assert_called_once()
            self.assertTrue(any(
                c[:4] == ['docker', 'run', '--rm', '--network']
                and f'container:{rt.name}' in c
                and module.HELPER_IMAGE in c
                and module.ROUTER_IP in c
                for c in calls
            ))
            self.assertTrue(any(
                c[:4] == ['docker', 'exec', '-u', '0'] and '/etc/resolv.conf' in c[-1]
                for c in calls
            ))

    def test_decepticon_bridge_restores_router_default_route_after_compose_connect(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = module.Runtime(pathlib.Path(tmp), module.plugins()['decepticon'])
            info = {'NetworkSettings': {'Networks': {'gcage-sec-net': {}}}}
            with patch.object(rt, '_decepticon_compose_network', return_value='decepticon_decepticon-net'), \
                 patch.object(module, '_container_state', return_value=info), \
                 patch.object(module, '_run') as mock_run, \
                 patch.object(rt, '_set_router_default_route_and_dns') as mock_route, \
                 patch.object(rt, '_ensure_decepticon_socat'), \
                 patch.object(rt, '_loopback_forwarded', return_value=True):
                self.assertTrue(rt._ensure_decepticon_bridge())
            mock_run.assert_any_call(['docker', 'network', 'connect', 'decepticon_decepticon-net', rt.name], check=False)
            mock_route.assert_called_once()


class HardeningTests(unittest.TestCase):
    """Regressions found reviewing 0.7.9: stale engines, helper builds,
    pre-3.12 PermissionError, uncaught docker timeouts."""

    def test_engine_marker_binds_version_patches_and_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = module.Runtime(pathlib.Path(tmp), module.plugins()['openhack'])
            fp = {'engine_version': rt.plugin['version'], 'patches_sha256': 'p1', 'source_sha256': 's1'}
            rt.patched_engine.mkdir(parents=True)
            marker = rt.patched_engine / '.gcage-patched'
            images = {'proxy': 'openhack-pentest-proxy:aaa'}
            (rt.patched_engine / 'docker').mkdir()
            (rt.patched_engine / 'docker/gcage-docker-shim').write_text(module.DOCKER_SHIM)
            spec = json.loads((module.ROOT / rt.plugin['engine']['patches']).read_text())
            for e in spec['edits']:
                f = rt.patched_engine / e['file']
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text((f.read_text() if f.exists() else '') + e['anchor'] + e['text'])
            with patch.object(rt, '_engine_fingerprint', return_value=fp), \
                 patch.object(module, '_image_exists', return_value=True):
                # Pre-fix marker (image map only) is stale, not current.
                marker.write_text(json.dumps(images))
                ok, why = rt._engine_status()
                self.assertFalse(ok)
                self.assertIn('build-images', why)
                marker.write_text(json.dumps({**fp, 'images': images}))
                self.assertEqual(rt._engine_status(), (True, None))
                for key, val in (('engine_version', '0.0.1'), ('patches_sha256', 'old'), ('source_sha256', 'old')):
                    marker.write_text(json.dumps({**fp, key: val, 'images': images}))
                    ok, why = rt._engine_status()
                    self.assertFalse(ok, key)
                    self.assertIn('gcage openhack build-images', why)

    def test_helper_tag_is_content_hash_and_rendered_into_shim(self):
        self.assertRegex(module.HELPER_IMAGE, r'^gcage-sec-helper:[0-9a-f]{12}$')
        self.assertIn(module.HELPER_IMAGE, module.DOCKER_SHIM)
        self.assertNotIn('@@', module.DOCKER_SHIM)

    def test_helper_build_failure_is_actionable_not_a_traceback(self):
        class Res:
            returncode = 1
            stderr = 'failed to resolve source metadata for docker.io/library/ubuntu:26.04\n'
        with patch.object(module, '_image_exists', return_value=False), \
             patch.object(module.subprocess, 'run', return_value=Res()):
            with self.assertRaises(module.HelperImageError) as ctx:
                module._ensure_helper_image()
        self.assertIn('failed to resolve source metadata', str(ctx.exception))
        self.assertIn('nothing was started', str(ctx.exception))

    def test_path_present_survives_permission_error(self):
        class Denied:
            def exists(self):
                raise PermissionError(13, 'Permission denied')
        self.assertTrue(module._path_present(Denied()))
        self.assertFalse(module._path_present(pathlib.Path('/nonexistent/gcage')))

    def test_default_gateway_check_never_raises_on_timeout(self):
        def boom(*a, **k):
            raise module.subprocess.TimeoutExpired(a[0], 5)
        with patch.object(module.subprocess, 'run', side_effect=boom), \
             patch.object(module, '_image_exists', return_value=False):
            self.assertIsNone(module._default_gateway_is('c', '10.234.0.2'))

    def test_default_gateway_requires_every_default_route_via_router(self):
        table = ('Iface\tDestination\tGateway\tFlags\n'
                 'eth0\t00000000\t0200EA0A\t0003\n')
        bypass = table + 'eth1\t00000000\t010019AC\t0003\n'

        class Res:
            returncode = 0

        def run_with(out):
            r = Res()
            r.stdout = out
            return lambda *a, **k: r
        with patch.object(module.subprocess, 'run', side_effect=run_with(table)):
            self.assertTrue(module._default_gateway_is('c', '10.234.0.2'))
        with patch.object(module.subprocess, 'run', side_effect=run_with(bypass)):
            self.assertFalse(module._default_gateway_is('c', '10.234.0.2'))


class DecepticonEnforcementTests(unittest.TestCase):
    """The Decepticon Compose stack must stay behind gcage-sec-router, and a
    new upstream release must not start until its compose file is re-reviewed."""

    def setUp(self):
        self.fx = module._decepticon_fixture()
        self.plugin = module.plugins()['decepticon']

    def test_fixture_is_bound_to_the_decepticon_pin(self):
        self.assertEqual(self.fx['decepticon_version'], self.plugin['version'],
                         'Decepticon pin bumped without re-reviewing compose-fixture.json')
        self.assertRegex(self.fx['compose_sha256'], r'^[0-9a-f]{64}$')
        import ipaddress
        sec = ipaddress.ip_network(module.SEC_SUBNET)
        nets = [ipaddress.ip_network(n['subnet']) for n in self.fx['networks'].values()]
        for idx, spec in enumerate(self.fx['networks'].values()):
            net = nets[idx]
            self.assertIn(ipaddress.ip_address(spec['router_ip']), net)
            self.assertFalse(net.overlaps(sec))
        self.assertFalse(any(a.overlaps(b) for i, a in enumerate(nets) for b in nets[i + 1:]))

    def test_override_makes_every_network_external_and_sets_router_dns(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = module.Runtime(pathlib.Path(tmp), self.plugin)
            ovr = rt._render_decepticon_override()
        for key in self.fx['networks']:
            self.assertIn(f'  {key}: !override\n    external: true\n    name: {self.fx["project"]}_{key}\n', ovr)
        for svc in self.fx['services']:
            self.assertIn(f'  {svc}:\n    dns: [{module.ROUTER_IP}]\n', ovr)

    def test_install_refuses_when_fixture_version_differs_from_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugin = dict(self.plugin, version='9.9.9')
            rt = module.Runtime(pathlib.Path(tmp), plugin)
            with patch.object(module, '_run') as mock_run:
                with self.assertRaises(RuntimeError) as ctx:
                    rt._install_decepticon_enforcement()
            mock_run.assert_not_called()
            self.assertIn('compose-fixture.json', str(ctx.exception))

    def test_stack_violations_flag_bridge_networks_and_bypass_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = module.Runtime(pathlib.Path(tmp), self.plugin)
            mgmt = f'{self.fx["project"]}_decepticon-net'
            good = {'Id': 'g', 'Name': '/decepticon-postgres', 'HostConfig': {'NetworkMode': mgmt},
                    'NetworkSettings': {'Networks': {mgmt: {}}}}
            leaked = {'Id': 'l', 'Name': '/decepticon-web', 'HostConfig': {'NetworkMode': 'bridge'},
                      'NetworkSettings': {'Networks': {'bridge': {}}}}
            with patch.object(rt, '_decepticon_stack_containers', return_value=[good, leaked]), \
                 patch.object(module, '_network_state', return_value={'Internal': False}), \
                 patch.object(module, '_default_gateway_is', return_value=False):
                problems = rt.decepticon_stack_violations()
            joined = '\n'.join(problems)
            self.assertIn('is not --internal', joined)
            self.assertIn('decepticon-web is on bridge', joined)
            self.assertIn('decepticon-postgres default route is not via', joined)
            with patch.object(rt, '_decepticon_stack_containers', return_value=[good]), \
                 patch.object(module, '_network_state', return_value={'Internal': True}), \
                 patch.object(module, '_default_gateway_is', return_value=True):
                self.assertEqual(rt.decepticon_stack_violations(), [])

    def _run_shim(self, tmp, compose_text, args, config_nets='decepticon-net\nsandbox-net\n', config_extra=''):
        import subprocess
        home = pathlib.Path(tmp) / 'home'
        home.mkdir()
        (home / 'docker-compose.yml').write_text(compose_text)
        (home / 'docker-compose.gcage.yml').write_text('# override\n')
        log = pathlib.Path(tmp) / 'calls.log'
        fake = pathlib.Path(tmp) / 'docker'
        fake.write_text(
            '#!/bin/bash\n'
            f'echo "$*" >> {log}\n'
            'case "$*" in\n'
            f'  *"config --networks"*) printf "{config_nets}" ;;\n'
            f'  *" config") printf "services:\\n  a:\\n{config_extra}" ;;\n'
            'esac\n'
            'exit 0\n')
        fake.chmod(0o755)
        sha = __import__('hashlib').sha256(compose_text.encode()).hexdigest() if compose_text == 'reviewed\n' else '0' * 64
        with tempfile.TemporaryDirectory() as t2:
            rt = module.Runtime(pathlib.Path(t2), self.plugin)
            with patch.object(rt, '_decepticon_home', return_value=home), \
                 patch.dict(self.fx, {'compose_sha256': sha}), \
                 patch.object(module, '_decepticon_fixture', return_value=self.fx):
                shim = rt._render_decepticon_shim()
        shim = shim.replace('REAL=/usr/bin/docker', f'REAL={fake}')
        script = pathlib.Path(tmp) / 'shim'
        script.write_text(shim)
        main = str(home / 'docker-compose.yml')
        argv = [a.replace('@MAIN@', main) for a in args]
        res = subprocess.run(['bash', str(script), *argv], capture_output=True, text=True, timeout=30)
        return res, (log.read_text() if log.exists() else ''), str(home / 'docker-compose.gcage.yml')

    def test_shim_refuses_unreviewed_compose_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            res, calls, _ = self._run_shim(tmp, 'tampered\n', ['compose', '-p', 'decepticon', '-f', '@MAIN@', 'up', '-d'])
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('not the release gcage reviewed', res.stderr)
        self.assertNotIn(' up ', calls)

    def test_shim_layers_override_and_routes_on_reviewed_compose(self):
        with tempfile.TemporaryDirectory() as tmp:
            res, calls, ovr = self._run_shim(tmp, 'reviewed\n', ['compose', '-p', 'decepticon', '-f', '@MAIN@', 'up', '-d'])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(f'-f {ovr} up -d', calls)
        self.assertIn(f'image inspect {module.HELPER_IMAGE}', calls)
        self.assertIn('ps -q --filter label=com.docker.compose.project=decepticon', calls)

    def test_shim_refuses_networks_outside_fixture_and_network_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            res, _, _ = self._run_shim(tmp, 'reviewed\n', ['compose', '-p', 'decepticon', '-f', '@MAIN@', 'up', '-d'],
                                       config_nets='decepticon-net\\nrogue-net\\n')
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("network 'rogue-net'", res.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            res, _, _ = self._run_shim(tmp, 'reviewed\n', ['compose', '-p', 'decepticon', '-f', '@MAIN@', 'up', '-d'],
                                       config_extra='    network_mode: host\\n')
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('network_mode', res.stderr)

    def test_shim_rejects_foreign_compose_file_and_passes_read_only_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            res, _, _ = self._run_shim(tmp, 'reviewed\n', ['compose', '-f', '/tmp/other.yml', 'up'])
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('unexpected file', res.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            res, calls, ovr = self._run_shim(tmp, 'tampered\n', ['compose', '-p', 'decepticon', '-f', '@MAIN@', 'ps'])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(f'-f {ovr} ps', calls)


class IpEgressAndCaTests(unittest.TestCase):
    """IP allowlisting (block_direct_ip + private-range redirect) and the
    router CA reaching the Decepticon stack."""

    BASE = "version: '1.0'\nmode: enforce\ndefault_action: block\nmitigations:\n  block_direct_ip: true\nallowed_domains:\n  - a.com\n"

    def test_ip_allow_turns_off_block_direct_ip_only_with_default_block(self):
        out = module._ip_allow_policy(self.BASE, ['172.17.0.3'])
        self.assertIn('block_direct_ip: false', out)
        self.assertEqual(module._ip_allow_policy(self.BASE, []), self.BASE)
        with self.assertRaises(ValueError):
            module._ip_allow_policy(self.BASE.replace('default_action: block', 'default_action: allow'), ['1.2.3.4'])
        added = module._set_block_direct_ip("default_action: block\nallowed_domains: []\n", False)
        self.assertIn('mitigations:\n  block_direct_ip: false', added)

    def test_private_ip_literals_pick_only_private_ipv4(self):
        self.assertEqual(module._private_ip_literals(['172.17.0.3', '8.8.8.8', 'a.com', '10.0.0.1', '127.0.0.1', '::1']),
                         ['10.0.0.1', '172.17.0.3'])

    def test_sync_ip_redirects_rebuilds_table_from_live_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            rm = module.RouterManager(pathlib.Path(tmp))
            seen = {}

            class Res:
                returncode = 0
                stderr = ''

            def run(cmd, **kw):
                seen['cmd'], seen['input'] = cmd, kw.get('input', '')
                return Res()
            with patch.object(rm, '_api', return_value={'policy': {'allowed_domains': ['a.com', '172.17.0.3', '8.8.8.8']}}), \
                 patch.object(module.subprocess, 'run', side_effect=run):
                self.assertEqual(rm.sync_ip_redirects(), ['172.17.0.3'])
            self.assertIn('delete table ip gcage_ipallow', seen['input'])
            self.assertIn('ip daddr { 172.17.0.3 }', seen['input'])
            self.assertIn('redirect to :8443', seen['input'])
            self.assertNotIn('8.8.8.8', seen['input'])
            with patch.object(rm, '_api', return_value={'policy': {'allowed_domains': ['a.com']}}), \
                 patch.object(module.subprocess, 'run', side_effect=run):
                self.assertEqual(rm.sync_ip_redirects(), [])
            self.assertNotIn('add rule', seen['input'])

    def test_allow_ip_live_disables_block_direct_ip_and_syncs_redirect(self):
        with tempfile.TemporaryDirectory() as tmp:
            rm = module.RouterManager(pathlib.Path(tmp))
            policy = {'yaml': self.BASE}

            def api(method, path, body=None, timeout=10):
                if method == 'GET':
                    return {'yaml': policy['yaml'], 'policy': {'allowed_domains': module._parse_allowed_domains(policy['yaml'])[0]}}
                if path.endswith('/validate'):
                    return {'valid': True}
                policy['yaml'] = body['yaml']
                return {'ok': True}
            with patch.object(module, '_container_state', return_value={'State': {'Running': True}}), \
                 patch.object(rm, '_api', side_effect=api), \
                 patch.object(rm, 'sync_ip_redirects') as sync:
                self.assertEqual(rm.allow_many(['172.17.0.3']), ['172.17.0.3'])
            self.assertIn('block_direct_ip: false', policy['yaml'])
            sync.assert_called()

    def test_decepticon_override_mounts_router_ca_bundle_for_every_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = module.Runtime(pathlib.Path(tmp), module.plugins()['decepticon'])
            ovr = rt._render_decepticon_override()
        import yaml
        doc = yaml.safe_load(ovr.replace('!override', ''))
        for svc, spec in doc['services'].items():
            self.assertIn(f'{rt._decepticon_home() / rt.DECEPTICON_CA_BUNDLE}:{rt.DECEPTICON_CA_PATH}:ro', spec['volumes'], svc)
            for k in rt.DECEPTICON_CA_ENV:
                self.assertEqual(spec['environment'][k], rt.DECEPTICON_CA_PATH, (svc, k))


class NoLiveRouterSideEffectsTests(unittest.TestCase):
    """Regression: a unit test once called the real sync_ip_redirects and wiped
    the developer's live gcage_ipallow table. Run allow_many paths with docker
    calls forbidden and make sure none escape the mocks."""

    def test_allow_paths_never_shell_out_to_docker(self):
        def forbid(*a, **k):
            raise AssertionError(f'unmocked subprocess call: {a[0] if a else k}')
        with tempfile.TemporaryDirectory() as tmp:
            rm = module.RouterManager(pathlib.Path(tmp))
            with patch.object(module, '_container_state', return_value=None), \
                 patch.object(module.subprocess, 'run', side_effect=forbid):
                self.assertEqual(rm.allow_many(['offline.example']), ['offline.example'])

    def test_router_config_hardens_tls_threshold_and_wait_ready_enforces_nft_guard(self):
        self.assertIn('ui_bind: 127.0.0.1', module.DEFAULT_ROUTER_CONFIG)
        self.assertIn('tls_fail_threshold: 0', module.DEFAULT_ROUTER_CONFIG)

        with tempfile.TemporaryDirectory() as tmp:
            ws = pathlib.Path(tmp)
            bin_dir = ws / '.devcontainer/sentinel/bin'
            bin_dir.mkdir(parents=True)
            for arch in ('amd64', 'arm64'):
                (bin_dir / f'glasstap-linux-{arch}').write_bytes(b'\x7fELF')

            rm = module.RouterManager(ws)
            docker_calls = []

            def fake_run(args, **kwargs):
                docker_calls.append((list(args), kwargs.get('check', True)))
                return ''

            class _Resp:
                status = 200
                def __enter__(self): return self
                def __exit__(self, *a): return False

            with patch.object(module, '_ensure_sec_network'), \
                 patch.object(module, '_container_state', return_value=None), \
                 patch.object(module, '_run', side_effect=fake_run), \
                 patch.object(rm, 'token', return_value='tok'), \
                 patch.object(module.urllib.request, 'urlopen', return_value=_Resp()), \
                 patch.object(rm, 'sync_ip_redirects'):
                rm.ensure()

            run_cmd = next(args for args, _ in docker_calls if args[:2] == ['docker', 'run'])
            self.assertIn('GLASSTAP_CONTAINER=1', run_cmd)
            self.assertIn('GLASSTAP_POLICY_FILE=/gateway/egress.yaml', run_cmd)
            self.assertTrue(any('glasstap-linux-' in a and ':/glasstap:ro' in a for a in run_cmd))

            nft_calls = [(args, chk) for args, chk in docker_calls if args[:2] == ['docker', 'exec']]
            self.assertTrue(nft_calls)
            nft_cmd, nft_check = nft_calls[-1]
            self.assertTrue(nft_check, 'wait_ready nft guard must fail closed (check=True)')
            self.assertIn('inet (glasstap|glassgate)', nft_cmd[-1])
            self.assertIn('sec_forward_drop', nft_cmd[-1])
            self.assertIn('sec_ui_guard', nft_cmd[-1])

