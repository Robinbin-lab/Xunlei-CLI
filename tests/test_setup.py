import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from thunderctl import cli, config, storage
from thunderctl.adapter import Thunder


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.state, self.root = base / 'state', base / 'disk'
        self.root.mkdir()
        self.volume = dict(uuid='mock-volume', mount_path=str(self.root), read_only=False)

    def invoke(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = cli.main(['--state', str(self.state), *args])
        result = out.getvalue()
        return rc, result if '--text' in args else json.loads(result)

    def initialize(self):
        config.initialize(self.state, str(self.root), probe=lambda _: self.volume)

    def test_prompt_only_on_terminal(self):
        stdin = io.StringIO(str(self.root) + '\n')
        with patch('sys.stdin', stdin), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.invoke('init')[0], 1)
            self.assertEqual(stdin.tell(), 0)
            stdin.isatty = lambda: True
            with patch.object(config, 'pin_root', return_value=storage.pin_root(self.root, lambda _: self.volume)):
                self.assertEqual(self.invoke('init')[0], 0)
            self.assertEqual(self.invoke('init', '--root', str(self.root))[0], 1)

    def test_service_lock_and_port_change(self):
        self.initialize()
        before = config.load(self.state)
        fd = cli._acquire_instance_lock(self.state)
        try:
            self.assertEqual(self.invoke('config', '--port', '32123')[0], 1)
        finally:
            cli._release_instance_lock(fd)
        self.assertEqual(self.invoke('config', '--port', '0')[0], 1)
        self.assertEqual(config.load(self.state), before)
        rc, data = self.invoke('config', '--port', '32123')
        self.assertEqual((rc, data['port']), (0, 32123))
        self.assertNotIn('token', data)
        self.assertEqual(config.load(self.state), dict(before, port=32123))
        self.assertNotIn(before['token'], self.invoke('--text', 'config')[1])

    def test_diagnostics_separate_service_and_volume(self):
        self.initialize()
        with patch.object(Thunder, '_check_version'), patch.object(Thunder, '_check_session', side_effect=RuntimeError()), \
                patch.object(Thunder, '_check_no_legacy_agent'), patch.object(storage, 'volume', return_value=self.volume), \
                patch.object(cli, '_request_json', side_effect=cli.CliError()) as http:
            rc, result = self.invoke('doctor')
            http.assert_called_once_with(config.DEFAULT_PORT, 'GET', '/v1/health', timeout=2)
            self.assertEqual((rc, result['session_ready'], result['service_online'], result['dispatch_enabled']), (0, False, False, None))
            self.assertNotIn(str(self.root), str(result))
            self.assertNotIn(config.load(self.state)['token'], str(result))
            http.side_effect = None
            http.return_value = 200, dict(ok=True, dispatch_enabled=False)
            self.volume['uuid'] = 'replacement'
            rc, result = self.invoke('doctor')
            self.assertEqual((rc, result['roots_ready'], result['service_online'], result['dispatch_enabled']), (1, False, True, False))
            self.assertFalse((self.state / 'queue.db').exists())

    def test_missing_state_and_safe_argument_error(self):
        rc, error = self.invoke('doctor')
        self.assertEqual(rc, 1)
        self.assertIn('init --root', error['hint'])
        self.assertFalse(self.state.exists())
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            cli.main(['config', '--port', 'sensitive-value'])
        self.assertNotIn('sensitive-value', out.getvalue())
