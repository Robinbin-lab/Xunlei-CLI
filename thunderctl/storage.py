"""Path ownership and volume identity at the download boundary; no Thunder writes."""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unicodedata

def helper(name):
    base = pathlib.Path(__file__).resolve().parent.parent
    return (base if (base / '.install-manifest.json').is_file() else base / '.build') / name


HELPER = helper('thunder-runtime-helper')


class StorageError(ValueError):
    pass


class InsufficientCapacity(StorageError):
    """A verified volume does not have enough free space for the budget."""


def absolute_directory(value):
    if not isinstance(value, (str, os.PathLike)):
        raise StorageError('directory must be a path string')
    p = pathlib.Path(value)
    if not p.is_absolute() or '..' in p.parts:
        raise StorageError('absolute directory without .. required')
    # Reject symlinks instead of silently changing the requested disk/path.
    for part in (p,) + tuple(p.parents):
        if part.is_symlink():
            raise StorageError('symlink directory component is not accepted: ' + str(part))
    return p


def volume(path):
    return json.loads(subprocess.check_output([str(HELPER), 'volume', str(path)],
                                              text=True, timeout=10, stderr=subprocess.DEVNULL))


def pin_root(value, probe=volume):
    root = absolute_directory(value)
    if not root.is_dir():
        raise StorageError('download root must already exist; never create a missing mount')
    v = probe(root)
    if (not v.get('uuid') or v.get('read_only') or not pathlib.Path(v['mount_path']).is_dir()
            or not os.access(root, os.W_OK | os.X_OK)):
        raise StorageError('writable volume with stable UUID required')
    return {'path': str(root), 'volume_uuid': v['uuid'], 'mount_path': v['mount_path']}


def paths_overlap(a, b):
    """Conservative on case-insensitive and normalization-insensitive volumes."""
    pa, pb = (pathlib.Path(unicodedata.normalize('NFC', str(x)).casefold()) for x in (a, b))
    return pa == pb or pa in pb.parents or pb in pa.parents


def roots_ready(roots):
    try:
        return all(pin_root(r['path'], probe=volume) == r for r in roots)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return False


def destination_root(destination, roots):
    dest = absolute_directory(destination)
    candidates = [r for r in roots if pathlib.Path(r['path']) in dest.parents]
    if not candidates:
        raise StorageError('destination must be a task directory strictly inside a configured download root')
    root = max(candidates, key=lambda r: len(pathlib.Path(r['path']).parts))
    return dest, root


def validate(destination, roots, needed_bytes, reserve_bytes=67108864, create=False, require_empty=True, probe=volume):
    if type(needed_bytes) is not int or needed_bytes < 0 or type(reserve_bytes) is not int or reserve_bytes < 0:
        raise StorageError('capacity budget must be nonnegative integer bytes')
    dest, root = destination_root(destination, roots)
    base = absolute_directory(root['path'])
    if not base.is_dir():
        raise StorageError('download root unavailable; not creating it')
    anchor = dest
    while not anchor.exists():
        anchor = anchor.parent
    v = probe(anchor)
    if v.get('uuid') != root['volume_uuid'] or v.get('mount_path') != root['mount_path'] or v.get('read_only'):
        raise StorageError('mounted volume identity differs from pinned root')
    free = shutil.disk_usage(anchor).free
    if free < needed_bytes + reserve_bytes:
        raise InsufficientCapacity('insufficient free capacity including reserve')
    if create:
        # Recheck each parent; never use mkdir(parents=True) across a missing mount.
        for p in reversed((dest,) + tuple(x for x in dest.parents if x != base and base in x.parents)):
            if not p.exists():
                p.mkdir()
            absolute_directory(p)
            current = probe(p)
            if current['uuid'] != root['volume_uuid'] or current['mount_path'] != root['mount_path']:
                raise StorageError('volume changed while preparing destination')
    if dest.exists():
        if not dest.is_dir() or (require_empty and any(dest.iterdir())):
            raise StorageError('a dedicated empty task directory is required')
        if not os.access(dest, os.W_OK | os.X_OK):
            raise StorageError('destination is not writable/searchable')
    if create:
        # access(2) alone does not establish TCC/ACL write permission.
        with tempfile.NamedTemporaryFile(prefix='.thunderctl-write-probe-', dir=str(dest)) as f:
            f.write(b'thunderctl storage probe\n'); f.flush(); os.fsync(f.fileno())
    return {'directory': str(dest), 'root': root, 'volume': v, 'available_bytes': free,
            'budget_bytes': needed_bytes, 'reserve_bytes': reserve_bytes}
