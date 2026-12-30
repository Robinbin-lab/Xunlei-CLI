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
from worker_fixture import publish_endpoint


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
        self.addCleanup(publish_endpoint(self.state, server.server_port, dispatch=True))
        for allowed, code in [(False, 1), (True, 0), (True, 0)]:
            self.a.allow_links = allowed
            out = io.StringIO()
            with patch.object(cli.config, 'load', return_value=cfg), contextlib.redirect_stdout(out), \
                    patch('sys.stdin', io.TextIOWrapper(io.BytesIO((_ed2k() + '\n').encode()))):
                self.assertEqual(cli.main(['--state', str(self.state), 'add-link', '--dir', self.dest, '--key', 'demo']), code)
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

    def test_ed2k_capacity_requires_exact_completion(self):
        t = Thunder(self.state)
        self.q.capacity_snapshot = t.snapshot
        self.q.enqueue_link(_ed2k(), self.dest, 'first')
        self.a.deliver_link.side_effect = lambda link, d: self.a.tasks.append(dict(
            task_id=7, directory=d, btih=links.inspect(link)['identity'], link_size=2048, eligible=True))
        self.assertEqual(self.q.tick(self.a, dispatch=True)['state'], 'confirmed')
        with patch('thunderctl.storage.shutil.disk_usage', return_value=Mock(free=67108864 + 1024)):
            for kind, state, finish, size in [(2, 3, 0, '2048'), (2, 1, 42, '2048'),
                                              (1, 3, 42, '2048'), (2, 3, 42, '2047'), (2, 3, 42, '2048')]:
                params = json.dumps(dict(url=_ed2k(size=size), download_path=self.dest))
                with patch.object(t, '_read_tasks', return_value=[(7, kind, state, params, 0, finish, None)]):
                    if (kind, state, finish, size) == (2, 3, 42, '2048'):
                        self.assertEqual(self.q.enqueue_link(_magnet(), self.dest+'2', 'next')['state'], 'queued')
                    else:
                        with self.assertRaises(ValueError):
                            self.q.enqueue_link(_magnet(), self.dest+'2', 'next')

    def test_budget_and_retry_over_http(self):
        server = api.make_server(self.state, self.q, self.a, 'local', 0, dispatch=True)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.addCleanup(publish_endpoint(self.state, server.server_port, dispatch=True))
        def invoke(*args):
            out = io.StringIO()
            data = _magnet().replace('&xl=1024', '').encode()
            with patch.object(cli.config, 'load', return_value=dict(port=server.server_port, token='local')), \
                    contextlib.redirect_stdout(out), patch('sys.stdin', io.TextIOWrapper(io.BytesIO(data))):
                self.assertEqual(cli.main(['--state', str(self.state), *args]), 0, out.getvalue())
            return json.loads(out.getvalue())
        rid = invoke('add-link', '--dir', self.dest, '--reserve-bytes', '4096', '--key', 'one')['request_id']
        self.a.deliver_link.side_effect = links.NotBound
        self.assertEqual(self.q.tick(self.a, dispatch=True)['state'], 'failed')
        self.assertFalse(invoke('retry-link', rid, '--key', 'two')['reused'])
        self.assertTrue(invoke('retry-link', rid, '--key', 'two')['reused'])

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
        rows = [(n, 2, 0, json.dumps(dict(url=url, download_path=self.dest)), 0, None, None)
                for n, url in enumerate([_ed2k(), _ed2k()*2, _magnet()], 1)]
        with patch.object(t, '_read_tasks', return_value=rows):
            items = t.snapshot()
        self.assertEqual([x['eligible'] for x in items], [True, False, False])
        self.assertEqual(items[0]['btih'], items[1]['btih'])
        self.assertEqual(items[0]['link_size'], 2048)

    @contextlib.contextmanager
    def _bridge(self, outcome='awaiting_confirmation:followup_window', timeout=0):
        t = Thunder(self.state, wait_timeout=timeout, poll_interval=0)
        t.allow_links = True
        prior = dict(LastSavePath=dict(present=True, value='/old'))
        with patch.object(t, 'preflight'), patch.object(t, '_link_pref', return_value='/fixed'), \
                patch.object(t, '_read_prefs', return_value=prior), patch.object(t, '_read_tasks'), \
                patch('thunderctl.adapter.subprocess.run') as helper:
            helper.return_value.stdout = outcome
            yield t, helper
            helper.assert_called_once()

    def _bt_row(self, task=7, **changes):
        params = dict(download_path=self.dest, info_hash=links.inspect(_magnet())['identity'], select_set=[0])
        params.update(changes)
        return task, 1, 1, json.dumps(params), 0, None, None

    def test_followup_waits_for_bt_metadata_then_commits_and_cleans(self):
        rid = self.q.enqueue_link(_magnet(), self.dest, 'key')['request_id']
        with self._bridge(timeout=1) as (t, helper):
            url_only = self._bt_row(url=_magnet(), info_hash=None, select_set=[])
            t._read_tasks.side_effect = [[], [url_only], [self._bt_row()], [self._bt_row()]]
            self.assertEqual(self.q.tick(t, dispatch=True)['task_id'], 7)
            self.assertEqual(t._read_tasks.call_count, 4)
            self.assertFalse(t._recovery_path().exists())
            self.assertEqual(self.q.get(rid)['state'], 'confirmed')
            self.assertIsNone(self.q.tick(t, dispatch=True))

    def test_followup_without_unique_evidence_retains_journal_even_after_reconcile(self):
        rid = self.q.enqueue_link(_magnet(), self.dest, 'key')['request_id']
        with self._bridge() as (t, helper):
            both = [self._bt_row(), self._bt_row(8)]
            t._read_tasks.side_effect = [[], both, both, [self._bt_row()]]
            self.assertEqual(self.q.tick(t, dispatch=True)['state'], 'unknown')
            self.assertTrue(t._recovery_path().exists())
            self.assertIsNone(self.q.tick(t, dispatch=True))
            self.assertEqual(self.q.reconcile(rid, t)['task_id'], 7)
            self.assertTrue(t._recovery_path().exists())

    def test_followup_with_no_task_never_repeats_or_clears(self):
        self.q.enqueue_link(_magnet(), self.dest, 'key')
        self.q.enqueue_link(_ed2k(), self.dest + '-next', 'next')
        with self._bridge() as (t, helper):
            t._read_tasks.return_value = []
            self.assertEqual(self.q.tick(t, dispatch=True)['state'], 'unknown')
            self.assertIsNone(Queue(self.state, self.roots, probe=self.probe).tick(t, dispatch=True))
            self.assertEqual(self.q.lookup('next')['state'], 'queued')
            self.assertTrue(t._recovery_path().exists())

    def test_followup_conflict_after_commit_stops_without_changing_receipt(self):
        self.q.enqueue_link(_magnet(), self.dest, 'key')
        with self._bridge() as (t, helper):
            t._read_tasks.side_effect = [[], [self._bt_row()], [self._bt_row()]]
            t._link_pref.side_effect = ['/fixed', '/fixed', '/user-change']
            with self.assertRaisesRegex(RuntimeError, 'preferences changed'):
                self.q.tick(t, dispatch=True)
            self.assertEqual(self.q.lookup('key')['task_id'], 7)
            self.assertTrue(t._recovery_path().exists())

    def test_replaced_journal_is_not_removed_by_confirmation(self):
        self.q.enqueue_link(_magnet(), self.dest, 'key')
        with self._bridge() as (t, helper):
            def after_press():
                yield []
                yield [self._bt_row()]
                other = self.state / 'replacement'
                other.write_text('{}')
                other.replace(t._recovery_path())
                yield [self._bt_row()]
            t._read_tasks.side_effect = after_press()
            with self.assertRaisesRegex(RuntimeError, 'journal changed'):
                self.q.tick(t, dispatch=True)
            self.assertEqual(self.q.lookup('key')['task_id'], 7)
            self.assertEqual(t._recovery_path().read_text(), '{}')

    def test_failed_observation_still_checks_preferences_and_retains_journal(self):
        self.q.enqueue_link(_magnet(), self.dest, 'key')
        with self._bridge() as (t, helper):
            t._read_tasks.side_effect = [[], RuntimeError('unavailable')]
            self.assertEqual(self.q.tick(t, dispatch=True)['state'], 'unknown')
            self.assertEqual(t._read_prefs.call_count, 2)
            self.assertTrue(t._recovery_path().exists())

    def test_only_post_press_followup_can_use_initial_match(self):
        self.q.enqueue_link(_magnet(), self.dest, 'key')
        with self._bridge('awaiting_confirmation:button_unverified') as (t, helper):
            t._read_tasks.side_effect = [[], [self._bt_row()]]
            self.assertEqual(self.q.tick(t, dispatch=True)['state'], 'unknown')
            self.assertEqual(t._read_tasks.call_count, 1)
            self.assertTrue(t._recovery_path().exists())

    def test_native_pre_input_block_is_unsent_and_clean(self):
        self.q.enqueue_link(_magnet(), self.dest, 'key')
        with self._bridge('blocked_before_click:existing_window') as (t, helper):
            t._read_tasks.return_value = []
            self.assertEqual(self.q.tick(t, dispatch=True)['state'], 'failed')
            self.assertFalse(t._recovery_path().exists())

    def test_aich_is_preserved_for_delivery_and_plain_id_blocks_duplicates(self):
        link = _ed2k(suffix='h=' + 'ABCD2345' * 4 + '|/')
        self.q.enqueue_link(link, self.dest, 'key')
        with self.assertRaises(ValueError):
            self.q.enqueue_link(_ed2k(), self.dest + '-next', 'next')
        with self._bridge('button_dispatched:official_verification_required') as (t, helper):
            row = (9, 2, 1, json.dumps(dict(url=link, download_path=self.dest)), 0, None, None)
            t._read_tasks.side_effect = [[], [row], [row]]
            self.assertEqual(self.q.tick(t, dispatch=True)['task_id'], 9)
            self.assertEqual(json.loads(helper.call_args.kwargs['input'])['url'], link)
            self.assertFalse(t._recovery_path().exists())

    def test_ed2k_size_mismatch_does_not_clear_even_on_normal_press(self):
        self.q.enqueue_link(_ed2k(), self.dest, 'key')
        with self._bridge('button_dispatched:official_verification_required') as (t, helper):
            row = (9, 2, 1, json.dumps(dict(url=_ed2k(size='99'), download_path=self.dest)), 0, None, None)
            t._read_tasks.side_effect = [[], [row], [row]]
            self.assertEqual(self.q.tick(t, dispatch=True)['state'], 'unknown')
            self.assertTrue(t._recovery_path().exists())

    def test_last_path_guard(self):
        t = Thunder(self.state)
        prior = dict(present=True, value='/previous')
        data = dict(link_original='/fixed', last_original=prior, destination=self.dest)
        def prefs(value):
            return dict(LastSavePath=dict(present=True, value=value))
        with patch.object(t, '_link_pref', return_value='/fixed'), patch.object(t, '_run_helper') as run, \
                patch.object(t, '_read_prefs', side_effect=[prefs('/user'), prefs(self.dest),
                             prefs(self.dest), prefs('/previous'), prefs(self.dest), prefs(self.dest)]):
            self.assertEqual(t._recover_link(data, True), 'conflict')
            self.assertEqual(t._recover_link(data, False), 'restore_needed')
            run.assert_not_called()
            self.assertEqual(t._recover_link(data, True), 'already_restored')
            self.assertEqual(run.call_args.args[0][-1], 'restore-last')
            self.assertEqual(run.call_args.kwargs['stdin_obj'], dict(expected=self.dest, original='/previous'))
            self.assertEqual(t._recover_link(data, True), 'conflict')

    def test_interrupt_after_binding_preserves_last_path(self):
        t = Thunder(self.state)
        t.allow_links = True
        prior = dict(present=False, value=None)
        with patch.object(t, 'preflight'), patch.object(t, '_link_pref', return_value='/fixed'), \
                patch.object(t, '_read_prefs', return_value={'LastSavePath': prior}), \
                patch('thunderctl.adapter.subprocess.run') as run:
            run.return_value.stdout = 'unknown:followup_window'
            with self.assertRaisesRegex(RuntimeError, 'not verified'):
                t.deliver_link(_ed2k(), self.dest)
            self.assertEqual(json.loads(t._recovery_path().read_text())['last_original'], prior)

    def test_interruption_leaves_journal_without_link(self):
        t = Thunder(self.state)
        t.allow_links = True
        with patch.object(t, 'preflight'), patch.object(t, '_link_pref', return_value='/initial'), \
                patch.object(t, '_read_prefs', return_value={'LastSavePath': dict(present=False)}), \
                patch('thunderctl.adapter.subprocess.run', side_effect=TimeoutError) as run:
            with self.assertRaises(TimeoutError):
                t.deliver_link(_ed2k(), self.dest)
            self.assertNotIn(_ed2k(), str(run.call_args.args))
        self.assertNotIn(_ed2k(), t._recovery_path().read_text())
        with patch.object(t, '_check_no_legacy_agent'), patch.object(t, '_check_version'), \
                patch.object(t, '_read_prefs', return_value={'LastSavePath': dict(present=False)}), \
                patch.object(t, '_check_session'), patch.object(t, '_link_pref', side_effect=['/other', '/initial']):
            self.assertEqual(t.recover(apply=True), 'conflict')
            self.assertEqual(t.recover(apply=True), 'resolved')
