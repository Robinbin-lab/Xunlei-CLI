import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_queue import FakeAdapter, _make_torrent
from thunderctl import cli, config
from thunderctl.queue import Queue


class MaintenanceTests(unittest.TestCase):
    def test_stopped_server_lock_and_single_reconciliation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            state, root = base / 'state', base / 'data'
            root.mkdir()
            probe = lambda _: dict(uuid='mock', mount_path=str(root), read_only=False)
            config.initialize(state, str(root), probe=probe)
            q = Queue(state, config.load(state)['roots'], probe=probe)
            adapter = FakeAdapter()
            adapter.auto_register = False
            raw, btih = _make_torrent(b'one')
            dest = str(root / 'one')
            rid = q.enqueue(raw, dest, 'one')['request_id']
            q.enqueue(_make_torrent(b'two')[0], str(root / 'two'), 'two')
            self.assertEqual(q.tick(adapter, dispatch=True)['state'], 'unknown')
            adapter.tasks.append(dict(task_id=31, btih=btih, directory=dest))

            def run(*args):
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    rc = cli.main(['--state', str(state), *args])
                return rc, json.loads(output.getvalue())

            with patch('thunderctl.adapter.Thunder', return_value=adapter) as factory:
                self.assertEqual(run('recover', '--apply')[0], 1)
                factory.assert_not_called()
                with patch.object(cli, '_require_account_state'):
                    fd = cli._acquire_instance_lock(state)
                    try:
                        self.assertEqual(run('recover')[0], 1)
                        factory.assert_not_called()
                    finally:
                        cli._release_instance_lock(fd)
                    rc, obj = run('reconcile', rid, '--standalone')
                    self.assertEqual((rc, obj['state'], obj['task_id']), (0, 'confirmed', 31))
                    self.assertEqual(len(adapter.deliver_calls), 1)
                    self.assertFalse((root / 'two').exists())
