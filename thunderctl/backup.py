"""Private offline snapshots. No network, Thunder calls or replacement of existing state."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import tempfile

from . import config, storage

MANIFEST_FILENAME = 'manifest.json'
_FILES = {config.CONFIG_FILENAME, 'queue.db', 'adapter-recovery.json'}
_RUNTIME = {'serve.lock', '.dispatch.lock'}
_SIDECARS = {'queue.db-wal', 'queue.db-shm', 'queue.db-journal'}


class BackupError(ValueError):
    pass


def _path(value: Path) -> Path:
    try:
        return storage.absolute_directory(value)
    except (ValueError, OSError) as exc:
        raise BackupError('expected absolute path without links') from exc


def _fresh(path: Path, source: Path, cfg: dict) -> Path:
    dest = _path(path)
    if not dest.parent.is_dir() or os.path.lexists(dest):
        raise BackupError('new destination with an existing parent required')
    if (storage.paths_overlap(dest, config.DEFAULT_STATE)
            or any(os.path.lexists(p / config.CONFIG_FILENAME) for p in dest.parents)):
        raise BackupError('use a directory outside other states and snapshots')
    if storage.paths_overlap(dest, source.resolve()) or any(
            storage.paths_overlap(dest, r['path']) or storage.paths_overlap(dest, Path(r['path']).resolve())
            for r in cfg['roots']):
        raise BackupError('overlapping private and download paths')
    return dest


def _private(path: Path, *, directory=False) -> os.stat_result:
    st = path.lstat()
    expected = 0o700 if directory else 0o600
    valid = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    if not valid or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != expected:
        raise BackupError('expected private directory or single-link file')
    return st


def _inventory(folder: Path, *, snapshot: bool) -> set[str]:
    """Use the same closed file set for live input, verification and restore."""
    _private(folder, directory=True)
    found = set()
    for item in folder.iterdir():
        name = item.name
        if name == 'torrents':
            _private(item, directory=True)
            for child in item.iterdir():
                _private(child)
                if not re.fullmatch(r'[0-9a-f]{32}\.torrent', child.name):
                    raise BackupError('unexpected torrent name')
                found.add('torrents/' + child.name)
            if snapshot and not any(rel.startswith('torrents/') for rel in found):
                raise BackupError('unexpected empty directory')
            continue
        if not snapshot and (name in _RUNTIME or name in _SIDECARS or re.fullmatch(r'\.stop-[0-9a-f]{32}', name)):
            st = item.lstat()
            if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid()
                    or (name in _SIDECARS and not (folder / 'queue.db').is_file())):
                raise BackupError('unsafe runtime file')
            continue
        _private(item)
        if name in _FILES:
            found.add(name)
        elif not snapshot or name != MANIFEST_FILENAME:
            raise BackupError('unexpected file in private state')
    if config.CONFIG_FILENAME not in found:
        raise BackupError('missing configuration')
    return found


@contextlib.contextmanager
def _reader(path: Path):
    st = _private(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        if not os.path.samestat(st, os.fstat(f.fileno())):
            raise BackupError('source changed')
        yield f


@contextlib.contextmanager
def _writer(path: Path):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
        yield f
        f.flush()
        os.fsync(f.fileno())


def _digest(source: Path, copy_to: Path | None = None) -> dict:
    digest, size = hashlib.sha256(), 0
    with _reader(source) as src, (_writer(copy_to) if copy_to else contextlib.nullcontext()) as out:
        for chunk in iter(lambda: src.read(65536), b''):
            digest.update(chunk)
            size += len(chunk)
            if out is not None:
                out.write(chunk)
    return {'sha256': digest.hexdigest(), 'bytes': size}


def _database(path: Path, copy_to: Path | None = None) -> None:
    with _reader(path) as f:
        if f.read(16) != b'SQLite format 3\0':
            raise BackupError('invalid database header')
    # Only the sealed, sidecar-free snapshot is immutable. Live input may have WAL frames.
    uri = path.resolve(strict=True).as_uri() + ('?mode=ro' if copy_to else '?mode=ro&immutable=1')
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
        if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise BackupError('SQLite check failed')
        if copy_to:
            # macOS SQLite can leave a -shm even after switching to DELETE. Only
            # transfer the closed, checkpointed main file from our private staging dir.
            with tempfile.TemporaryDirectory(dir=copy_to.parent) as scratch:
                tmp = Path(scratch) / 'db'
                tmp.touch(mode=0o600, exist_ok=False)
                with contextlib.closing(sqlite3.connect(str(tmp))) as out:
                    db.backup(out)
                    if out.execute('PRAGMA journal_mode=DELETE').fetchone() != ('delete',):
                        raise BackupError('cannot seal database')
                _digest(tmp, copy_to)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise BackupError('duplicate manifest field')
    return obj


def _verified(dest: Path) -> tuple[dict, dict]:
    found = _inventory(dest, snapshot=True)
    with _reader(dest / MANIFEST_FILENAME) as f:
        meta = json.load(f, object_pairs_hook=_unique)
    if (not isinstance(meta, dict) or set(meta) != {'schema_version', 'files'}
            or type(meta['schema_version']) is not int or meta['schema_version'] != 1
            or not isinstance(meta['files'], dict) or set(meta['files']) != found):
        raise BackupError('invalid manifest or file set')
    for rel in found:  # Never use arbitrary manifest keys to construct paths.
        entry = meta['files'][rel]
        if not isinstance(entry, dict) or type(entry.get('bytes')) is not int or entry != _digest(dest / rel):
            raise BackupError('checksum or length mismatch')
    cfg = config.load(dest, snapshot=True)
    if 'queue.db' in found:
        _database(dest / 'queue.db')
    return cfg, meta['files']


def _summary(files: dict) -> dict:
    return {'files': len(files), 'bytes': sum(entry['bytes'] for entry in files.values())}


@contextlib.contextmanager
def _new_folder(dest: Path, files):
    dest.mkdir(mode=0o700)
    original = dest.lstat()
    try:
        _private(dest, directory=True)
        if any(name.startswith('torrents/') for name in files):
            (dest / 'torrents').mkdir(mode=0o700)
        yield
    except BaseException:
        # Clean up only the new private directory created by this operation.
        if dest.exists() and os.path.samestat(original, dest.lstat()):
            shutil.rmtree(dest, ignore_errors=True)
        raise


def _checked(fn):
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise BackupError('private snapshot check failed') from exc
    return run


@_checked
def create(state: Path, destination: Path) -> dict:
    """Caller holds serve.lock. An interrupted snapshot must never look like a live state."""
    dest = _fresh(destination, state, config.load(state))
    files = _inventory(state, snapshot=False)
    with _new_folder(dest, files):
        entries = {}
        # Reserve the snapshot marker before copying any credentials. Only a
        # complete, verifiable manifest is accepted for restore.
        with _writer(dest / MANIFEST_FILENAME) as f:
            for rel in sorted(files):
                if rel == 'queue.db':
                    _database(state / rel, dest / rel)
                    entries[rel] = _digest(dest / rel)
                else:
                    entries[rel] = _digest(state / rel, dest / rel)
            f.write(json.dumps(dict(schema_version=1, files=entries), sort_keys=True).encode())
        return verify(dest)


@_checked
def verify(destination: Path) -> dict:
    return _summary(_verified(_path(destination))[1])


@_checked
def restore(source: Path, target: Path, port: int) -> dict:
    """Rehearse recovery in a new, non-dispatchable state. Never roll back live receipts."""
    source = _path(source)
    cfg, files = _verified(source)
    dest = _fresh(target, source, cfg)
    if port == cfg['port']:
        raise BackupError('use an independent state and another port')
    cfg.update(port=config._validate_port(port), token=secrets.token_urlsafe(32), schema_version=config.SCHEMA_VERSION)
    with _new_folder(dest, files):
        for rel, entry in files.items():
            if rel != config.CONFIG_FILENAME and _digest(source / rel, dest / rel) != entry:
                raise BackupError('snapshot changed')
        config._write_private_json(dest / config.CONFIG_FILENAME, cfg)
        config.load(dest)
    return {'files': len(files), 'port': port, 'dispatch_enabled': False}
