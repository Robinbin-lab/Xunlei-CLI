"""Read-only receipt recovery and polling contracts."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from thunderctl import api, cli, storage
from thunderctl.queue import Queue
from test_queue import FakeAdapter, _make_torrent
from worker_fixture import publish_endpoint

RID = 'b' * 32


class Tracking(unittest.TestCase):
    def setUp(self):
        self.cfg = {'port': 0, 'token': 'synthetic-secret'}
        mock = patch.object(cli.config, 'load', return_value=self.cfg)
        mock.start()
        self.addCleanup(mock.stop)

    def invoke(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(list(args))
        for value in ('synthetic-secret', 'opaque-key', 'sensitive'):
            self.assertNotIn(value, out.getvalue())
        return code, json.loads(out.getvalue())

    def test_lookup_and_wait_over_loopback(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            root = base / 'test'
            root.mkdir()
            probe = lambda _: dict(uuid='volume', mount_path=str(root), read_only=False)
            q = Queue(base/'state', [storage.pin_root(str(root), probe)], probe=probe)
            adapter = FakeAdapter()
            srv = api.make_server(base/'state', q, adapter, self.cfg['token'], 0, dispatch=False)
            self.cfg['port'] = srv.server_address[1]
            release = publish_endpoint(base/'state', self.cfg['port'])
            thread = threading.Thread(target=srv.serve_forever, args=(.02,))
            thread.start()
            try:
                selector = ('--state', str(base/'state'))
                lookup = (*selector, 'lookup','--key','opaque-key')
                self.assertEqual(self.invoke(*lookup)[1]['error'], 'not_found')
                self.assertIsNone(q.tick(adapter, dispatch=True))
                rid = q.enqueue(_make_torrent(b'test')[0], str(root/'task'), 'opaque-key')['request_id']
                code, data = self.invoke(*lookup)
                self.assertEqual((code,data['request_id'],data['state']), (0,rid,'queued'))
                for token, payload, status in [(None,{},401), (self.cfg['token'],{'idempotency_key':' '},400)]:
                    self.assertEqual(cli._request_json(self.cfg['port'],'POST','/v1/lookup',token=token,
                                                       state=base/'state',body=payload)[0],status)
                with patch.object(cli.time,'sleep',side_effect=lambda _: q.tick(adapter,dispatch=True)):
                    code, data = self.invoke(*selector, 'wait',rid)
                self.assertEqual((code,data['task_id']), (0,101))
                self.assertEqual(self.invoke(*lookup)[1]['task_id'],101)
                self.assertEqual(len(adapter.deliver_calls),1)
            finally:
                srv.shutdown()
                srv.server_close()
                release()
                thread.join()

    def test_terminal_or_invalid_receipts_stop_once(self):
        for state, task, code in [('unknown',None,4),('failed',None,4),('confirmed',True,1),('queued',5,1),('confirmed',12,0)]:
            receipt = dict(schema_version=1,ok=True,request_id=RID,state=state,task_id=task,extra='sensitive')
            with patch.object(cli,'_request_json',return_value=(200,receipt)) as req:
                self.assertEqual(self.invoke('wait',RID)[0],code)
                self.assertEqual(req.call_count,1)
                self.assertEqual(req.call_args.args[1],'GET')

    def test_timeout_preserves_original_id(self):
        data = dict(schema_version=1,ok=True,request_id=RID,state='queued',task_id=None)
        with patch.object(cli,'_request_json',return_value=(200,data)) as req, patch.object(cli.time,'monotonic',side_effect=[0,0,1,1]):
            code, res = self.invoke('wait',RID,'--timeout','1')
            self.assertEqual((code,res['request_id'],res['state'],req.call_count),(3,RID,'queued',1))

    def test_wrong_receipt_is_not_confirmation(self):
        data = dict(schema_version=1,ok=True,request_id='a'*32,state='confirmed',task_id=8)
        with patch.object(cli,'_request_json',return_value=(200,data)):
            code, res = self.invoke('wait',RID)
            self.assertEqual((code,res['request_id'],res['task_id']),(1,RID,None))
