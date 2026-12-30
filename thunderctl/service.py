"""Current-user workers. Stop only via a per-run marker, never by PID or HTTP."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import secrets
import stat
import subprocess
import time

from . import __version__, config, queue, storage

BASE = Path(__file__).resolve().parent.parent
LABEL = 'local.thunderctl.public'
ACTIONS = ('status', 'pending', 'start', 'stop', 'restart', 'install', 'uninstall')
HINTS = {
    'service_busy': 'Check service status. Stop the matching server and wait for maintenance to finish.',
    'installation_required': 'Use the installed executable from a trusted prefix; check its install manifest.',
    'login_conflict': 'Review the existing login file privately. It was not replaced or removed.',
    'not_our_worker': 'Stop a foreground server in its terminal or use the matching installed executable.',
    'start_failed': 'Check the port, config --check and service status. Use compat before real dispatch.',
    'start_unconfirmed': 'Check service status. A worker may still start; do not retry or submit.',
    'stop_pending': 'Stopping after the current operation. Check service status before making changes.',
    'roots_unavailable': 'Check the original mount, permissions and native helpers.',
    'unresolved_delivery': 'Stop and review recovery and unknown receipts before enabling delivery.',
    'queued_links_disabled': 'Queued links require a separate review. Never enable links automatically.',
    'backlog_review_required': 'Review all queued receipts before explicitly accepting the backlog for this start.',
    'port_unavailable': 'Choose an unused loopback port while stopped. Do not stop an unrelated service.',
    'service_mismatch': 'Check service status, installation, state and port. No credentials sent. Do not resubmit.',
}


class ServiceError(RuntimeError):
    """Stable, non-sensitive error code."""


@contextlib.contextmanager
def guard(directory: Path, *, shared=False):
    """Serialize management; a running installation also blocks in-place upgrades."""
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_NB | (fcntl.LOCK_SH if shared else fcntl.LOCK_EX))
        except BlockingIOError as exc:
            raise ServiceError('service_busy') from exc
        yield
    finally:
        os.close(fd)


def launcher() -> Path:
    path = BASE.parents[1] / 'bin/thunderctl'
    try:
        manifest = json.loads((BASE / '.install-manifest.json').read_bytes())
        if (manifest['app'] == 'thunderctl' and path.is_file() and not path.is_symlink()
                and os.access(path, os.X_OK) and manifest['files']['bin/thunderctl'] ==
                hashlib.sha256(path.read_bytes()).hexdigest()):
            return path
    except (OSError, ValueError, TypeError, KeyError):
        pass
    raise ServiceError('installation_required')


def _login(state: Path, action='status') -> str:
    """Manage only our exact login file. Never bootstrap or unload a system job."""
    if state != config.DEFAULT_STATE:
        if action != 'status':
            raise ServiceError('login_default_only')
        return 'unavailable'
    folder = Path.home() / 'Library/LaunchAgents'
    path = folder / (LABEL + '.plist')
    if action == 'status' and not os.path.lexists(path):
        return 'not_installed'
    content = plistlib.dumps(dict(Label=LABEL, ProgramArguments=[str(launcher()), 'serve', '--managed'],
                                 RunAtLoad=True, KeepAlive=False, Umask=0o077,
                                 LimitLoadToSessionType='Aqua', ProcessType='Background'))
    storage.absolute_directory(folder)
    if os.path.lexists(path):
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size != len(content) or path.read_bytes() != content):
            raise ServiceError('login_conflict')
        if action != 'uninstall':
            return 'installed'
        path.unlink()
    elif action == 'install':
        folder.mkdir(mode=0o700, exist_ok=True)
        tmp = folder / ('.' + LABEL + '.' + secrets.token_hex(8))
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.link(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return 'installed'
    return 'not_installed'


def _owner() -> str:
    return hashlib.sha256(os.fsencode(BASE)).hexdigest()


def publish(fd: int, state: Path, port: int, args) -> Path | None:
    """Publish readiness on the *held* serve lock after binding the HTTP port."""
    run = secrets.token_hex(16)
    record = dict(pid=os.getpid(), run=run, owner=_owner(), version=__version__, port=port,
                  managed=args.managed, dispatch_enabled=args.enable_dispatch, links_enabled=args.enable_links)
    os.ftruncate(fd, 0)
    os.lseek(fd, 0, os.SEEK_SET)
    os.write(fd, json.dumps(record).encode('ascii'))
    return state / ('.stop-' + run) if args.managed else None


def _current(state: Path) -> dict | None:
    try:
        fd = os.open(state / 'serve.lock', os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as f:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid()
                or st.st_mode & 0o077):
            raise ServiceError('service_busy')
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return None  # Ignore stale metadata after a crash.
        except BlockingIOError:
            pass
        try:
            info = json.loads(f.read(2048))
            if (isinstance(info, dict) and re.fullmatch('[0-9a-f]{32}', info['run'])
                    and type(info['port']) is int and type(info['pid']) is int
                    and all(type(info[k]) is bool for k in ('managed', 'dispatch_enabled', 'links_enabled'))
                    and isinstance(info['version'], str) and isinstance(info['owner'], str)):
                return info
        except (ValueError, KeyError, TypeError):
            pass
    raise ServiceError('service_busy')  # Maintenance, old server or not yet bound.


def endpoint_run(state: Path, port: int) -> str:
    """Pair a CLI connection with a live local server, not just a responding port."""
    current = _current(state)
    if (not current or current['port'] != port or current['owner'] != _owner()
            or current['version'] != __version__):
        raise ServiceError('service_mismatch')
    return current['run']


def _stop(state: Path, info: dict) -> None:
    if not info['managed'] or info['owner'] != _owner():
        raise ServiceError('not_our_worker')
    marker = state / ('.stop-' + info['run'])
    try:
        os.close(os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        pass
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        try:
            current = _current(state)
        except ServiceError:
            # Readiness is withdrawn before the socket closes. Accepted requests
            # may still be draining; the lock must remain exclusive until done.
            time.sleep(0.1)
            continue
        if current is None:
            return
        if current['run'] != info['run']:
            raise ServiceError('service_busy')
        time.sleep(0.1)
    raise ServiceError('stop_pending')


def _start(state: Path, args) -> dict:
    cmd = [str(launcher()), '--state', str(state.absolute()), 'serve', '--managed']
    for key in ('enable_dispatch', 'enable_links', 'accept_backlog'):
        if getattr(args, key):
            cmd.append('--' + key.replace('_', '-'))
    # No inherited terminal handles, secrets or proxy settings. No auto-respawn.
    env = {'HOME': str(Path.home()), 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LANG': 'en_US.UTF-8'}
    child = subprocess.Popen(cmd, cwd='/', env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise ServiceError('start_failed')
        try:
            info = _current(state)
        except ServiceError:
            info = None
        if info and info['pid'] == child.pid and info['managed'] and info['owner'] == _owner():
            return info
        time.sleep(0.1)
    raise ServiceError('start_unconfirmed')


def preflight(state: Path, cfg: dict, args) -> None:
    if not storage.roots_ready(cfg['roots']):
        raise ServiceError('roots_unavailable')
    if args.enable_dispatch:
        pending = queue.counts(state)
        if pending['unknown'] or os.path.lexists(state / 'adapter-recovery.json'):
            raise ServiceError('unresolved_delivery')
        if pending['queued_links'] and not args.enable_links:
            raise ServiceError('queued_links_disabled')
        if pending['queued'] and not args.accept_backlog:
            raise ServiceError('backlog_review_required')


def manage(state: Path, args) -> dict:
    """Caller holds a directory lock for mutations. Only start can opt into delivery."""
    cfg = config.load(state)
    action = args.action
    if action == 'pending':
        return dict(pending=queue.pending(state))
    current = _current(state)
    if action in ('install', 'uninstall'):
        if current:
            raise ServiceError('service_busy')
        return dict(login=_login(state, action))
    if action in ('stop', 'restart') and current:
        _stop(state, current)
        current = None
    if action in ('start', 'restart'):
        if current:
            raise ServiceError('service_busy')
        preflight(state, cfg, args)
        current = _start(state, args)
    result = dict(running=current is not None, port=cfg['port'])
    if current:
        result.update({k: current[k] for k in ('managed', 'version', 'dispatch_enabled', 'links_enabled')})
        result['same_installation'] = current['owner'] == _owner()
        result['same_port'] = current['port'] == cfg['port']
    if action == 'status':
        result.update(login=_login(state), queue_counts=queue.counts(state),
                      recovery_pending=os.path.lexists(state / 'adapter-recovery.json'))
    return result
