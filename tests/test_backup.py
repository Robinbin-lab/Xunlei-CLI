"""Unit tests for offline private backup creation and verification."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from thunderctl import backup, config


def _fake_probe(mount: Path):
    def _probe(_path: Path) -> dict:
        return {
            "uuid": "TEST-VOLUME-UUID-1234",
            "read_only": False,
            "mount_path": str(mount),
        }

    return _probe


def _create_sqlite_db(path: Path, *, wal: bool = False) -> None:
    with contextlib.closing(sqlite3.connect(str(path), isolation_level=None)) as conn:
        if wal:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute(
            "CREATE TABLE requests (id INTEGER PRIMARY KEY, request_id TEXT NOT NULL UNIQUE)"
        )
        conn.execute("INSERT INTO requests (request_id) VALUES ('req-001')")
        if wal:
            conn.execute("INSERT INTO requests (request_id) VALUES ('req-wal-002')")
    os.chmod(path, 0o600)


def _rewrite_manifest_entry(dest: Path, rel: str) -> None:
    manifest_path = dest / backup.MANIFEST_FILENAME
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw = (dest / rel).read_bytes()
    data["files"][rel] = {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
    }
    manifest_path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(manifest_path, 0o600)


class BackupTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name).resolve()
        self.state = self.base / "state"
        self.root = self.base / "Downloads"
        self.root.mkdir(mode=0o755)
        config.initialize(self.state, str(self.root), probe=_fake_probe(self.base))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_minimal_backup_and_verify(self) -> None:
        dest = self.base / "bak-minimal"
        result = backup.create(self.state, dest)

        cfg_size = (self.state / "config.json").stat().st_size
        self.assertEqual(set(result.keys()), {"files", "bytes"})
        self.assertIs(type(result["files"]), int)
        self.assertIs(type(result["bytes"]), int)
        self.assertEqual(result, {"files": 1, "bytes": cfg_size})

        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((dest / "config.json").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((dest / backup.MANIFEST_FILENAME).stat().st_mode), 0o600)
        self.assertFalse((dest / "torrents").exists())

        manifest_raw = (dest / backup.MANIFEST_FILENAME).read_text(encoding="utf-8")
        token = config.load(self.state)["token"]
        self.assertNotIn(token, manifest_raw)
        self.assertNotIn(str(self.base), manifest_raw)

        verified = backup.verify(dest)
        self.assertEqual(verified, result)

    def test_full_backup_excludes_runtime_files(self) -> None:
        _create_sqlite_db(self.state / "queue.db")
        recovery_path = self.state / "adapter-recovery.json"
        recovery_path.write_text('{"pending": []}\n', encoding="utf-8")
        os.chmod(recovery_path, 0o600)

        torrents = self.state / "torrents"
        torrents.mkdir(mode=0o700)
        tid = "0123456789abcdef0123456789abcdef"
        torrent_file = torrents / f"{tid}.torrent"
        torrent_file.write_bytes(b"d4:infod4:name4:testee")
        os.chmod(torrent_file, 0o600)

        runtime_names = ('serve.lock', '.dispatch.lock', '.stop-' + 'a' * 32)
        for runtime_name in runtime_names:
            p = self.state / runtime_name
            p.write_text("runtime\n", encoding="utf-8")
            os.chmod(p, 0o600)

        dest = self.base / "bak-full"
        result = backup.create(self.state, dest)

        self.assertEqual(result["files"], 4)
        self.assertGreater(result["bytes"], 0)
        self.assertEqual(backup.verify(dest), result)

        self.assertEqual(stat.S_IMODE((dest / "torrents").stat().st_mode), 0o700)
        for rel in ("config.json", "queue.db", "adapter-recovery.json", f"torrents/{tid}.torrent"):
            self.assertEqual(stat.S_IMODE((dest / rel).stat().st_mode), 0o600)

        for runtime_name in runtime_names:
            self.assertFalse((dest / runtime_name).exists())

        with contextlib.closing(sqlite3.connect(str(dest / "queue.db"))) as conn:
            rows = conn.execute("SELECT request_id FROM requests ORDER BY id").fetchall()
        self.assertEqual(rows, [("req-001",)])

    def test_unfinished_snapshot_cannot_be_opened_as_a_working_state(self):
        dest = self.base / 'interrupted'
        original = backup._digest

        def interrupt(source, copy_to=None):
            result = original(source, copy_to)
            if copy_to == dest / config.CONFIG_FILENAME:
                with self.assertRaises(config.ConfigError):
                    config.load(dest)
                with self.assertRaises(backup.BackupError):
                    backup.verify(dest)
                raise OSError('simulated interruption')
            return result

        with patch.object(backup, '_digest', side_effect=interrupt), self.assertRaises(backup.BackupError):
            backup.create(self.state, dest)
        self.assertFalse(dest.exists())
        self.assertTrue(config.load(self.state))

    def test_snapshot_must_not_pollute_another_state_or_snapshot(self):
        other = self.base / 'other'
        config.initialize(other, str(self.root), probe=_fake_probe(self.base))
        snap = self.base / 'first'
        receipt = backup.create(self.state, snap)
        with patch.object(config, 'DEFAULT_STATE', self.base / 'account'):
            for bad in (other / 'nested', snap / 'nested', config.DEFAULT_STATE):
                with self.assertRaises(backup.BackupError):
                    backup.create(self.state, bad)
                self.assertFalse(bad.exists())
        self.assertEqual(backup.verify(snap), receipt)

    def test_restore_is_isolated_and_never_reuses_credentials(self):
        from thunderctl import demo, queue
        cfg = config.load(self.state)
        q = queue.Queue(self.state, cfg['roots'], probe=_fake_probe(self.base))
        rid = q.enqueue(demo._synthetic_v1_torrent(), str(self.root / 'one'), 'key')['request_id']
        dest, target = self.base / 'snapshot', self.base / 'copy'
        before = backup.create(self.state, dest)
        with self.assertRaises(config.ConfigError):
            config.load(dest)
        with patch.object(config, 'DEFAULT_STATE', self.base / 'account'):
            for bad in (config.DEFAULT_STATE, dest / 'nested', self.root / 'backup', self.state, self.state / 'bad'):
                with self.assertRaises(backup.BackupError):
                    backup.restore(dest, bad, 22222)
        with self.assertRaises(backup.BackupError):
            backup.restore(dest, target, cfg['port'])
        self.assertFalse(target.exists())
        self.assertFalse(backup.restore(dest, target, 22222)['dispatch_enabled'])
        restored = config.load(target)
        self.assertNotEqual(restored['token'], cfg['token'])
        self.assertEqual((restored['port'], restored['roots']), (22222, cfg['roots']))
        self.assertEqual(queue.pending(target)[0]['request_id'], rid)
        self.assertEqual(queue.pending(target), queue.pending(self.state))
        self.assertEqual(backup.verify(dest), before)
        self.assertFalse((self.root / 'one').exists())
        with self.assertRaises(backup.BackupError):
            backup.restore(dest, target, 22223)

    def test_empty_torrents_dir_is_omitted_in_backup(self) -> None:
        (self.state / "torrents").mkdir(mode=0o700)
        dest = self.base / "bak-empty-torrents"
        result = backup.create(self.state, dest)
        self.assertEqual(result["files"], 1)
        self.assertFalse((dest / "torrents").exists())
        self.assertEqual(backup.verify(dest), result)

    def test_sqlite_wal_backup_captures_uncheckpointed_frames(self) -> None:
        db_path = self.state / "queue.db"
        _create_sqlite_db(db_path, wal=True)
        wal_path = self.state / "queue.db-wal"

        with contextlib.closing(sqlite3.connect(str(db_path), isolation_level=None)) as hold:
            hold.execute("PRAGMA wal_autocheckpoint=0")
            hold.execute("INSERT INTO requests (request_id) VALUES ('req-wal-003')")
            self.assertTrue(wal_path.is_file())

            dest = self.base / "bak-wal"
            result = backup.create(self.state, dest)

        self.assertEqual(result["files"], 2)
        self.assertFalse((dest / "queue.db-wal").exists())
        self.assertFalse((dest / "queue.db-shm").exists())
        self.assertEqual(backup.verify(dest), result)

        with contextlib.closing(sqlite3.connect(str(dest / "queue.db"))) as conn:
            rows = conn.execute("SELECT request_id FROM requests ORDER BY id").fetchall()
        self.assertEqual(rows, [("req-001",), ("req-wal-002",), ("req-wal-003",)])

    def test_destination_validation_rejections(self) -> None:
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, Path("relative-bak"))

        with self.assertRaises(backup.BackupError):
            backup.create(self.state, Path(f"{self.base}/sub/../bak"))

        with self.assertRaises(backup.BackupError):
            backup.create(self.state, self.base / "missing-parent" / "bak")

        existing = self.base / "existing"
        existing.mkdir()
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, existing)
        self.assertTrue(existing.is_dir())

        existing_file = self.base / "existing-file"
        existing_file.write_text("keep", encoding="utf-8")
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, existing_file)
        self.assertEqual(existing_file.read_text(encoding="utf-8"), "keep")

        real_parent = self.base / "real-parent"
        real_parent.mkdir()
        link_parent = self.base / "link-parent"
        link_parent.symlink_to(real_parent)
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, link_parent / "bak")

        broken_link = self.base / "broken-dest"
        broken_link.symlink_to(self.base / "nowhere")
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, broken_link)

    def test_overlap_checks_case_and_unicode(self) -> None:
        # State overlaps (exact, child, ancestor, case-variant).
        for bad in (self.state, self.state / "bak", self.base):
            with self.assertRaises(backup.BackupError):
                backup.create(self.state, bad)

        upper_state = self.base / "STATE"
        upper_state.mkdir(exist_ok=True)
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, upper_state / "bak")

        # Root overlaps (exact, child, case-variant).
        for bad in (self.root, self.root / "bak"):
            with self.assertRaises(backup.BackupError):
                backup.create(self.state, bad)

        lower_root = self.base / "downloads"
        lower_root.mkdir(exist_ok=True)
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, lower_root / "bak")

        # Unicode NFC vs NFD root overlap.
        uni_state = self.base / "uni-state"
        uni_root_nfc = self.base / "Caf\u00e9"
        uni_root_nfc.mkdir(mode=0o755)
        config.initialize(uni_state, str(uni_root_nfc), probe=_fake_probe(self.base))

        uni_root_nfd = self.base / "Cafe\u0301"
        uni_root_nfd.mkdir(exist_ok=True)
        with self.assertRaises(backup.BackupError):
            backup.create(uni_state, uni_root_nfd / "bak")

        # Sibling with shared prefix is allowed.
        sibling = self.base / "state-backup"
        result = backup.create(self.state, sibling)
        self.assertEqual(result["files"], 1)

    def test_state_pollution_links_and_corrupt_db_rejected(self) -> None:
        # Extra file pollution.
        extra = self.state / "extra.txt"
        extra.write_text("junk", encoding="utf-8")
        dest = self.base / "bak-extra"
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, dest)
        self.assertFalse(dest.exists())
        extra.unlink()

        # Unexpected directory.
        subdir = self.state / "misc"
        subdir.mkdir()
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, dest)
        subdir.rmdir()

        # Symlink at excluded runtime name is still rejected.
        bad_lock = self.state / "serve.lock"
        bad_lock.symlink_to(self.state / "config.json")
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, dest)
        bad_lock.unlink()

        # Hard link in state is rejected.
        outside = self.base / "outside.json"
        outside.write_text("{}", encoding="utf-8")
        hardlinked = self.state / "adapter-recovery.json"
        os.link(outside, hardlinked)
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, dest)
        hardlinked.unlink()

        # Non-regular FIFO in state is rejected without blocking.
        fifo = self.state / "adapter-recovery.json"
        os.mkfifo(fifo)
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, dest)
        fifo.unlink()

        # Orphan SQLite sidecar without queue.db is rejected.
        orphan_wal = self.state / "queue.db-wal"
        orphan_wal.write_bytes(b"wal")
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, dest)
        orphan_wal.unlink()

        # Invalid torrent filename and symlink in torrents/.
        torrents = self.state / "torrents"
        torrents.mkdir(mode=0o700)
        bad_torrent = torrents / "UPPER0123456789ABCDEF0123456789A.torrent"
        bad_torrent.write_bytes(b"data")
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, dest)
        bad_torrent.unlink()

        link_torrent = torrents / "0123456789abcdef0123456789abcdef.torrent"
        link_torrent.symlink_to(outside)
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, dest)
        link_torrent.unlink()

        # Corrupted queue.db rejected and partial destination cleaned up.
        bad_db = self.state / "queue.db"
        bad_db.write_bytes(b"not a sqlite database")
        os.chmod(bad_db, 0o600)
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, dest)
        self.assertFalse(dest.exists())

        # Empty 0-byte queue.db rejected.
        bad_db.write_bytes(b"")
        with self.assertRaises(backup.BackupError):
            backup.create(self.state, dest)
        self.assertFalse(dest.exists())

    def test_verify_detects_tampering_permissions_and_traversal(self) -> None:
        _create_sqlite_db(self.state / "queue.db")
        torrents = self.state / "torrents"
        torrents.mkdir(mode=0o700)
        tid = "abcdef0123456789abcdef0123456789"
        tfile = torrents / f"{tid}.torrent"
        tfile.write_bytes(b"d4:infod4:name4:testee")
        os.chmod(tfile, 0o600)

        dest = self.base / "bak-verify"
        expected = backup.create(self.state, dest)
        self.assertEqual(backup.verify(dest), expected)

        # Verify rejects relative path, .., and symlink destination.
        with self.assertRaises(backup.BackupError):
            backup.verify(Path("relative"))
        with self.assertRaises(backup.BackupError):
            backup.verify(Path(f"{self.base}/sub/../bak-verify"))
        link_dest = self.base / "bak-link"
        link_dest.symlink_to(dest)
        with self.assertRaises(backup.BackupError):
            backup.verify(link_dest)
        link_dest.unlink()

        # Directory and file permission checks.
        os.chmod(dest, 0o755)
        with self.assertRaises(backup.BackupError):
            backup.verify(dest)
        os.chmod(dest, 0o700)

        os.chmod(dest / "torrents", 0o755)
        with self.assertRaises(backup.BackupError):
            backup.verify(dest)
        os.chmod(dest / "torrents", 0o700)

        os.chmod(dest / "config.json", 0o644)
        with self.assertRaises(backup.BackupError):
            backup.verify(dest)
        os.chmod(dest / "config.json", 0o600)

        # Extra unlisted file rejected.
        extra = dest / "stray.txt"
        extra.write_text("x", encoding="utf-8")
        os.chmod(extra, 0o600)
        with self.assertRaises(backup.BackupError):
            backup.verify(dest)
        extra.unlink()

        # Checksum mismatch rejected.
        orig_torrent = (dest / "torrents" / f"{tid}.torrent").read_bytes()
        (dest / "torrents" / f"{tid}.torrent").write_bytes(b"tampered")
        os.chmod(dest / "torrents" / f"{tid}.torrent", 0o600)
        with self.assertRaises(backup.BackupError):
            backup.verify(dest)
        (dest / "torrents" / f"{tid}.torrent").write_bytes(orig_torrent)
        os.chmod(dest / "torrents" / f"{tid}.torrent", 0o600)
        self.assertEqual(backup.verify(dest), expected)

        # Path traversal in manifest rejected.
        manifest_path = dest / backup.MANIFEST_FILENAME
        orig_manifest = manifest_path.read_text(encoding="utf-8")
        bad_manifest = json.loads(orig_manifest)
        bad_manifest["files"]["../escape.json"] = {
            "sha256": "0" * 64,
            "bytes": 1,
        }
        manifest_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
        os.chmod(manifest_path, 0o600)
        with self.assertRaises(backup.BackupError):
            backup.verify(dest)
        manifest_path.write_text(orig_manifest, encoding="utf-8")
        os.chmod(manifest_path, 0o600)

        # Invalid config.json rejected even when manifest checksum matches.
        orig_cfg = (dest / "config.json").read_bytes()
        (dest / "config.json").write_text('{"schema_version": 99}\n', encoding="utf-8")
        os.chmod(dest / "config.json", 0o600)
        _rewrite_manifest_entry(dest, "config.json")
        with self.assertRaises(backup.BackupError):
            backup.verify(dest)
        (dest / "config.json").write_bytes(orig_cfg)
        os.chmod(dest / "config.json", 0o600)
        _rewrite_manifest_entry(dest, "config.json")
        self.assertEqual(backup.verify(dest), expected)

        # Corrupted queue.db rejected even when manifest checksum matches.
        (dest / "queue.db").write_bytes(b"corrupted-db-content")
        os.chmod(dest / "queue.db", 0o600)
        _rewrite_manifest_entry(dest, "queue.db")
        with self.assertRaises(backup.BackupError):
            backup.verify(dest)


if __name__ == "__main__":
    unittest.main()
