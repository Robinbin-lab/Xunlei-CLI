import contextlib
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from thunderctl import cli, config, demo, storage
from thunderctl.queue import Queue


class SettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.state, self.mounts = self.base / 'state', self.base / 'mounts'
        self.root_a, self.root_b, self.root_c = [self.mounts / n for n in ('a', 'b', 'c')]
        for root in (self.root_a, self.root_b, self.root_c):
            root.mkdir(parents=True)

        real_pin = storage.pin_root
        fake_pin = lambda path, probe=None: real_pin(path, probe=self.probe)
        targets = [(storage, 'volume', self.probe), (storage, 'pin_root', fake_pin), (config, 'pin_root', fake_pin)]
        if hasattr(config, 'volume'):
            targets.append((config, 'volume', self.probe))
        for obj, attr, fn in targets:
            patcher = patch.object(obj, attr, side_effect=fn)
            patcher.start()
            self.addCleanup(patcher.stop)
        config.initialize(self.state, str(self.root_a), probe=self.probe)

    def probe(self, path):
        p = Path(path).resolve()
        for vid, root in (('vol-a', self.root_a), ('vol-b', self.root_b), ('vol-c', self.root_c), ('vol-m', self.mounts)):
            if p == root or root in p.parents:
                return {'uuid': vid, 'mount_path': str(root), 'read_only': False}
        return {'uuid': 'vol-base', 'mount_path': str(self.base), 'read_only': False}

    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = cli.main(['--state', str(self.state), *args])
            except SystemExit as exc:
                rc = exc.code if isinstance(exc.code, int) else 1
        return rc, out.getvalue(), err.getvalue()

    def assert_config_ok(self, args, expected_paths, expected_port, *hidden):
        rc, raw, err = self.invoke(*args)
        self.assertEqual(rc, 0)
        data, loaded = json.loads(raw), config.load(self.state)
        self.assertIs(data.get('ok'), True)
        self.assertEqual((data['port'], data['roots']), (expected_port, loaded['roots']))
        self.assertEqual({r['path'] for r in data['roots']}, {str(p) for p in expected_paths})
        self.assertNotIn('token', data)
        for secret in (loaded['token'], *hidden):
            self.assertNotIn(secret, raw + err)

    def assert_fails_unchanged(self, *args):
        cfg_path = self.state / config.CONFIG_FILENAME
        before, token = cfg_path.read_bytes(), config.load(self.state)['token']
        rc, raw, err = self.invoke(*args)
        self.assertNotEqual(rc, 0)
        if raw.strip() and '--text' not in args:
            self.assertIs(json.loads(raw).get('ok'), False)
        self.assertEqual(cfg_path.read_bytes(), before)
        self.assertNotIn(token, raw + err)

    def test_read_port_and_mutual_exclusion(self):
        token = config.load(self.state)['token']
        self.assert_config_ok(('config',), [self.root_a], config.DEFAULT_PORT)
        rc, raw, err = self.invoke('--text', 'config')
        self.assertEqual(rc, 0)
        self.assertNotIn(token, raw + err)
        for flags in (
            ('--port', '0'), ('--port', '65536'),
            ('--add-root', str(self.root_b), '--remove-root', str(self.root_a)),
            ('--add-root', str(self.root_b), '--rotate-token'), ('--add-root', str(self.root_b), '--port', '32124'),
            ('--remove-root', str(self.root_a), '--rotate-token'), ('--remove-root', str(self.root_a), '--port', '32124'),
            ('--rotate-token', '--port', '32124'),
        ):
            self.assert_fails_unchanged('config', *flags)
        self.assert_config_ok(('config', '--port', '32123'), [self.root_a], 32123)

    def test_add_remove_overlap_and_last_root(self):
        child = self.root_a / 'nested'
        child.mkdir()
        self.assert_config_ok(('config', '--add-root', str(self.root_b)), [self.root_a, self.root_b], config.DEFAULT_PORT)
        for bad in (self.root_a, child, self.mounts, self.state, self.mounts / 'missing'):
            self.assert_fails_unchanged('config', '--add-root', str(bad))
        self.assert_config_ok(('config', '--remove-root', str(self.root_b)), [self.root_a], config.DEFAULT_PORT)
        for bad in (self.root_b, self.root_a):
            self.assert_fails_unchanged('config', '--remove-root', str(bad))

    def test_cannot_remove_root_referenced_by_receipt(self):
        self.assert_config_ok(('config', '--add-root', str(self.root_b)), [self.root_a, self.root_b], config.DEFAULT_PORT)
        self.assert_config_ok(('config', '--add-root', str(self.root_c)), [self.root_a, self.root_b, self.root_c], config.DEFAULT_PORT)
        q = Queue(self.state, config.load(self.state)['roots'], probe=self.probe)
        self.assertEqual(q.enqueue(demo._synthetic_v1_torrent(), str(self.root_b / 'j1'), 'k1')['state'], 'queued')
        self.assert_fails_unchanged('config', '--remove-root', str(self.root_b))
        conflict = demo._MemoryAdapter()
        conflict.tasks.append({'task_id': 9, 'btih': '0' * 40, 'directory': str(self.root_b / 'j1')})
        self.assertEqual(q.tick(conflict, dispatch=True)['state'], 'failed')
        self.assert_fails_unchanged('config', '--remove-root', str(self.root_b))
        self.assertEqual(q.enqueue(demo._synthetic_v1_torrent(), str(self.root_c / 'j2'), 'k2')['state'], 'queued')
        self.assertEqual(q.tick(demo._MemoryAdapter(), dispatch=True)['state'], 'confirmed')
        self.assert_fails_unchanged('config', '--remove-root', str(self.root_c))
        self.assert_config_ok(('config', '--remove-root', str(self.root_a)), [self.root_b, self.root_c], config.DEFAULT_PORT)

    def test_cannot_mutate_while_instance_locked(self):
        self.assert_config_ok(('config', '--add-root', str(self.root_b)), [self.root_a, self.root_b], config.DEFAULT_PORT)
        fd = cli._acquire_instance_lock(self.state)
        try:
            self.assert_config_ok(('config',), [self.root_a, self.root_b], config.DEFAULT_PORT)
            for flags in (('--add-root', str(self.root_c)), ('--remove-root', str(self.root_b)), ('--rotate-token',), ('--port', '32123')):
                self.assert_fails_unchanged('config', *flags)
        finally:
            cli._release_instance_lock(fd)
        self.assert_config_ok(('config', '--port', '32123'), [self.root_a, self.root_b], 32123)

    def test_rotate_token_permissions_and_no_leak(self):
        cfg_path, before = self.state / config.CONFIG_FILENAME, config.load(self.state)
        modes = lambda: (stat.S_IMODE(self.state.stat().st_mode), stat.S_IMODE(cfg_path.stat().st_mode))
        self.assertEqual(modes(), (0o700, 0o600))
        self.assert_config_ok(('config', '--rotate-token'), [self.root_a], before['port'], before['token'])
        after = config.load(self.state)
        self.assertTrue(after['token'] and after['token'] != before['token'])
        self.assertEqual((after['roots'], after['port'], cfg_path.is_symlink()), (before['roots'], before['port'], False))
        self.assertEqual(modes(), (0o700, 0o600))
        rc, raw, err = self.invoke('--text', 'config')
        self.assertEqual(rc, 0)
        self.assertTrue(all(secret not in raw + err for secret in (before['token'], after['token'])))
