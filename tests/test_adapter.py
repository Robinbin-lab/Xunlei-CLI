"""Unit tests for thunderctl.adapter using temporary DBs and mocks only."""

from __future__ import annotations

import json
import plistlib
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from thunderctl.adapter import Thunder


def _write_plist(path: Path, short_version: str = "5.80.8", build_version: str = "66675") -> None:
    with path.open("wb") as handle:
        plistlib.dump(
            {
                "CFBundleShortVersionString": short_version,
                "CFBundleVersion": build_version,
            },
            handle,
        )


def _create_db(path: Path, rows: list[tuple[int, int, int, str]]) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS etm_task (taskid INTEGER PRIMARY KEY, type INTEGER, state INTEGER, create_param TEXT, in_rubbish INTEGER DEFAULT 0, finish_time INTEGER, bt_task_info TEXT)"
        )
        conn.executemany("INSERT INTO etm_task (taskid, type, state, create_param) VALUES (?, ?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()


class FakeThunderEnv:
    """In-memory mock for runtime-helper, prefs-helper, and /usr/bin/open."""

    def __init__(self, db_path: Path, *, state_dir: Path) -> None:
        self.db_path = db_path
        self.state_dir = state_dir
        self.session: dict[str, object] = {
            "available": True,
            "on_console": True,
            "login_done": True,
            "thunder_running": True,
            "locked": False,
        }
        self.prefs: dict[str, dict[str, object]] = {
            "silentCreatingBTTask": {"present": True, "value": False},
            "LastSavePath": {"present": False, "value": None},
        }
        self.calls: list[tuple[str, object]] = []
        self.on_open = None
        self.on_after_write = None
        self.open_returncode = 0
        self.fail_restore_verify = False

    def __call__(self, cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        exe = Path(cmd[0]).name
        if exe == "thunder-runtime-helper" and cmd[1:] == ["session"]:
            self.calls.append(("session", None))
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(self.session), stderr="")

        if exe == "thunder-prefs-helper" and cmd[1:] == ["read"]:
            self.calls.append(("prefs_read", json.loads(json.dumps(self.prefs))))
            if self.fail_restore_verify and sum(1 for c in self.calls if c[0] == "prefs_write") >= 2:
                bad = json.loads(json.dumps(self.prefs))
                bad["silentCreatingBTTask"] = {"present": True, "value": True}
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(bad), stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(self.prefs), stderr="")

        if exe == "thunder-prefs-helper" and cmd[1:] == ["write"]:
            payload = json.loads(str(kwargs.get("input", "{}")))
            self.calls.append(("prefs_write", payload))
            self.prefs = json.loads(json.dumps(payload))
            if self.on_after_write is not None:
                self.on_after_write(self, payload)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        if cmd[0] == "/usr/bin/open":
            self.calls.append(("open", list(cmd)))
            if self.on_open is not None:
                self.on_open(self, cmd)
            return subprocess.CompletedProcess(cmd, self.open_returncode, stdout="", stderr="")

        raise AssertionError(f"unexpected command: {cmd}")


class ThunderAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.plist_path = self.root / "Info.plist"
        self.db_path = self.root / "etm_map.db"
        self.state_dir = self.root / "state"
        self.agents_dir = self.root / "LaunchAgents"
        self.agents_dir.mkdir(parents=True, exist_ok=True)
        self.torrent_path = self.root / "sample.torrent"
        self.torrent_path.write_bytes(b"d8:announce0:e")
        _write_plist(self.plist_path)
        _create_db(self.db_path, [])

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_adapter(self, **kwargs: object) -> Thunder:
        defaults: dict[str, object] = {
            "state": self.state_dir,
            "plist_path": self.plist_path,
            "db_path": self.db_path,
            "launch_agents_dir": self.agents_dir,
            "runtime_helper": self.root / "thunder-runtime-helper",
            "prefs_helper": self.root / "thunder-prefs-helper",
            "wait_timeout": 0.05,
            "poll_interval": 0.01,
        }
        defaults.update(kwargs)
        return Thunder(**defaults)  # type: ignore[arg-type]

    def test_init_has_no_side_effects(self) -> None:
        with mock.patch("thunderctl.adapter.subprocess.run") as run_mock, mock.patch(
            "thunderctl.adapter.sqlite3.connect"
        ) as sql_mock:
            missing_state = self.root / "uncreated-state"
            Thunder(state=missing_state)
            self.assertFalse(missing_state.exists())
            run_mock.assert_not_called()
            sql_mock.assert_not_called()

    def test_version_check_for_snapshot_and_status(self) -> None:
        _create_db(self.db_path, [(1, 1, 11, "{}")])
        adapter = self._make_adapter()

        _write_plist(self.plist_path, short_version="5.80.9", build_version="66675")
        with self.assertRaises(RuntimeError):
            adapter.snapshot()
        with self.assertRaises(RuntimeError):
            adapter.status(1)

        _write_plist(self.plist_path, short_version="5.80.8", build_version="66674")
        with self.assertRaises(RuntimeError):
            adapter.snapshot()
        with self.assertRaises(RuntimeError):
            adapter.status(1)

        self.plist_path.unlink()
        with self.assertRaises(RuntimeError):
            adapter.snapshot()

    def test_snapshot_readonly_and_association_rules(self) -> None:
        rows = [
            (
                1,
                1,
                11,
                json.dumps(
                    {
                        "info_hash": "ABCDEF0123456789ABCDEF0123456789ABCDEF01",
                        "download_path": "/example/Media/Done/",
                        "select_set": [0, 1],
                    }
                ),
            ),
            (
                2,
                2,
                8,
                json.dumps(
                    {
                        "info_hash": "1111111111111111111111111111111111111111",
                        "download_path": "/example/Media/NonBT",
                        "select_set": [0],
                    }
                ),
            ),
            (
                3,
                1,
                8,
                json.dumps(
                    {
                        "info_hash": "2222222222222222222222222222222222222222",
                        "download_path": "/example/Media/EmptySelect",
                        "select_set": [],
                    }
                ),
            ),
            (4, 1, 8, json.dumps({"info_hash": "3333", "select_set": [0]})),
            (5, 1, 8, "{invalid-json"),
        ]
        _create_db(self.db_path, rows)
        adapter = self._make_adapter()

        opened_uris: list[tuple[str, bool]] = []
        executed_sql: list[str] = []
        closed_flags: list[bool] = []
        real_connect = sqlite3.connect

        def spy_connect(uri: str, /, *args: object, **kwargs: object) -> sqlite3.Connection:
            opened_uris.append((uri, bool(kwargs.get("uri"))))
            conn = real_connect(uri, *args, **kwargs)
            orig_close = conn.close

            class ConnProxy:
                def execute(self, sql: str, *p: object) -> sqlite3.Cursor:
                    executed_sql.append(sql)
                    return conn.execute(sql, *p)

                def close(self) -> None:
                    closed_flags.append(True)
                    orig_close()

            return ConnProxy()  # type: ignore[return-value]

        with mock.patch("thunderctl.adapter.sqlite3.connect", side_effect=spy_connect):
            snap = adapter.snapshot()

        self.assertEqual([t["task_id"] for t in snap], [1, 2, 3, 4, 5])
        self.assertEqual([t["eligible"] for t in snap], [True, False, False, False, False])
        self.assertEqual(snap[0]["btih"], "abcdef0123456789abcdef0123456789abcdef01")
        self.assertEqual(snap[0]["directory"], "/example/Media/Done/")
        self.assertEqual(snap[2]["btih"], "2" * 40)  # still a collision, never a confirmation
        self.assertEqual(len(opened_uris), 1)
        self.assertTrue(opened_uris[0][1])
        self.assertIn("?mode=ro", opened_uris[0][0])
        self.assertEqual(
            executed_sql,
            ["PRAGMA query_only = ON", "SELECT taskid,type,state,create_param,in_rubbish,finish_time,bt_task_info FROM etm_task"],
        )
        self.assertEqual(closed_flags, [True])

    def test_status_returns_raw_state_or_key_error(self) -> None:
        _create_db(self.db_path, [(10, 2, 12, "{}")])
        adapter = self._make_adapter()
        self.assertEqual(adapter.status(10), {"task_id": 10, "raw_state": 12})
        with self.assertRaises(KeyError):
            adapter.status(999)
        with self.assertRaises(KeyError):
            adapter.status(True)  # type: ignore[arg-type]

    def test_deliver_preconditions(self) -> None:
        adapter = self._make_adapter()
        env = FakeThunderEnv(self.db_path, state_dir=self.state_dir)

        with self.assertRaises(FileNotFoundError):
            adapter.deliver(self.root / "missing.torrent", "/example/Target")
        with self.assertRaises(ValueError):
            adapter.deliver(self.torrent_path, "relative/dir")

        for flag, bad_val in (
            ("available", False),
            ("on_console", False),
            ("login_done", False),
            ("thunder_running", False),
            ("locked", True),
        ):
            env.session = {
                "available": True,
                "on_console": True,
                "login_done": True,
                "thunder_running": True,
                "locked": False,
                flag: bad_val,
            }
            env.calls.clear()
            with mock.patch("thunderctl.adapter.subprocess.run", side_effect=env):
                with self.assertRaises(RuntimeError):
                    adapter.deliver(self.torrent_path, "/example/Target")
            self.assertEqual([c[0] for c in env.calls], ["session"])

        env.session["locked"] = False
        (self.agents_dir / "local.xunleicli.agent.plist").write_text("legacy", encoding="utf-8")
        env.calls.clear()
        with mock.patch("thunderctl.adapter.subprocess.run", side_effect=env):
            with self.assertRaises(RuntimeError):
                adapter.deliver(self.torrent_path, "/example/Target")
        self.assertEqual([c[0] for c in env.calls], ["session"])

    def test_deliver_writes_verifies_opens_waits_and_restores(self) -> None:
        target = "/example/Media/Target"
        adapter = self._make_adapter()
        env = FakeThunderEnv(self.db_path, state_dir=self.state_dir)
        log_seen_during_write: list[bool] = []

        def on_write(_env: FakeThunderEnv, payload: dict[str, object]) -> None:
            if payload["LastSavePath"] == {"present": True, "value": target}:
                log_seen_during_write.append((self.state_dir / "adapter-recovery.json").is_file())

        def on_open(_env: FakeThunderEnv, _cmd: list[str]) -> None:
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute(
                    "INSERT INTO etm_task VALUES (?, ?, ?, ?, 0, NULL, NULL)",
                    (
                        77,
                        1,
                        8,
                        json.dumps(
                            {
                                "info_hash": "a" * 40,
                                "download_path": target,
                                "select_set": [0],
                            }
                        ),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        env.on_after_write = on_write
        env.on_open = on_open

        with mock.patch("thunderctl.adapter.subprocess.run", side_effect=env):
            adapter.deliver(self.torrent_path, target + "/")

        self.assertEqual(log_seen_during_write, [True])
        self.assertFalse((self.state_dir / "adapter-recovery.json").exists())
        self.assertEqual(
            env.prefs,
            {
                "silentCreatingBTTask": {"present": True, "value": False},
                "LastSavePath": {"present": False, "value": None},
            },
        )
        self.assertEqual(
            [c[0] for c in env.calls],
            ["session", "prefs_read", "prefs_write", "prefs_read", "session", "open", "prefs_read", "prefs_write", "prefs_read"],
        )
        open_cmd = env.calls[5][1]
        self.assertEqual(open_cmd, ["/usr/bin/open", "-g", "-a", "/Applications/Thunder.app", str(self.torrent_path)])

    def test_deliver_finally_preserves_external_modification(self) -> None:
        target = "/example/Media/Target"
        adapter = self._make_adapter()
        env = FakeThunderEnv(self.db_path, state_dir=self.state_dir)

        def external_change_one(fake: FakeThunderEnv, _cmd: list[str]) -> None:
            fake.prefs["LastSavePath"] = {"present": True, "value": "/example/External/Choice"}

        env.on_open = external_change_one
        with mock.patch("thunderctl.adapter.subprocess.run", side_effect=env):
            adapter.deliver(self.torrent_path, target)

        self.assertEqual(
            env.prefs,
            {
                "silentCreatingBTTask": {"present": True, "value": False},
                "LastSavePath": {"present": True, "value": "/example/External/Choice"},
            },
        )
        self.assertFalse((self.state_dir / "adapter-recovery.json").exists())

        env2 = FakeThunderEnv(self.db_path, state_dir=self.state_dir)

        def external_change_both(fake: FakeThunderEnv, _cmd: list[str]) -> None:
            fake.prefs["silentCreatingBTTask"] = {"present": True, "value": False}
            fake.prefs["LastSavePath"] = {"present": True, "value": "/example/External/Both"}

        env2.on_open = external_change_both
        with mock.patch("thunderctl.adapter.subprocess.run", side_effect=env2):
            adapter.deliver(self.torrent_path, target)

        write_calls = [c for c in env2.calls if c[0] == "prefs_write"]
        self.assertEqual(len(write_calls), 1)
        self.assertEqual(env2.prefs["LastSavePath"], {"present": True, "value": "/example/External/Both"})

    def test_deliver_open_failure_and_restore_failure_keeps_recovery_log(self) -> None:
        adapter = self._make_adapter()
        env = FakeThunderEnv(self.db_path, state_dir=self.state_dir)
        env.open_returncode = 1
        env.fail_restore_verify = True

        with mock.patch("thunderctl.adapter.subprocess.run", side_effect=env):
            with self.assertRaises(RuntimeError):
                adapter.deliver(self.torrent_path, "/example/Media/Target")

        self.assertTrue((self.state_dir / "adapter-recovery.json").is_file())

    def test_stored_ed2k_variants_do_not_block_unrelated_tasks(self):
        from thunderctl import links
        base = '|'.join(('ed2k://', 'file', 'sample.bin', '17', 'A'*32, ''))
        aich = 'h=' + 'B2'*16 + '|'
        urls = [base + suffix for suffix in ('/', '', aich + '/', aich)]
        duplicated = urls[0] * 2
        rows = [(i, 2, 3, json.dumps(dict(url=url, download_path='/example/task')))
                for i, url in enumerate(urls + [duplicated], 1)]
        rows.append((6, 1, 3, json.dumps(dict(info_hash='b'*40, select_set=[0], download_path='/example/bt'))))
        _create_db(self.db_path, rows)
        tasks = {t['task_id']: t for t in self._make_adapter().snapshot()}
        for i in range(1, 6):
            self.assertEqual(tasks[i]['btih'], 'ed2k:' + 'a'*32)
            self.assertEqual(tasks[i]['link_size'], 17)
            self.assertEqual(tasks[i]['eligible'], i != 5)
            self.assertIsNone(tasks[i]['completed_bytes'])
        self.assertTrue(tasks[6]['eligible'])
        # New input allows one AICH root, but not the stored missing slash.
        self.assertEqual(links.inspect(base + aich + '/'), links.inspect(base + '/'))
        for url in (base, base + aich, duplicated):
            with self.assertRaises(ValueError):
                links.inspect(url)

    def test_stored_ed2k_rejects_invalid_trailers(self):
        from unittest.mock import patch
        adapter = self._make_adapter()
        for tail in ('h=short|/', 'h='+'0'*32+'|', 'p=other|/', '\n'):
            params = json.dumps(dict(url='|'.join(('ed2k://', 'file', 'sample.bin', '17', 'a'*32, tail))))
            with patch.object(adapter, '_read_tasks', return_value=[(1, 2, 3, params, 0, 1, None)]):
                with self.assertRaisesRegex(RuntimeError, 'unreadable file identity'):
                    adapter.snapshot()

    def test_completed_bytes_require_consistent_evidence(self):
        params = dict(select_set=[0], info_hash='a'*40, download_path='/example/task')
        details = dict(subtask=[dict(index=0, is_select=1, state=3, file_size=5, download_size=5, checked_size=5)])
        _create_db(self.db_path, [(1, 1, 3, json.dumps(params))])
        adapter = self._make_adapter()
        self.assertIsNone(adapter.snapshot()[0]['completed_bytes'])
        from contextlib import closing
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute('UPDATE etm_task SET finish_time=1, bt_task_info=?', (json.dumps(details),))
        self.assertEqual(adapter.snapshot()[0]['completed_bytes'], 5)

    def test_recover_preview_conflict_and_verified_apply(self):
        from thunderctl.adapter import _write_recovery_log
        adapter = self._make_adapter()
        env = FakeThunderEnv(self.db_path, state_dir=self.state_dir)
        path = self.state_dir / 'adapter-recovery.json'
        original = env.prefs
        expected = {'silentCreatingBTTask': {'present': True, 'value': True},
                    'LastSavePath': {'present': True, 'value': '/example/target'}}
        _write_recovery_log(path, original, expected)
        with mock.patch('thunderctl.adapter.subprocess.run', side_effect=env):
            self.assertEqual(adapter.recover(), 'already_restored')
            env.prefs = dict(expected, LastSavePath={'present': True, 'value': '/example/external'})
            self.assertEqual(adapter.recover(apply=True), 'conflict')
            env.prefs = expected
            self.assertEqual(adapter.recover(), 'restore_needed')
            self.assertTrue(path.exists())
            self.assertNotIn('prefs_write', [c[0] for c in env.calls])
            self.assertEqual(adapter.recover(apply=True), 'resolved')
            self.assertFalse(path.exists())
            self.assertEqual(env.prefs, original)
            self.assertEqual(adapter.recover(), 'clean')
            self.assertNotIn('open', [c[0] for c in env.calls])

    def test_deliver_crash_recovery_log_blocks_corrupt_and_valid(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        rec_path = self.state_dir / "adapter-recovery.json"
        adapter = self._make_adapter()
        env = FakeThunderEnv(self.db_path, state_dir=self.state_dir)

        rec_path.write_text("{corrupt", encoding="utf-8")
        with mock.patch("thunderctl.adapter.subprocess.run", side_effect=env):
            with self.assertRaises(RuntimeError):
                adapter.deliver(self.torrent_path, "/example/Media/NewTarget")
        self.assertEqual([c[0] for c in env.calls], ["session"])
        self.assertTrue(rec_path.exists())

        rec_path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "original": {
                        "silentCreatingBTTask": {"present": True, "value": False},
                        "LastSavePath": {"present": True, "value": "/example/Media/Orig"},
                    },
                    "expected": {
                        "silentCreatingBTTask": {"present": True, "value": True},
                        "LastSavePath": {"present": True, "value": "/example/Media/OldTarget"},
                    },
                }
            ),
            encoding="utf-8",
        )
        env.prefs = {
            "silentCreatingBTTask": {"present": True, "value": True},
            "LastSavePath": {"present": True, "value": "/example/Media/OldTarget"},
        }
        env.calls.clear()

        with mock.patch("thunderctl.adapter.subprocess.run", side_effect=env):
            with self.assertRaises(RuntimeError):
                adapter.deliver(self.torrent_path, "/example/Media/NewTarget")

        self.assertTrue(rec_path.exists())
        self.assertEqual([c[0] for c in env.calls], ["session"])


if __name__ == "__main__":
    unittest.main()
