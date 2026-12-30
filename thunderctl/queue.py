"""Persistent SQLite-backed download request queue."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Set

from . import links, storage, torrent
from .storage import paths_overlap as _paths_overlap, volume

_MAX_DIR_BYTES = 245
_LOCKS: Dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS requests ("
    "seq INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL UNIQUE, "
    "idempotency_key TEXT NOT NULL UNIQUE, payload_sha256 TEXT NOT NULL, "
    "btih TEXT NOT NULL, total_size INTEGER NOT NULL, raw_bytes BLOB NOT NULL, "
    "directory TEXT NOT NULL, "
    "state TEXT NOT NULL CHECK(state IN ('queued','unknown','confirmed','failed')), "
    "task_id INTEGER UNIQUE, pre_snapshot TEXT)"
)


def _receipt(
    request_id: str, state: str, task_id: Optional[int], *, reused: Optional[bool] = None
) -> Dict[str, Any]:
    out: Dict[str, Any] = {"request_id": request_id, "state": state, "task_id": task_id}
    if reused is not None:
        out["reused"] = reused
    return out


def _norm_dir(path_str: str) -> str:
    if not isinstance(path_str, str) or not path_str.strip() or not Path(path_str).is_absolute():
        raise ValueError("directory must be a non-empty absolute path")
    return str(Path(path_str))


@contextlib.contextmanager
def _read_only(state: Path):
    """Inspect a queue without creating it or running schema migrations."""
    path = state / 'queue.db'
    if path.is_symlink():
        raise ValueError('unsafe queue')
    if not path.exists():
        yield None
        return
    if not path.is_file():
        raise ValueError('unsafe queue')
    with contextlib.closing(sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        db.execute('PRAGMA query_only = ON')
        yield db


def uses_root(state: Path, root: str) -> bool:
    with _read_only(state) as db:
        return db is not None and any(_paths_overlap(root, row[0])
                                      for row in db.execute('SELECT directory FROM requests'))


def counts(state: Path) -> dict:
    result = dict(queued=0, unknown=0, failed=0, confirmed=0, queued_links=0)
    with _read_only(state) as db:
        if db is not None:
            for status, kind, count in db.execute('SELECT state, kind, count(*) FROM requests GROUP BY state, kind'):
                result[status] += count
                if status == 'queued' and kind != 'torrent':
                    result['queued_links'] += count
    return result


def pending(state: Path) -> list:
    """Local review only: no raw links, torrent contents or idempotency keys."""
    with _read_only(state) as db:
        if db is None:
            return []
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(
            "SELECT request_id, state, kind, total_size, directory FROM requests "
            "WHERE state IN ('queued', 'unknown') ORDER BY seq")]


def _write_private_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def _parse_snapshot(snap: Any) -> List[Dict[str, Any]]:
    if not isinstance(snap, (list, tuple)):
        raise ValueError("snapshot must be a sequence")
    seen = set()
    for entry in snap:
        if (not isinstance(entry, dict) or type(entry.get("task_id")) is not int
                or entry['task_id'] in seen):
            raise ValueError("invalid task snapshot")
        seen.add(entry['task_id'])
    return list(snap)


def _correlate(
    btih: str, directory: str, before: List[int], after: List[Dict[str, Any]], used: Set[int]
) -> Optional[int]:
    pre_ids = set(before)
    target_btih, target_dir = btih.lower(), _norm_dir(directory)
    matches = [item for item in after if item["task_id"] not in pre_ids
               and item["btih"].lower() == target_btih]
    if len(matches) != 1:
        return None
    match = matches[0]
    if (match["task_id"] <= 0 or match["task_id"] in used or match["directory"] != target_dir
            or not match.get("eligible", True)):
        return None
    return match["task_id"]



class Queue:
    """Durable SQLite queue with idempotency, exclusive empty dirs, and unknown-blocking."""

    def __init__(self, state: Path, roots: list, *, probe: Callable[[Path], dict] = volume,
                 capacity_snapshot: Optional[Callable] = None) -> None:
        self.capacity_snapshot = capacity_snapshot
        self.state_dir, self.roots, self.probe = Path(state), list(roots), probe
        self.torrents_dir = self.state_dir / "torrents"
        self.db_path = self.state_dir / "queue.db"
        self._lock_path = self.state_dir / ".dispatch.lock"
        for d in (self.state_dir, self.torrents_dir):
            d.mkdir(parents=True, exist_ok=True)
            if d.is_symlink() or self.db_path.is_symlink():
                raise ValueError("unsafe state path")
            os.chmod(d, 0o700)
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(_SCHEMA)
            if 'kind' not in {col['name'] for col in conn.execute('PRAGMA table_info(requests)')}:
                conn.execute("ALTER TABLE requests ADD COLUMN kind TEXT NOT NULL DEFAULT 'torrent'")
            if 'retry_of' not in {col['name'] for col in conn.execute('PRAGMA table_info(requests)')}:
                conn.execute('ALTER TABLE requests ADD COLUMN retry_of TEXT')
                conn.execute('CREATE UNIQUE INDEX one_successor ON requests(retry_of)')
            conn.commit()
        if self.db_path.exists():
            os.chmod(self.db_path, 0o600)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    @contextlib.contextmanager
    def _dispatch_lock(self) -> Iterator[None]:
        key = str(self.db_path.resolve())
        with _LOCKS_GUARD:
            tlock = _LOCKS.setdefault(key, threading.Lock())
        with tlock:
            fd = os.open(str(self._lock_path), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                os.fchmod(fd, 0o600)
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                with contextlib.suppress(OSError):
                    fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)

    def _validate_dir(self, directory: str, needed_bytes: int, *, create: bool) -> str:
        try:
            res = storage.validate(directory, self.roots, needed_bytes, create=create, probe=self.probe)
        except OSError as exc:
            raise ValueError(str(exc)) from exc
        norm_dir = res["directory"]
        if len(norm_dir.encode("utf-8")) > _MAX_DIR_BYTES:
            raise ValueError("directory path exceeds 245 UTF-8 bytes")
        return norm_dir

    def _reserved(self, conn, directory, *, tasks=None):
        """Admission counts all prior claims; the FIFO head ignores later queued jobs."""
        _, root = storage.destination_root(directory, self.roots)
        admission = tasks is None
        by_id = None
        reserved = 0
        sql = "SELECT state, task_id, btih, directory, total_size, kind FROM requests WHERE state != 'failed'"
        for row in conn.execute(sql):
            if not admission and row["state"] == "queued":
                continue
            _, pinned = storage.destination_root(row["directory"], self.roots)
            if pinned["volume_uuid"] != root["volume_uuid"]:
                continue
            if row["state"] == "confirmed":
                if by_id is None:
                    if admission:
                        tasks = _parse_snapshot(self.capacity_snapshot()) if self.capacity_snapshot else []
                    by_id = {item["task_id"]: item for item in tasks}
                task = by_id.get(row["task_id"], {})
                size = task.get("completed_bytes")
                if (task.get("eligible") is True and task.get("btih") == row["btih"]
                        and task.get("directory") == row["directory"]
                        and type(size) is int and (size == row['total_size'] or
                                                  (row['kind'] == 'magnet_budget' and size > 0))):
                    continue
            reserved += row["total_size"]
        return reserved

    def enqueue(self, raw: bytes, directory: str, key: str) -> Dict[str, Any]:
        """Validate and atomically enqueue a torrent request with idempotency."""
        if not isinstance(raw, bytes) or not raw:
            raise ValueError("raw torrent bytes must be non-empty bytes")
        info = torrent.inspect(raw)
        return self._enqueue(raw, directory, key, 'torrent', info['btih'].lower(), info['total_size'])

    def enqueue_link(self, link: str, directory: str, key: str, reserve_bytes=None) -> Dict[str, Any]:
        info = links.inspect(link, reserve_bytes)
        kind = info['kind'] if reserve_bytes is None else 'magnet_budget'
        return self._enqueue(link.encode('ascii'), directory, key, kind,
                             info['identity'], info['total_size'])

    def redownload(self, request_id, key, snapshot, replacement=None, allow_links=False, preview=False):
        """Explicit successor; only this lineage can release a historical claim."""
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute('SELECT * FROM requests WHERE request_id=?', (request_id,)).fetchone()
        if not row:
            raise KeyError(request_id)
        if row['state'] not in ('confirmed', 'failed'):
            raise ValueError('unsettled request')
        raw = bytes(row['raw_bytes'])
        if hashlib.sha256(raw).hexdigest() != row['payload_sha256']:
            raise ValueError('invalid original payload')
        kind, identity, size = row['kind'], row['btih'], row['total_size']
        if kind == 'torrent':
            if replacement is not None:
                raw = replacement
            info = torrent.inspect(raw)
            identity, size = info['btih'], info['total_size']
        elif replacement is not None or not allow_links:
            raise ValueError('cannot replace a link')
        else:
            self._check_link(row, raw)
        return self._enqueue(raw, row['directory'], key, kind, identity, size, request_id, snapshot, preview)

    def retry_link(self, request_id, key):
        # Failed rows are terminal. Revalidate the original payload; never accept overrides.
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute('SELECT * FROM requests WHERE request_id=?', (request_id,)).fetchone()
        if row is None:
            raise KeyError(request_id)
        if row['state'] != 'failed' or row['kind'] not in ('magnet', 'magnet_budget', 'ed2k'):
            raise ValueError('only proven unsent links can be retried')
        raw = bytes(row['raw_bytes'])
        if hashlib.sha256(raw).hexdigest() != row['payload_sha256']:
            raise ValueError('invalid original payload')
        self._check_link(row, raw)
        return self._enqueue(raw, row['directory'], key, row['kind'], row['btih'], row['total_size'], request_id)

    @staticmethod
    def _check_link(row, raw):
        link = raw.decode('ascii')
        budget = row['total_size'] if row['kind'] == 'magnet_budget' else None
        kind = 'magnet' if budget is not None else row['kind']
        if links.inspect(link, budget) != dict(kind=kind, identity=row['btih'], total_size=row['total_size']):
            raise ValueError('invalid stored link')
        return link, budget

    def _enqueue(self, raw, directory, key, kind, btih, needed, retry_of=None, snapshot=None, preview=False):
        if not isinstance(key, str) or not key.strip():
            raise ValueError("idempotency key must be a non-empty string")
        norm_dir = _norm_dir(directory)
        if len(norm_dir.encode("utf-8")) > _MAX_DIR_BYTES:
            raise ValueError("directory path exceeds 245 UTF-8 bytes")
        if not btih or needed < 0:
            raise ValueError("invalid torrent metadata")
        digest = hashlib.sha256(raw).hexdigest()

        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT request_id, payload_sha256, directory, state, task_id, total_size, retry_of "
                "FROM requests WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
            if row is not None:
                conn.rollback()
                if (row['payload_sha256'] == digest and row['directory'] == norm_dir
                        and row['total_size'] == needed and row['retry_of'] == retry_of):
                    return _receipt(row["request_id"], row["state"], row["task_id"], reused=True)
                raise ValueError("idempotency key conflict")

            if retry_of and conn.execute('SELECT 1 FROM requests WHERE retry_of=?', (retry_of,)).fetchone():
                raise ValueError('retry already recorded')
            ancestors = set()
            parent = retry_of
            while parent:
                old = conn.execute('SELECT * FROM requests WHERE request_id=?', (parent,)).fetchone()
                if (not old or parent in ancestors or old['directory'] != norm_dir
                        or old['state'] not in ('failed', 'confirmed')):
                    raise ValueError('invalid history')
                ancestors.add(parent)
                parent = old['retry_of']
            if ancestors:
                if conn.execute("SELECT 1 FROM requests WHERE state='unknown'").fetchone():
                    raise ValueError('unresolved dispatch')
                if snapshot is not None:
                    for task in _parse_snapshot(snapshot()):
                        if (task['btih'].lower() == btih or
                                (task['directory'] and _paths_overlap(norm_dir, task['directory']))):
                            raise ValueError('existing task conflict')
            for other in conn.execute("SELECT request_id, directory, btih FROM requests WHERE state != 'failed'"):
                if other['request_id'] in ancestors:
                    continue
                if other["btih"] == btih:
                    raise ValueError("torrent already claimed")
                if _paths_overlap(norm_dir, other["directory"]):
                    raise ValueError("directory is already claimed by another request")
            pending = self._reserved(conn, directory)
            validated_dir = self._validate_dir(directory, needed + pending, create=False)
            if preview:
                conn.rollback()
                return dict(request_id=retry_of, preview=True)

            request_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO requests (request_id, idempotency_key, payload_sha256, btih, total_size, "
                "raw_bytes, directory, kind, retry_of, state, task_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', NULL)",
                (request_id, key, digest, btih, needed, sqlite3.Binary(raw), validated_dir, kind, retry_of),
            )
            conn.commit()
            return _receipt(request_id, "queued", None, reused=False)

    def lookup(self, key: str) -> Dict[str, Any]:
        """Recover a lost response without reserving or resubmitting anything."""
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute('SELECT request_id, state, task_id FROM requests WHERE idempotency_key=?',
                               (key,)).fetchone()
        if not row:
            raise KeyError('not_found')
        return _receipt(row['request_id'], row['state'], row['task_id'])

    def get(self, request_id: str) -> Dict[str, Any]:
        """Return persisted receipt for request_id or raise KeyError."""
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT request_id, state, task_id FROM requests WHERE request_id = ?", (request_id,)
            ).fetchone()
        if row is None:
            raise KeyError(request_id)
        return _receipt(row["request_id"], row["state"], row["task_id"])

    def _confirm_if_matched(
        self, request_id: str, btih: str, directory: str, before: List[int], after: List[Dict[str, Any]]
    ) -> Optional[int]:
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            used = {
                r["task_id"]
                for r in conn.execute(
                    "SELECT task_id FROM requests WHERE task_id IS NOT NULL AND request_id != ?", (request_id,)
                ).fetchall()
            }
            task_id = _correlate(btih, directory, before, after, used)
            if task_id is not None and btih.startswith('ed2k:'):
                size = conn.execute('SELECT total_size FROM requests WHERE request_id=?', (request_id,)).fetchone()[0]
                if next(t.get('link_size') for t in after if t['task_id'] == task_id) != size:
                    task_id = None
            if task_id is None:
                conn.rollback()
                return None
            updated = conn.execute(
                "UPDATE requests SET state = 'confirmed', task_id = ? WHERE request_id = ? AND state = 'unknown'",
                (task_id, request_id),
            )
            conn.commit()
            return task_id if updated.rowcount == 1 else None

    def tick(self, adapter: Any, *, dispatch: bool) -> Optional[Dict[str, Any]]:
        """Execute at most one queued request when dispatch is enabled and no unknown exists."""
        if not dispatch:
            return None
        with self._dispatch_lock():
            with contextlib.closing(self._connect()) as conn:
                if conn.execute("SELECT 1 FROM requests WHERE state = 'unknown' LIMIT 1").fetchone():
                    return None
                row = conn.execute(
                    "SELECT request_id, btih, total_size, raw_bytes, directory, kind, payload_sha256 "
                    "FROM requests WHERE state = 'queued' ORDER BY seq ASC LIMIT 1"
                ).fetchone()
            if row is None:
                return None

            rid, norm_dir = row["request_id"], row["directory"]
            raw = bytes(row['raw_bytes'])
            if hashlib.sha256(raw).hexdigest() != row['payload_sha256']:
                raise RuntimeError('invalid payload digest')
            direct = row['kind'] != 'torrent'
            if direct:
                if not getattr(adapter, 'allow_links', False):
                    raise RuntimeError('link dispatch disabled')
                link, budget = self._check_link(row, raw)
            # Check session before creating directories or committing delivery intent.
            preflight = getattr(adapter, "preflight", None)
            if preflight is not None:
                preflight()
            tasks = _parse_snapshot(adapter.snapshot())
            before_snap = [task["task_id"] for task in tasks]
            try:
                for task in tasks:
                    if (task["btih"].lower() == row["btih"] or
                            (task["directory"] and _paths_overlap(norm_dir, task["directory"]))):
                        raise ValueError("existing task conflict")
                if len(norm_dir.encode("utf-8")) > _MAX_DIR_BYTES:
                    raise ValueError("directory path exceeds 245 UTF-8 bytes")
                with contextlib.closing(self._connect()) as conn:
                    reserved = self._reserved(conn, norm_dir, tasks=tasks)
                norm_dir = self._validate_dir(norm_dir, row["total_size"] + reserved, create=True)
            except (ValueError, OSError):
                with contextlib.closing(self._connect()) as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("UPDATE requests SET state = 'failed' WHERE request_id = ? AND state = 'queued'", (rid,))
                    conn.commit()
                return _receipt(rid, "failed", None)

            tpath = self.torrents_dir / f"{rid}.torrent"
            if not direct:
                _write_private_atomic(tpath, raw)

            with contextlib.closing(self._connect()) as conn:
                conn.execute("BEGIN IMMEDIATE")
                if conn.execute("SELECT 1 FROM requests WHERE state = 'unknown' LIMIT 1").fetchone():
                    conn.rollback()
                    return None
                cur = conn.execute(
                    "UPDATE requests SET state = 'unknown', pre_snapshot = ?, directory = ? "
                    "WHERE request_id = ? AND state = 'queued'",
                    (json.dumps(before_snap, separators=(",", ":")), norm_dir, rid),
                )
                if cur.rowcount != 1:
                    conn.rollback()
                    return None
                conn.commit()

            finish_link: Optional[Callable[[], None]] = None
            try:
                if direct:
                    try:
                        if budget is None:
                            finish_link = adapter.deliver_link(link, norm_dir)
                        else:
                            finish_link = adapter.deliver_link(link, norm_dir, reserve_bytes=budget)
                    except links.NotBound:
                        with contextlib.closing(self._connect()) as conn:
                            conn.execute("UPDATE requests SET state='failed' WHERE request_id=? AND state='unknown'", (rid,))
                        return _receipt(rid, 'failed', None)
                else:
                    adapter.deliver(tpath, norm_dir)
                after_snap = _parse_snapshot(adapter.snapshot())
            except Exception:
                return _receipt(rid, "unknown", None)

            task_id = self._confirm_if_matched(rid, row["btih"], norm_dir, before_snap, after_snap)
            if task_id is None:
                return _receipt(rid, 'unknown', None)
            # A cleanup conflict must stop the worker, not mask a committed receipt.
            # Later reconciliation is read-only and never runs this callback.
            if finish_link is not None:
                finish_link()
            return _receipt(rid, 'confirmed', task_id)

    def reconcile(self, request_id: str, adapter: Any) -> Dict[str, Any]:
        """Read-only reconciliation against adapter snapshot without resending."""
        with self._dispatch_lock():
            return self._reconcile_locked(request_id, adapter)

    def _reconcile_locked(self, request_id: str, adapter: Any) -> Dict[str, Any]:
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT request_id, btih, directory, state, task_id, pre_snapshot FROM requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
        if row is None:
            raise KeyError(request_id)
        if row["state"] != "unknown":
            return _receipt(row["request_id"], row["state"], row["task_id"])

        before_snap = json.loads(row["pre_snapshot"])
        after_snap = _parse_snapshot(adapter.snapshot())
        task_id = self._confirm_if_matched(row["request_id"], row["btih"], row["directory"], before_snap, after_snap)
        return _receipt(row["request_id"], "confirmed", task_id) if task_id is not None else _receipt(row["request_id"], "unknown", None)
