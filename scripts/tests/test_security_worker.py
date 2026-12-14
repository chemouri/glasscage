import copy
import importlib.util
import pathlib
import unittest
ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('worker_guard', ROOT / 'scripts/check-security-worker.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class WorkerBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.image = 'test-worker@sha256:' + 'a' * 64
        self.worker = {'Config': {'Image': self.image}, 'HostConfig': {
            'NetworkMode': 'run-isolated', 'CapDrop': ['ALL'], 'CapAdd': ['NET_RAW'],
            'SecurityOpt': ['no-new-privileges:true'], 'Memory': 512*1024*1024,
            'NanoCpus': 1000000000, 'PidsLimit': 128},
            'NetworkSettings': {'Networks': {'run-isolated': {}}}}

    def check(self): return module.violations(self.worker, 'run-isolated', [self.image])

    def test_bounded_shape(self): self.assertEqual(self.check(), [])

    def test_stock_strix_privileges_not_admitted(self):
        self.worker['HostConfig'].update(CapAdd=['NET_ADMIN', 'NET_RAW'], ExtraHosts=['host.docker.internal:host-gateway'])
        self.assertIn('Unapproved capabilities', self.check())
        self.assertIn('Host aliases forbidden', self.check())

    def test_socket_and_second_network_rejected(self):
        self.worker['Mounts'] = [{'Type': 'bind', 'Source': '/var/run/docker.sock'}]
        self.worker['NetworkSettings']['Networks']['bridge'] = {}
        self.assertTrue(any('bind mounts' in e for e in self.check()))
        self.assertIn('Exactly one admitted network attachment required', self.check())

    def test_host_modes_and_unbounded_workers_rejected(self):
        self.worker['HostConfig'].update(Privileged=True, NetworkMode='host', PidMode='host', Memory=0, Devices=['/dev/net/tun'])
        errors = self.check()
        self.assertIn('Privileged workers forbidden', errors)
        self.assertIn('PidMode=host forbidden', errors)
        self.assertIn('Positive Memory budget required', errors)

    def test_mutable_tag_rejected(self):
        self.worker['Config']['Image'] = 'worker:latest'
        self.assertIn('Image must be an explicitly approved digest', self.check())
