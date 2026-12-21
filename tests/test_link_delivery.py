"""Synthetic queue, CLI, loopback transport, and native boundary checks."""
import contextlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_links import _ed2k, _magnet
from test_queue import FakeAdapter, _make_torrent
from thunderctl import api, cli, links, storage
from thunderctl.adapter import Thunder
from thunderctl.queue import Queue


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.state = base / 'state'
        root = base / 'root'
        root.mkdir()
        self.dest = str(root / 'item')
        self.probe = lambda _: dict(uuid='fake', mount_path=str(root), read_only=False)
        self.roots = [storage.pin_root(root, self.probe)]
        self.q = Queue(self.state, self.roots, probe=self.probe)
        self.a = FakeAdapter()
        self.a.allow_links = True
        self.a.deliver_link = Mock()

    def test_cli_http_receipt_and_gate(self):
        server = api.make_server(self.state, self.q, self.a, 'local', 0, dispatch=True)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        cfg = dict(port=server.server_port, token='local')
        for allowed, code in [(False, 1), (True, 0), (True, 0)]:
            self.a.allow_links = allowed
            out = io.StringIO()
            with patch.object(cli.config, 'load', return_value=cfg), contextlib.redirect_stdout(out), \
                    patch('sys.stdin', io.TextIOWrapper(io.BytesIO((_ed2k() + '\n').encode()))):
                self.assertEqual(cli.main(['add-link', '--dir', self.dest, '--key', 'demo']), code)
            self.assertNotIn(_ed2k(), out.getvalue())
        self.assertTrue(json.loads(out.getvalue())['reused'])
        self.a.allow_links = False
        with self.assertRaises(RuntimeError):
            self.q.tick(self.a, dispatch=True)
        self.assertFalse(Path(self.dest).exists())
        self.a.deliver_link.assert_not_called()

    def test_bt_cross_input_and_confirmation(self):
        raw, identity = _make_torrent(b'a')
        self.q.enqueue_link(_magnet(identity, xl='4096'), self.dest, 'a')
        with self.assertRaises(ValueError):
            self.q.enqueue(raw, self.dest + '-other', 'b')
        self.a.deliver_link.side_effect = lambda link, d: self.a.tasks.append(
            dict(task_id=7, directory=d, btih=identity, eligible=True))
        self.assertEqual(self.q.tick(self.a, dispatch=True)['state'], 'confirmed')
        self.assertFalse(list(self.q.torrents_dir.iterdir()))

    def test_verified_before_input_failure_is_terminal(self):
        self.q.enqueue_link(_magnet(), self.dest, 'a')
        self.a.deliver_link.side_effect = links.NotBound
        self.assertEqual(self.q.tick(self.a, dispatch=True)['state'], 'failed')
        self.assertIsNone(self.q.tick(self.a, dispatch=True))
        self.a.deliver_link.assert_called_once()

    def test_uncertain_ed2k_requires_size_and_never_replays(self):
        rid = self.q.enqueue_link(_ed2k(), self.dest, 'a')['request_id']
        self.a.deliver_link.side_effect = TimeoutError
        self.assertEqual(self.q.tick(self.a, dispatch=True)['state'], 'unknown')
        q = Queue(self.state, self.roots, probe=self.probe)
        self.assertIsNone(q.tick(self.a, dispatch=True))
        self.a.tasks.append(dict(task_id=42, btih=links.inspect(_ed2k())['identity'],
                                 directory=self.dest, link_size=2, eligible=True))
        self.assertEqual(q.reconcile(rid, self.a)['state'], 'unknown')
        self.a.tasks[0]['link_size'] = 2048
        self.assertEqual(q.reconcile(rid, self.a)['task_id'], 42)
        self.a.deliver_link.assert_called_once()

    def test_snapshot_duplicates_and_url_only_do_not_confirm(self):
        t = Thunder(self.state)
        rows = [(n, 0, 0, json.dumps(dict(url=url, download_path=self.dest)), 0, None, None)
                for n, url in enumerate([_ed2k(), _ed2k()*2, _magnet()], 1)]
        with patch.object(t, '_read_tasks', return_value=rows):
            items = t.snapshot()
        self.assertEqual([x['eligible'] for x in items], [True, False, False])
        self.assertEqual(items[0]['btih'], items[1]['btih'])
        self.assertEqual(items[0]['link_size'], 2048)

    def test_interruption_leaves_journal_without_link(self):
        t = Thunder(self.state)
        t.allow_links = True
        with patch.object(t, 'preflight'), patch.object(t, '_link_pref', return_value='/initial'), \
                patch('thunderctl.adapter.subprocess.run', side_effect=TimeoutError) as run:
            with self.assertRaises(TimeoutError):
                t.deliver_link(_ed2k(), self.dest)
            self.assertNotIn(_ed2k(), str(run.call_args.args))
        self.assertNotIn(_ed2k(), t._recovery_path().read_text())
        with patch.object(t, '_check_no_legacy_agent'), patch.object(t, '_check_version'), \
                patch.object(t, '_check_session'), patch.object(t, '_link_pref', side_effect=['/other', '/initial']):
            self.assertEqual(t.recover(apply=True), 'conflict')
            self.assertEqual(t.recover(apply=True), 'resolved')
