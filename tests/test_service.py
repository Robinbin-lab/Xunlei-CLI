"""Only temporary states, fake volumes and a fake login folder. No launchctl."""
import contextlib
import io
import json
import os
from pathlib import Path
import plistlib
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_install import installer, _make_synthetic_repo
from thunderctl import cli, config, demo, queue, service, storage


def flags(**overrides):
    return SimpleNamespace(**{**dict(managed=True, enable_dispatch=False, enable_links=False,
                                     accept_backlog=False), **overrides})


class ServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.state, self.root = self.base / 'state', self.base / 'data'
        self.root.mkdir()
        self.probe = lambda path: dict(uuid='TEST', mount_path=str(self.root), read_only=False)
        config.initialize(self.state, str(self.root), probe=self.probe)
        self.cfg = config.load(self.state)
        for cm in (patch.dict(os.environ, HOME=str(self.base)), patch.object(storage, 'volume', self.probe)):
            cm.start()
            self.addCleanup(cm.stop)

    def invoke(self, *args, ok=True):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(['--state', str(self.state), *args]), 0 if ok else 1)
        self.assertNotIn(self.cfg['token'], out.getvalue())
        return json.loads(out.getvalue())

    def test_initial_status_never_creates_a_database_or_probes_a_port(self):
        with patch.object(cli, '_request_json', side_effect=AssertionError):
            data = self.invoke('service', 'status')
            self.assertFalse(data['running'])
            self.assertEqual(data['login'], 'unavailable')
            self.assertEqual(sum(data['queue_counts'].values()), 0)
            self.assertEqual(self.invoke('service', 'pending')['pending'], [])
            self.assertTrue(self.invoke('config', '--check')['roots_ready'])
            self.assertNotIn(str(self.base), json.dumps(data))
        self.assertEqual(list(self.state.iterdir()), [self.state / 'config.json'])

    def test_guarding_state_and_unrecognized_locks(self):
        with service.guard(self.state):
            self.assertEqual(self.invoke('service', 'restart', ok=False)['error'], 'service_busy')
            self.assertEqual(self.invoke('config', '--rotate-token', ok=False)['error'], 'service_busy')
        fd = cli._acquire_instance_lock(self.state)
        try:
            self.assertEqual(self.invoke('service', 'stop', ok=False)['error'], 'service_busy')
            self.invoke('backup', str(self.base / 'copy'), ok=False)
            self.assertFalse((self.base / 'copy').exists())
            service.publish(fd, self.state, self.cfg['port'], flags(managed=False))
            self.assertFalse(self.invoke('service', 'status')['managed'])
            self.assertEqual(self.invoke('service', 'stop', ok=False)['error'], 'not_our_worker')
            with patch.object(service, 'BASE', self.root):
                marker = service.publish(fd, self.state, self.cfg['port'], flags())
            self.assertFalse(self.invoke('service', 'status')['same_installation'])
            self.assertEqual(self.invoke('service', 'stop', ok=False)['error'], 'not_our_worker')
            self.assertFalse(marker.exists())
        finally:
            cli._release_instance_lock(fd)
        self.assertFalse(self.invoke('service', 'status')['running'])
        self.assertFalse(self.invoke('service', 'stop')['running'])

    def test_no_service_side_effects_on_unsafe_flags_or_paths(self):
        with patch.object(service, '_start', side_effect=AssertionError), \
                patch.object(service, '_login', side_effect=AssertionError):
            for args in [('install',), ('uninstall',), ('start', '--enable-links'), ('start', '--accept-backlog'),
                         ('start', '--enable-dispatch'), ('restart', '--enable-dispatch'), ('stop', '--enable-links')]:
                self.invoke('service', *args, ok=False)
            self.root.rmdir()
            self.assertEqual(self.invoke('service', 'start', ok=False)['error'], 'roots_unavailable')
            self.assertFalse(self.invoke('config', '--check', ok=False)['roots_ready'])
            self.assertFalse(self.root.exists())

    def test_authenticated_requests_reject_wrong_port_installation_or_generation(self):
        port = self.cfg['port']
        fd = cli._acquire_instance_lock(self.state)
        try:
            with patch.object(cli.http.client, 'HTTPConnection') as factory:
                conn = factory.return_value
                service.publish(fd, self.state, port + 1, flags())
                self.assertEqual(self.invoke('status', '42', ok=False)['error'], 'service_mismatch')
                with patch.object(service, 'BASE', self.root):
                    service.publish(fd, self.state, port, flags())
                self.assertEqual(self.invoke('lookup', '--key', 'example', ok=False)['error'], 'service_mismatch')
                conn.connect.assert_not_called()
                service.publish(fd, self.state, port, flags())
                conn.connect.side_effect = lambda: service.publish(fd, self.state, port, flags())
                self.assertEqual(self.invoke('status', '42', ok=False)['error'], 'service_mismatch')
                conn.connect.assert_called_once()
                conn.request.assert_not_called()
        finally:
            cli._release_instance_lock(fd)
        self.assertEqual(self.invoke('status', '42', ok=False)['error'], 'service_mismatch')

    def test_review_queue_before_dispatch_and_never_resend_unknown(self):
        q = queue.Queue(self.state, self.cfg['roots'], probe=self.probe)
        rid = q.enqueue(demo._synthetic_v1_torrent(), str(self.root / 'one'), 'private-key')['request_id']
        data = self.invoke('service', 'pending')
        self.assertEqual(data['pending'][0]['request_id'], rid)
        self.assertNotIn('private-key', json.dumps(data))
        self.assertNotIn('raw_bytes', json.dumps(data))
        opts = flags(enable_dispatch=True)
        with self.assertRaisesRegex(service.ServiceError, 'backlog_review_required'):
            service.preflight(self.state, self.cfg, opts)
        opts.accept_backlog = True
        service.preflight(self.state, self.cfg, opts)
        with q._connect() as db:
            db.execute("UPDATE requests SET kind='ed2k'")
            with self.assertRaisesRegex(service.ServiceError, 'queued_links_disabled'):
                service.preflight(self.state, self.cfg, opts)
            opts.enable_links = True
            service.preflight(self.state, self.cfg, opts)
            db.execute("UPDATE requests SET state='unknown'")
        db.close()
        with self.assertRaisesRegex(service.ServiceError, 'unresolved_delivery'):
            service.preflight(self.state, self.cfg, opts)
        service.preflight(self.state, self.cfg, flags())
        self.assertEqual(self.invoke('service', 'status')['queue_counts']['unknown'], 1)
        self.assertFalse((self.root / 'one').exists())

    def test_private_login_is_opt_in_queue_only_and_owner_checked(self):
        prefix = self.base / 'install path'
        repo = _make_synthetic_repo(self.base / 'repo')
        installer.install(repo, prefix)
        login = self.base / 'Library/LaunchAgents' / (service.LABEL + '.plist')
        (self.base / 'Library').mkdir()
        with patch.object(config, 'DEFAULT_STATE', self.state), \
                patch.object(service, 'BASE', prefix / 'libexec/thunderctl'), \
                patch.object(service.subprocess, 'Popen', side_effect=AssertionError):
            self.assertEqual(service._login(self.state), 'not_installed')
            self.assertFalse(login.exists())
            for _ in range(2):
                self.assertEqual(service._login(self.state, 'install'), 'installed')
            raw = login.read_bytes()
            plist = plistlib.loads(raw)
            self.assertEqual(plist['ProgramArguments'], [str(prefix / 'bin/thunderctl'), 'serve', '--managed'])
            self.assertFalse(plist['KeepAlive'])
            self.assertTrue(plist['RunAtLoad'])
            self.assertNotIn(self.cfg['token'].encode(), raw)
            self.assertEqual(login.stat().st_mode & 0o777, 0o600)
            with self.assertRaisesRegex(installer.InstallError, 'service uninstall'):
                installer.uninstall(prefix)
            login.write_bytes(b'foreign')
            for action in ('install', 'uninstall'):
                with self.assertRaisesRegex(service.ServiceError, 'login_conflict'):
                    service._login(self.state, action)
                self.assertEqual(login.read_bytes(), b'foreign')
            login.write_bytes(raw)
            self.assertEqual(service._login(self.state, 'uninstall'), 'not_installed')
            self.assertFalse(login.exists())
            self.assertTrue(installer.uninstall(prefix)['ok'])

    def test_busy_prefix_blocks_upgrade_and_removal_and_manifest_check_detects_edits(self):
        prefix = self.base / 'prefix'
        repo = _make_synthetic_repo(self.base / 'repo')
        installer.install(repo, prefix)
        with service.guard(prefix / 'libexec/thunderctl', shared=True):
            with self.assertRaisesRegex(installer.InstallError, 'busy'):
                installer.install(repo, prefix)
            with self.assertRaisesRegex(installer.InstallError, 'busy'):
                installer.uninstall(prefix)
        self.assertTrue(installer.verify(prefix)['ok'])
        launcher = prefix / 'bin/thunderctl'
        launcher.chmod(0o644)
        with self.assertRaises(installer.InstallError):
            installer.verify(prefix)
        launcher.chmod(0o755)
        launcher.write_bytes(b'not a launcher')
        with self.assertRaises(installer.InstallError):
            installer.verify(prefix)
        with patch.object(service, 'BASE', prefix / 'libexec/thunderctl'):
            with self.assertRaisesRegex(service.ServiceError, 'installation_required'):
                service.launcher()
