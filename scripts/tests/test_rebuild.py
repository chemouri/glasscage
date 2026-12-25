"""Deterministic rollout ordering and rollback tests; no host Docker mutation."""
import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('rollout', ROOT / 'scripts/rebuild-rollout.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class Fake(module.Rollout):
    def __init__(self, workspace, fail=''):
        super().__init__(workspace)
        self.fail = fail
        self.commands = []

    def run(self, args, **kwargs):
        self.commands.append(args)
        if args[:2] == ['devcontainer', 'build'] and self.fail == 'build':
            raise RuntimeError('build failed')
        if args[:2] == ['devcontainer', 'read-configuration']:
            return '{"configuration":{"build":{},"features":{},"mounts":[],"workspaceFolder":"/workspace"}}'
        if args[:3] == ['docker', 'ps', '-aq']:
            return 'new' if any('gcage.rollout=' in x for x in args) else 'old'
        if args[:2] == ['devcontainer', 'up'] and self.fail == 'up':
            raise RuntimeError('up failed')
        return ''

    def inspect(self, container):
        return {'State': {'Running': container == 'old'}, 'Mounts': [{'Type':'volume','Name':'state'}]}

    def health(self):
        self.commands.append(['health'])
        if self.fail == 'health':
            raise RuntimeError('unhealthy')

    def phase(self, message):
        pass


class RolloutTests(unittest.TestCase):
    def test_build_failure_does_not_touch_running_container_or_relays(self):
        with tempfile.TemporaryDirectory() as tmp:
            rollout = Fake(pathlib.Path(tmp), 'build')
            with self.assertRaises(RuntimeError): rollout.execute()
            self.assertFalse(any(c[:2] in (['docker','stop'], ['docker','rm']) for c in rollout.commands))
            self.assertFalse(any(c[0].endswith('forward-port.sh') for c in rollout.commands))

    def test_success_order_and_no_remove_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            rollout = Fake(pathlib.Path(tmp))
            rollout.execute()
            commands = rollout.commands
            build = next(i for i,c in enumerate(commands) if c[:2] == ['devcontainer','build'])
            stop = next(i for i,c in enumerate(commands) if c[:2] == ['docker','stop'])
            up = next(i for i,c in enumerate(commands) if c[:2] == ['devcontainer','up'])
            remove = next(i for i,c in enumerate(commands) if c == ['docker','rm','old'])
            self.assertLess(build, stop)
            self.assertLess(stop, up)
            self.assertLess(commands.index(['health']), remove)
            self.assertNotIn('--remove-existing-container', sum(commands, []))
            self.assertIn(['docker', 'stop', '--timeout', '30', 'old'], commands)
            self.assertEqual(rollout.snapshots, [('state','volume-0.tar')])

    def test_startup_failure_restores_state_and_old_container(self):
        for failure in ('up', 'health'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                rollout = Fake(pathlib.Path(tmp), failure)
                with self.assertRaises(RuntimeError): rollout.execute()
                self.assertIn(['docker','rm','-f','new'], rollout.commands)
                self.assertIn(['docker','start','old'], rollout.commands)
                self.assertNotIn(['docker','rm','old'], rollout.commands)
                self.assertTrue(any('tar --numeric-owner -xpf' in ' '.join(c) for c in rollout.commands))

    def test_gcage_owns_implementation(self):
        self.assertFalse((ROOT / 'scripts/gcage').is_symlink())
        self.assertEqual((ROOT / 'scripts/devc').readlink(), pathlib.Path('gcage'))
        self.assertEqual((ROOT / 'scripts/glasscage').readlink(), pathlib.Path('gcage'))
        self.assertFalse((ROOT / 'scripts/gcage-completion.bash').is_symlink())


if __name__ == '__main__': unittest.main()
