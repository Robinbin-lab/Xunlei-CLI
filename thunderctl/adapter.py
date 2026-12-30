"""Thunder app adapter for read-only task inspection and guarded torrent delivery."""

from __future__ import annotations

import json
import os
import plistlib
import re
import sqlite3
import stat
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from . import links
from .completion import completed_size, reported_complete
from .storage import helper

_THUNDER_APP = Path("/Applications/Thunder.app")
_THUNDER_PLIST = _THUNDER_APP / "Contents/Info.plist"
_OPEN_BIN = Path("/usr/bin/open")
_EXPECTED_SHORT_VERSION = "5.80.8"
_EXPECTED_BUILD_VERSION = "66675"
_PREF_KEYS = ("silentCreatingBTTask", "LastSavePath")
_RECOVERY_FILENAME = "adapter-recovery.json"
# Thunder's stored representation is not the public submission grammar.
# Only a complete record can confirm; an embedded link can only block a duplicate.
_STORED_ED2K = re.compile(
    r'ed2k://\|file\|[^|\r\n\x00]+\|([0-9]{1,19})\|([0-9a-f]{32})\|(?:h=[a-z2-7]{32}\|)?(?:/|\Z)',
    re.ASCII | re.IGNORECASE,
)


def _has_nonempty_select_set(value: Any) -> bool:
    return (isinstance(value, list) and bool(value)
            and all(type(n) is int and n >= 0 for n in value)
            and len(set(value)) == len(value))


def _normalize_pref_entry(entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict) or not isinstance(entry.get("present"), bool):
        raise RuntimeError("invalid preference entry")
    if entry["present"]:
        if "value" not in entry:
            raise RuntimeError("missing preference value")
        return {"present": True, "value": entry["value"]}
    return {"present": False, "value": None}


def _entry_equal(left: dict[str, Any], right: dict[str, Any]) -> bool:
    if left["present"] is not right["present"]:
        return False
    if not left["present"]:
        return True
    lv, rv = left["value"], right["value"]
    if isinstance(lv, bool) or isinstance(rv, bool):
        return type(lv) is type(rv) and lv == rv
    return lv == rv


def _write_recovery_log(path: Path, original: dict[str, Any], expected: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    payload = json.dumps({"version": 1, "original": original, "expected": expected}, sort_keys=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(tmp, path)
        tmp.unlink()
    except BaseException:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise


class Thunder:
    """Side-effect-free adapter for Thunder 5.80.8 (66675)."""

    allow_links = False

    def __init__(
        self,
        state: Path | None = None,
        *,
        plist_path: Path | None = None,
        db_path: Path | None = None,
        app_path: Path | None = None,
        runtime_helper: Path | None = None,
        prefs_helper: Path | None = None,
        launch_agents_dir: Path | None = None,
        wait_timeout: float = 3.0,
        poll_interval: float = 0.25,
    ) -> None:
        self._state = Path(state) if state is not None else None
        self._plist_path = Path(plist_path) if plist_path is not None else None
        self._db_path_override = Path(db_path) if db_path is not None else None
        self._app_path = Path(app_path) if app_path is not None else None
        self._runtime_helper = Path(runtime_helper) if runtime_helper is not None else None
        self._prefs_helper = Path(prefs_helper) if prefs_helper is not None else None
        self._launch_agents_dir_override = Path(launch_agents_dir) if launch_agents_dir is not None else None
        self._wait_timeout = float(wait_timeout)
        self._poll_interval = float(poll_interval)

    def _state_dir(self) -> Path:
        return self._state if self._state is not None else (Path.home() / "Library/Application Support/thunderctl-public")

    def _recovery_path(self) -> Path:
        return self._state_dir() / _RECOVERY_FILENAME

    def _db_path(self) -> Path:
        return self._db_path_override or (Path.home() / "Library/Application Support/Thunder/etm3/etm_map.db")

    def _launch_agents_dir(self) -> Path:
        return self._launch_agents_dir_override or (Path.home() / "Library/LaunchAgents")

    def _helper_path(self, override: Path | None, name: str) -> Path:
        if override is not None:
            return override
        return helper(name)

    def _check_version(self) -> None:
        plist = self._plist_path or _THUNDER_PLIST
        try:
            with plist.open("rb") as handle:
                info = plistlib.load(handle)
        except (OSError, plistlib.InvalidFileException, ValueError) as exc:
            raise RuntimeError("unable to read Thunder Info.plist") from exc
        if (
            not isinstance(info, dict)
            or info.get("CFBundleShortVersionString") != _EXPECTED_SHORT_VERSION
            or str(info.get("CFBundleVersion", "")) != _EXPECTED_BUILD_VERSION
        ):
            raise RuntimeError("unsupported Thunder version")

    def _read_tasks(self) -> list[tuple[Any, ...]]:
        self._check_version()
        uri = f"{self._db_path().absolute().as_uri()}?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        except sqlite3.Error as exc:
            raise RuntimeError("unable to open Thunder database read-only") from exc
        try:
            conn.execute("PRAGMA query_only = ON")
            return conn.execute("SELECT taskid,type,state,create_param,in_rubbish,finish_time,bt_task_info FROM etm_task").fetchall()
        except sqlite3.Error as exc:
            raise RuntimeError("unable to query Thunder tasks") from exc
        finally:
            conn.close()

    def snapshot(self) -> list[dict[str, Any]]:
        """Return all task ids, associating BT tasks with non-empty hash, path, and select_set."""
        tasks: list[dict[str, Any]] = []
        for task_id, task_type, state, create_param, recycled, finish, details in self._read_tasks():
            try:
                params = json.loads(create_param)
            except (TypeError, ValueError):
                params = {}
            if not isinstance(params, dict):
                params = {}
            btih, dest = params.get("info_hash"), params.get("download_path")
            live = recycled not in (1, "1")
            url = params.get('url')
            if live and isinstance(url, str) and url.lower().startswith('ed2k:'):
                match = _STORED_ED2K.search(url)
                if not match:
                    raise RuntimeError('unreadable file identity')
                tasks.append(dict(task_id=int(task_id), btih='ed2k:' + match[2].lower(),
                                  directory=dest if isinstance(dest, str) else '', link_size=int(match[1]),
                                  completed_bytes=int(match[1]) if reported_complete(state, finish) else None,
                                  eligible=match[0] == url and recycled in (0, '0') and task_id > 0 and task_type == 2))
                continue
            if live and isinstance(url, str) and url.lower().startswith('magnet:'):
                # URL-only rows can block a duplicate, never confirm a BT task.
                ids = re.findall(r'(?i)[?&]xt=urn:btih:([a-z2-7]{32}|[a-f0-9]{40})(?=&|$)', url)
                if len(ids) != 1:
                    raise RuntimeError('ambiguous stored magnet')
                identity = links.inspect('magnet:?' + 'xt=urn:btih:' + ids[0] + '&xl=1')['identity']
                if not btih:
                    tasks.append(dict(task_id=int(task_id), btih=identity, directory=dest or '', eligible=False))
                    continue
                if identity != str(btih).lower():
                    raise RuntimeError('inconsistent stored magnet')
            tasks.append({
                "task_id": int(task_id),
                "btih": btih.lower() if live and isinstance(btih, str) else "",
                "directory": dest if live and isinstance(dest, str) else "",
                "completed_bytes": (completed_size(state, finish, params.get("select_set"), details)
                                    if recycled in (0, "0") and task_type == 1 else None),
                "eligible": (recycled in (0, '0') and task_id > 0 and task_type == 1 and isinstance(dest, str) and Path(dest).is_absolute()
                             and isinstance(btih, str) and len(btih) == 40
                             and _has_nonempty_select_set(params.get("select_set"))),
            })
        return tasks

    def status(self, task_id: int) -> dict[str, int]:
        """Return raw SQLite task state or raise KeyError if absent."""
        if isinstance(task_id, bool) or not isinstance(task_id, int):
            raise KeyError(task_id)
        for row_id, _task_type, raw_state, *_ in self._read_tasks():
            if not isinstance(row_id, bool) and row_id == task_id:
                return {"task_id": int(row_id), "raw_state": int(raw_state)}
        raise KeyError(task_id)

    def _run_helper(self, cmd: list[str], *, stdin_obj: dict[str, Any] | None = None) -> str:
        text_in = json.dumps(stdin_obj) if stdin_obj is not None else None
        try:
            proc = subprocess.run(cmd, input=text_in, text=True, capture_output=True, timeout=10, check=False)
        except OSError as exc:
            raise RuntimeError(f"failed to execute {cmd[0]}") from exc
        if proc.returncode != 0:
            raise RuntimeError(f"helper {cmd[0]} failed with exit code {proc.returncode}")
        return proc.stdout

    def _check_session(self) -> None:
        helper = self._helper_path(self._runtime_helper, "thunder-runtime-helper")
        try:
            session = json.loads(self._run_helper([str(helper), "session"]))
        except (TypeError, ValueError) as exc:
            raise RuntimeError("invalid runtime helper output") from exc
        if not isinstance(session, dict) or not (
            session.get("available") is True
            and session.get("on_console") is True
            and session.get("login_done") is True
            and session.get("thunder_running") is True
            and session.get("locked") is False
        ):
            raise RuntimeError("Thunder session is not ready for delivery")

    def _check_no_legacy_agent(self) -> None:
        agents_dir = self._launch_agents_dir()
        for name in ("local.xunleicli.agent.plist", "local.xunleicli.agent"):
            candidate = agents_dir / name
            if candidate.exists() or candidate.is_symlink():
                raise RuntimeError("legacy LaunchAgent local.xunleicli.agent is present")

    def _read_prefs(self) -> dict[str, dict[str, Any]]:
        helper = self._helper_path(self._prefs_helper, "thunder-prefs-helper")
        try:
            data = json.loads(self._run_helper([str(helper), "read"]))
            if not isinstance(data, dict):
                raise ValueError("prefs output must be an object")
            return {k: _normalize_pref_entry(data[k]) for k in _PREF_KEYS}
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("invalid prefs helper read output") from exc

    def _write_prefs(self, prefs: dict[str, dict[str, Any]]) -> None:
        helper = self._helper_path(self._prefs_helper, "thunder-prefs-helper")
        payload = {k: _normalize_pref_entry(prefs[k]) for k in _PREF_KEYS}
        self._run_helper([str(helper), "write"], stdin_obj=payload)

    def _restore_prefs(
        self, original: dict[str, dict[str, Any]], expected: dict[str, dict[str, Any]]
    ) -> None:
        current = self._read_prefs()
        to_restore = [k for k in _PREF_KEYS if _entry_equal(current[k], expected[k])]
        if not to_restore:
            return
        payload = {k: (original[k] if k in to_restore else current[k]) for k in _PREF_KEYS}
        self._write_prefs(payload)
        after = self._read_prefs()
        for k in to_restore:
            if not _entry_equal(after[k], original[k]):
                raise RuntimeError(f"failed to verify restored preference {k}")

    def recover(self, *, apply: bool = False) -> str:
        """Inspect a crash journal, optionally restore and verify. Never deliver."""
        path = self._recovery_path()
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return "clean"
        with os.fdopen(fd, "rb") as handle:
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                    or st.st_mode & 0o077 or st.st_size > 65536):
                raise RuntimeError("unsafe journal")
            data = json.loads(handle.read(65537))
        if type(data.get("version")) is not int or data["version"] != 1:
            raise RuntimeError("unknown journal version")
        if 'link_original' in data:
            self._check_no_legacy_agent()
            self._check_version()
            self._check_session()
            outcome = self._recover_link(data, apply)
            if outcome == 'conflict' or not apply:
                return outcome
            if not os.path.samestat(st, path.lstat()):
                raise RuntimeError('journal replaced')
            path.unlink()
            return 'resolved'
        original, expected = ({k: _normalize_pref_entry(data[name][k]) for k in _PREF_KEYS}
                              for name in ("original", "expected"))
        for key, kind in zip(_PREF_KEYS, (bool, str)):
            for pair in (original, expected):
                if pair[key]["present"] and type(pair[key]["value"]) is not kind:
                    raise RuntimeError("invalid preference type")
        target = expected["LastSavePath"]["value"]
        if expected["silentCreatingBTTask"]["value"] is not True or not target or not Path(target).is_absolute():
            raise RuntimeError("invalid temporary preferences")
        self._check_no_legacy_agent()
        self._check_version()
        self._check_session()
        current = self._read_prefs()
        if any(not (_entry_equal(current[k], original[k]) or _entry_equal(current[k], expected[k]))
               for k in _PREF_KEYS):
            return "conflict"
        changed = any(not _entry_equal(current[k], original[k]) for k in _PREF_KEYS)
        if not apply:
            return "restore_needed" if changed else "already_restored"
        if changed:
            self._restore_prefs(original, expected)
        after = self._read_prefs()
        if not all(_entry_equal(after[k], original[k]) for k in _PREF_KEYS):
            return "conflict"
        if not os.path.samestat(st, path.lstat()):
            raise RuntimeError("journal replaced")
        path.unlink()
        return "resolved"

    def _wait_for_directory(self, target_dir: str, *, identity: str | None = None) -> None:
        deadline = time.monotonic() + max(0.0, self._wait_timeout)
        while True:
            # A magnet can first appear as a URL-only row without BT metadata.
            if any(item['directory'] == target_dir and
                   (identity is None or (item['btih'] == identity and item.get('eligible')))
                   for item in self.snapshot()):
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(max(0.0, self._poll_interval), remaining))

    def diagnostics(self) -> dict[str, bool]:
        """Observe app metadata and session only; never open the task DB or preferences."""
        checks = {}
        for name, check in (("supported_version", self._check_version),
                            ("session_ready", self._check_session),
                            ("no_legacy_agent", self._check_no_legacy_agent)):
            try:
                check()
                checks[name] = True
            except (RuntimeError, OSError, subprocess.SubprocessError, ValueError):
                checks[name] = False
        return checks

    def preflight(self) -> None:
        """Fail closed before starting an enabled worker. Never modify preferences here."""
        self._check_no_legacy_agent()
        self._check_version()
        self._check_session()
        if self._recovery_path().exists() or self._recovery_path().is_symlink():
            raise RuntimeError("pending preference recovery; review before enabling dispatch")
        self._read_tasks()

    def _link_pref(self):
        path = json.loads(self._run_helper([str(helper('thunder-link-helper')), 'read']))['path']
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise RuntimeError('fixed directory unavailable')
        return path

    def _recover_link(self, data, apply):
        if self._link_pref() != data['link_original']:
            return 'conflict'
        if 'last_original' not in data:  # Legacy journal: no evidence for a write.
            return 'already_restored'
        prior = _normalize_pref_entry(data['last_original'])
        if prior['present'] and not isinstance(prior['value'], str):
            raise RuntimeError('invalid original path')
        current = self._read_prefs()['LastSavePath']
        if _entry_equal(current, prior):
            return 'already_restored'
        if not current['present'] or current['value'] != data['destination']:
            return 'conflict'
        if not apply:
            return 'restore_needed'
        tool = self._helper_path(self._prefs_helper, 'thunder-prefs-helper')
        self._run_helper([str(tool), 'restore-last'], stdin_obj={
            'expected': data['destination'], 'original': prior['value']})
        return 'already_restored' if self._recover_link(data, False) == 'already_restored' else 'conflict'

    def deliver_link(self, link: str, directory: str, *, reserve_bytes=None) -> Callable[[], None]:
        """Press at most once. Return journal cleanup for a committed task match only."""
        if not self.allow_links or not Path(directory).is_absolute():
            raise RuntimeError('link delivery unavailable')
        info = links.inspect(link, reserve_bytes)
        try:
            self.preflight()
            original = self._link_pref()
            last = self._read_prefs()['LastSavePath']
            if last['present'] and not isinstance(last['value'], str):
                raise RuntimeError('invalid last path')
        except Exception as exc:
            raise links.NotBound('link preflight failed') from exc
        journal = self._recovery_path()
        data = dict(version=1, link_original=original, destination=directory, last_original=last)
        with os.fdopen(os.open(journal, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as out:
            json.dump(data, out)
            out.flush()
            os.fsync(out.fileno())
            written = os.fstat(out.fileno())

        def clear_restored_journal() -> None:
            if self._recover_link(data, False) != 'already_restored':
                raise RuntimeError('link preferences changed')
            current = journal.lstat()
            if not os.path.samestat(written, current) or written.st_ctime_ns != current.st_ctime_ns:
                raise RuntimeError('journal changed')
            journal.unlink()

        result = subprocess.run([str(helper('thunder-link-helper'))], text=True, capture_output=True,
                                input=json.dumps(dict(url=link, directory=directory, original=original)),
                                check=True, timeout=30)
        outcome = result.stdout.strip()
        # Both outcomes follow one successful button press. Never touch a follow-up
        # window. Only the queue can prove a unique new, previously unused task ID.
        pressed = outcome in ('button_dispatched:official_verification_required',
                              'awaiting_confirmation:followup_window')
        try:
            if pressed:
                self._wait_for_directory(directory, identity=info['identity'])
        finally:
            if self._recover_link(data, True) != 'already_restored':
                raise RuntimeError('link preference recovery required')
        if re.fullmatch(r'blocked_before_click:[a-z_]+', outcome):
            clear_restored_journal()
            raise links.NotBound('link blocked before input')
        if not pressed:
            raise RuntimeError('link action not verified')
        return clear_restored_journal

    def deliver(self, torrent_path: Path, directory: str) -> None:
        """Temporarily set Thunder BT prefs, open torrent, and safely restore prefs."""
        torrent = Path(torrent_path)
        if not torrent.is_file():
            raise FileNotFoundError(f"torrent file not found: {torrent}")
        if not isinstance(directory, (str, os.PathLike)) or not str(directory):
            raise ValueError("directory must be non-empty")
        dest = Path(directory)
        if not dest.is_absolute():
            raise ValueError("directory must be an absolute path")
        target_dir = str(dest)

        self._check_version()
        self._check_session()
        self._check_no_legacy_agent()

        rec_path = self._recovery_path()
        if rec_path.exists() or rec_path.is_symlink():
            raise RuntimeError("pending preference recovery; manual review required")

        original = self._read_prefs()
        expected = {
            "silentCreatingBTTask": {"present": True, "value": True},
            "LastSavePath": {"present": True, "value": target_dir},
        }
        _write_recovery_log(rec_path, original, expected)
        try:
            self._write_prefs(expected)
            actual = self._read_prefs()
            if not all(_entry_equal(actual[k], expected[k]) for k in _PREF_KEYS):
                raise RuntimeError("preferences write verification failed")
            self._check_session()
            app = str(self._app_path or _THUNDER_APP)
            try:
                proc = subprocess.run(
                    [str(_OPEN_BIN), "-g", "-a", app, str(torrent)],
                    capture_output=True,
                    text=True,
                    check=False, timeout=10,
                )
            except OSError as exc:
                raise RuntimeError("failed to execute open") from exc
            if proc.returncode != 0:
                raise RuntimeError(f"open failed with exit code {proc.returncode}")
            self._wait_for_directory(target_dir)
        finally:
            self._restore_prefs(original, expected)
            rec_path.unlink(missing_ok=True)
