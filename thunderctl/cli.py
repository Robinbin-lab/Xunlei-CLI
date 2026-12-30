"""Command-line interface for thunderctl."""
from __future__ import annotations

import argparse
import base64
import fcntl
import http.client
import json
import os
import re
import signal
import stat
import sys
import threading
import time
import urllib.parse
from contextvars import ContextVar
from pathlib import Path

from . import __version__, config, service, storage, torrent

SCHEMA_VERSION = 1
LOOPBACK_HOST = "127.0.0.1"
HTTP_TIMEOUT_SECONDS = 30.0
WORKER_POLL_SECONDS = 0.25
_text = ContextVar('text', default=False)


class CliError(RuntimeError):
    """Raised when a CLI request or server interaction fails."""


class _JsonArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that reports syntax errors as JSON on stdout."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message: str) -> None:
        _emit({"ok": False, "schema_version": SCHEMA_VERSION, "error": "invalid_arguments",
               "hint": "Check thunderctl --help or thunderctl COMMAND --help."})
        raise SystemExit(2)


def _emit(payload: dict) -> None:
    if _text.get() == 'zh':
        from .localize import render
        print(render(payload), flush=True)
        return
    if not _text.get():
        print(json.dumps(payload), flush=True)
        return
    label = 'Local setup' if 'roots_ready' in payload else 'Result'
    print(f"{label}: {'OK' if payload.get('ok') else 'ERROR'}")
    for key, value in payload.items():
        if key in ('ok', 'schema_version'):
            continue
        if key == 'hints' and isinstance(value, list):
            for item in value:
                print('  - ' + json.dumps(str(item), ensure_ascii=False)[1:-1], flush=True)
            continue
        rendered = json.dumps(value, ensure_ascii=False)
        if type(value) is bool:
            rendered = 'yes' if value else 'no'
        elif value is None:
            rendered = 'unknown'
        elif isinstance(value, str):
            rendered = rendered[1:-1]
        print(f'{key.replace("_", " ")}: {rendered}', flush=True)


def _request_json(
    port: int,
    method: str,
    path: str,
    *,
    token: str | None = None,
    state: Path | None = None,
    body: dict | None = None,
    timeout: float = HTTP_TIMEOUT_SECONDS,
) -> tuple[int, dict]:
    headers: dict[str, str] = {"Accept": "application/json"}
    raw_body: bytes | None = None
    if body is not None:
        raw_body = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    conn = http.client.HTTPConnection(LOOPBACK_HOST, port, timeout=timeout)
    try:
        if token is not None:
            if state is None:
                raise service.ServiceError('service_mismatch')
            # The port can be reused after a crash. Check the same live instance
            # on both sides of connect, before sending any headers or payload.
            run = service.endpoint_run(state, port)
            conn.connect()
            conn.auto_open = False
            if service.endpoint_run(state, port) != run:
                raise service.ServiceError('service_mismatch')
            headers['Authorization'] = f'Bearer {token}'
        conn.request(method, path, body=raw_body, headers=headers)
        resp = conn.getresponse()
        raw_resp = resp.read(65537)
        if len(raw_resp) > 65536:
            raise CliError("unexpected response size")
    except (OSError, http.client.HTTPException) as exc:
        raise CliError('service_unreachable') from exc
    finally:
        conn.close()

    try:
        parsed = json.loads(raw_resp.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        if resp.status >= 400:
            raise CliError(f"HTTP {resp.status}") from exc
        raise CliError("server returned invalid JSON") from exc

    if not isinstance(parsed, dict) or parsed.get("schema_version") != 1:
        raise CliError("invalid v1 response")
    return resp.status, parsed


def _handle_api_response(status_code: int, payload: dict) -> int:
    if not 200 <= status_code < 300 or payload.get("ok") is not True:
        hints = {400: 'Check input, dedicated directory, capacity and prior receipts.',
                 401: 'Check the state and service pairing. Never share the token.',
                 404: 'Check request ID versus numeric task ID.',
                 503: 'Adapter unavailable. Do not enable dispatch to troubleshoot.'}
        _emit({**payload, 'hint': hints.get(status_code, 'Check the receipt before retrying.')})
        return 1
    _emit(payload)
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    if args.root is None:
        if not sys.stdin.isatty():
            raise CliError('init requires --root PATH without a terminal')
        if args.zh:
            from .localize import prompt_root
            args.root = prompt_root()
        else:
            print('Existing absolute download root (blank cancels): ', file=sys.stderr, end='', flush=True)
            args.root = sys.stdin.readline().rstrip('\r\n')
        if not args.root.strip():
            raise CliError('initialization cancelled')
    config.initialize(args.state, args.root, args.port)
    return _show_config(args)


def _show_config(args: argparse.Namespace) -> int:
    state = args.state.expanduser()
    loaded = config.load(state)
    if args.command == 'config':
        if args.check:
            ready = storage.roots_ready(loaded['roots'])
            _emit(dict(ok=ready, schema_version=1, port=loaded['port'], root_count=len(loaded['roots']),
                       roots_ready=ready, hints=[] if ready else ['Check the original mount, permissions and native helpers.']))
            return 0 if ready else 1
        if args.port is not None or args.add_root is not None or args.remove_root is not None or args.rotate_token:
            with service.guard(state):
                fd = _acquire_instance_lock(state)
                try:
                    config.update(state, port=args.port, add_root=args.add_root,
                                  remove_root=args.remove_root, rotate_token=args.rotate_token)
                    loaded = config.load(state)
                finally:
                    _release_instance_lock(fd)
    _emit(
        {
            "ok": True,
            "schema_version": SCHEMA_VERSION,
            "port": loaded["port"],
            "roots": loaded["roots"],
        }
    )
    return 0


def _compat(args: argparse.Namespace) -> int:
    from .adapter import Thunder, _EXPECTED_SHORT_VERSION, _EXPECTED_BUILD_VERSION
    checks = Thunder().diagnostics()
    _emit(dict(ok=all(checks.values()), schema_version=1, version=__version__,
               required_version=_EXPECTED_SHORT_VERSION, required_build=_EXPECTED_BUILD_VERSION,
               **checks, blockers=[k for k, passed in checks.items() if not passed]))
    return 0 if all(checks.values()) else 1


def _doctor(args: argparse.Namespace) -> int:
    from .adapter import Thunder

    state = args.state.expanduser()
    cfg = config.load(state)
    checks = Thunder(state=state).diagnostics()
    checks['roots_ready'] = storage.roots_ready(cfg['roots'])
    dispatch = None
    try:
        status, health = _request_json(cfg['port'], 'GET', '/v1/health', timeout=2)
        if status == 200 and health.get('ok') is True and type(health.get('dispatch_enabled')) is bool:
            dispatch = health['dispatch_enabled']
    except CliError:
        pass
    checks['service_online'] = dispatch is not None
    checks['no_recovery_log'] = not os.path.lexists(state / 'adapter-recovery.json')
    advice = {'roots_ready': 'Check the original mount, permissions and native helpers.',
              'supported_version': 'Requires Thunder 5.80.8 (66675).',
              'session_ready': 'Check the unlocked console, running app and runtime helper.',
              'no_legacy_agent': 'Do not run competing controllers.',
              'service_online': 'Check the configured port and foreground service.',
              'no_recovery_log': 'Stop and review recovery before dispatch.'}
    ok = checks['roots_ready']
    _emit(dict(ok=ok, schema_version=1, **checks, dispatch_enabled=dispatch,
               hints=[advice[k] for k, passed in checks.items() if not passed]))
    return 0 if ok else 1


def _read_torrent(path: Path) -> bytes:
    if not path.is_file():
        raise CliError("expected a regular torrent file")
    with path.open("rb") as source:
        raw = source.read(1048577)
    if len(raw) > 1048576:
        raise CliError("torrent exceeds 1 MiB")
    return raw


def _cmd_inspect(args: argparse.Namespace) -> int:
    info = torrent.inspect(_read_torrent(Path(args.file)))
    _emit({"ok": True, "schema_version": SCHEMA_VERSION, **info})
    return 0


def _demo(args: argparse.Namespace) -> int:
    from . import demo
    _emit(demo.run())
    return 0


def _seconds(value: str) -> int:
    seconds = int(value)
    if not 1 <= seconds <= 300:
        raise argparse.ArgumentTypeError('expected 1–300 seconds')
    return seconds


def _validated_receipt(data: dict, expected: str | None) -> dict:
    rid, state, task = data.get('request_id'), data.get('state'), data.get('task_id')
    valid_task = (type(task) is int and task > 0) if state == 'confirmed' else task is None
    if (data.get('ok') is not True or type(data.get('schema_version')) is not int
            or not isinstance(rid, str) or not re.fullmatch('[0-9a-f]{32}', rid)
            or (expected is not None and rid != expected)
            or state not in ('queued', 'confirmed', 'failed', 'unknown')
            or 'task_id' not in data or not valid_task):
        raise CliError('invalid_receipt')
    return dict(request_id=rid, state=state, task_id=task)


def _track(args: argparse.Namespace) -> int:
    """Only observe the local queue. Never dispatch, reconcile or follow unknown."""
    rid = getattr(args, 'request_id', None)
    if rid is not None and not re.fullmatch('[0-9a-f]{32}', rid):
        raise CliError('invalid_request_id')
    cfg = config.load(args.state)
    deadline = time.monotonic() + getattr(args, 'timeout', HTTP_TIMEOUT_SECONDS)
    out = dict(schema_version=1, ok=False, request_id=rid, task_id=None, state=None)
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            if rid is None:
                method, path, body = 'POST', '/v1/lookup', {'idempotency_key': args.key}
            else:
                method, path, body = 'GET', '/v1/requests/' + rid, None
            status, data = _request_json(cfg['port'], method, path, token=cfg['token'], body=body,
                                         state=args.state.expanduser(),
                                         timeout=min(left, HTTP_TIMEOUT_SECONDS))
            if status != 200:
                raise CliError({404: 'not_found', 401: 'unauthorized'}.get(status, 'lookup_failed'))
            out.update(_validated_receipt(data, rid))
            state = out['state']
            if rid is None or state == 'confirmed':
                _emit(dict(out, ok=True))
                return 0
            if state != 'queued':
                _emit(dict(out, error=state, hint='Stop. Never resend automatically.'))
                return 4
            time.sleep(max(0, min(1, deadline - time.monotonic())))
    except (CliError, service.ServiceError, KeyboardInterrupt) as exc:
        interrupted = isinstance(exc, KeyboardInterrupt)
        _emit(dict(out, error='interrupted' if interrupted else str(exc),
                   hint='Check the original receipt. No match does not prove non-delivery. Do not resend.'))
        return 130 if interrupted else 1
    _emit(dict(out, error='wait_timeout', hint='Still unconfirmed. Keep the request ID; do not resend.'))
    return 3


def _client(args: argparse.Namespace) -> int:
    cfg = config.load(args.state)
    body = None
    token = cfg["token"]
    if args.command == "health":
        path, token = "/v1/health", None
    elif args.command == 'add-link':
        path = '/v1/links'
        line = sys.stdin.buffer.read(4099)
        if line.endswith(b'\n'):
            line = line[:-1].removesuffix(b'\r')
        if len(line) > 4096 or not line.isascii():
            raise CliError('invalid link input')
        body = dict(link=line.decode('ascii'), directory=args.directory, idempotency_key=args.key)
        if args.reserve_bytes is not None:
            body['reserve_bytes'] = args.reserve_bytes
    elif args.command == 'retry-link':
        path = '/v1/links/' + urllib.parse.quote(args.request_id, safe='') + '/retry'
        body = dict(idempotency_key=args.key)
    elif args.command == "add":
        path = "/v1/requests"
        raw = _read_torrent(Path(args.file))
        body = {"torrent_base64": base64.b64encode(raw).decode("ascii"),
                "directory": args.directory, "idempotency_key": args.key}
    elif args.command == "status":
        path = f"/v1/status/{args.task_id}"
    else:
        path = "/v1/requests/" + urllib.parse.quote(args.request_id, safe="")
        if args.command == "reconcile":
            path += "/reconcile"
            body = {}
    method = "GET" if body is None else "POST"
    return _handle_api_response(*_request_json(cfg["port"], method, path, token=token, body=body,
                                                state=args.state.expanduser()))


def _acquire_instance_lock(state: Path) -> int:
    lock_path = state / "serve.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
            raise CliError('unsafe service lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.fchmod(fd, 0o600)
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode("ascii"))
    except BlockingIOError as exc:
        os.close(fd)
        raise CliError("another serve instance is already running for this state") from exc
    except Exception:
        os.close(fd)
        raise
    return fd


def _release_instance_lock(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    os.close(fd)


def _require_account_state(state: Path) -> None:
    # Preferences, unresolved deliveries and the recovery log belong to one account.
    import pwd
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    if Path.home() != home or state != home / "Library/Application Support/thunderctl-public":
        raise CliError("adapter requires the account default state and HOME")


def _maintenance(args: argparse.Namespace) -> int:
    from .adapter import Thunder
    from .queue import Queue

    state = Path(args.state).expanduser()
    _require_account_state(state)
    config.load(state)
    fd = _acquire_instance_lock(state)
    try:
        cfg = config.load(state)
        adapter = Thunder(state=state)
        if args.command == "recover":
            result = {"recovery": adapter.recover(apply=args.apply)}
        else:
            if not (state / "queue.db").is_file():
                raise CliError("no queue to reconcile")
            result = Queue(state, cfg["roots"]).reconcile(args.request_id, adapter)
        ok = result.get("recovery") != "conflict"
        _emit({"schema_version": SCHEMA_VERSION, "ok": ok, **result})
        return 0 if ok else 1
    finally:
        _release_instance_lock(fd)


def _backup(args: argparse.Namespace) -> int:
    from . import backup
    target = args.destination.expanduser()
    if args.verify:
        result = backup.verify(target)
    else:
        state = args.state.expanduser()
        config.load(state)
        with service.guard(state):
            fd = _acquire_instance_lock(state)
            try:
                result = backup.create(state, target)
            finally:
                _release_instance_lock(fd)
    _emit(dict(schema_version=1, ok=True, files=result['files'], bytes=result['bytes']))
    return 0


def _restore(args: argparse.Namespace) -> int:
    from . import backup
    result = backup.restore(args.snapshot.expanduser(), args.to.expanduser(), args.port)
    _emit(dict(schema_version=1, ok=True, **result))
    return 0


def _validate_worker(args: argparse.Namespace) -> None:
    if args.enable_links and not args.enable_dispatch:
        raise CliError('--enable-links requires --enable-dispatch')
    if args.accept_backlog and not args.enable_dispatch:
        raise CliError('invalid_arguments')
    if args.enable_dispatch:
        _require_account_state(args.state.expanduser())


def _service(args: argparse.Namespace) -> int:
    state = args.state.expanduser()
    if args.action != 'start' and (args.enable_links or args.enable_dispatch or args.accept_backlog):
        raise CliError('invalid_arguments')
    if args.action in ('install', 'uninstall'):
        _require_account_state(state)
    _validate_worker(args)
    if args.action in ('status', 'pending'):
        result = service.manage(state, args)
    else:
        config.load(state)
        with service.guard(service.BASE, shared=True), service.guard(state):
            result = service.manage(state, args)
    _emit(dict(ok=True, schema_version=1, **result))
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    with service.guard(service.BASE, shared=True):
        return _run_server(args)


def _run_server(args: argparse.Namespace) -> int:
    from . import api, queue

    state = Path(args.state).expanduser()
    config.load(state)  # validate before creating the lock file
    dispatch = bool(args.enable_dispatch)
    _validate_worker(args)
    lock_fd = _acquire_instance_lock(state)
    stop_event = threading.Event()
    marker = None
    previous_handlers: dict[int, object] = {}

    try:
        cfg = config.load(state)  # a port change may have won the lock
        if args.managed or dispatch:
            service.preflight(state, cfg, args)
        if dispatch:
            from .adapter import Thunder

            adapter = Thunder(state=state)
            adapter.allow_links = args.enable_links
            adapter.preflight()
        else:
            adapter = None

        q = queue.Queue(state, cfg["roots"], capacity_snapshot=adapter.snapshot if adapter else None)
        try:
            server = api.make_server(state, q, adapter, cfg['token'], cfg['port'], dispatch=dispatch)
        except OSError as exc:
            raise service.ServiceError('port_unavailable') from exc

        if threading.current_thread() is threading.main_thread():
            def _handle_signal(_signum, _frame):
                stop_event.set()

            for sig in (signal.SIGINT, signal.SIGTERM):
                previous_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _handle_signal)

        server_error: BaseException | None = None

        def _run_http() -> None:
            nonlocal server_error
            try:
                server.serve_forever(poll_interval=0.2)
            except BaseException as exc:  # pragma: no cover - defensive handoff
                server_error = exc
            finally:
                stop_event.set()

        http_thread = threading.Thread(target=_run_http, name="thunderctl-http", daemon=True)
        http_thread.start()

        try:
            marker = service.publish(lock_fd, state, cfg['port'], args)
            _emit(
                {
                    "ok": True,
                    "schema_version": SCHEMA_VERSION,
                    "event": "listening",
                    "port": server.server_address[1],
                    "dispatch_enabled": dispatch,
                }
            )
            while not stop_event.is_set():
                if marker is not None and os.path.lexists(marker):
                    break
                if dispatch:
                    try:
                        q.tick(adapter, dispatch=True)
                    except Exception as exc:
                        raise CliError("worker stopped; inspect the last receipt") from exc
                stop_event.wait(WORKER_POLL_SECONDS)
        finally:
            server.shutdown()
            try:
                os.ftruncate(lock_fd, 0)  # Withdraw readiness before giving up the port.
            finally:
                server.server_close()
                http_thread.join(timeout=5.0)

        if server_error is not None:
            raise CliError(f"http server failed: {server_error}") from server_error
        return 0
    finally:
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)
        try:
            if marker is not None:
                marker.unlink(missing_ok=True)
        finally:
            _release_instance_lock(lock_fd)


def _build_parser() -> argparse.ArgumentParser:
    state_parent = argparse.ArgumentParser(add_help=False)
    state_parent.add_argument("--state", type=Path, default=argparse.SUPPRESS)

    from .discovery import POLICY, describe
    parser = _JsonArgumentParser(prog="thunderctl", description='Agents: start with thunderctl describe (JSON). Try demo offline.')
    human = parser.add_mutually_exclusive_group()
    human.add_argument('--text', action='store_true', help='human output instead of default JSON')
    human.add_argument('--zh', action='store_true', help='中文提示与诊断（默认输出 JSON）')
    parser.add_argument("--state", type=Path, default=config.DEFAULT_STATE, help="state directory path")
    parser.add_argument("--version", action="version", version=f"thunderctl {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    info = subparsers.add_parser('describe', help='offline JSON command catalog, arguments and safety policy')
    info.add_argument('name', nargs='?', choices=sorted(POLICY), help='command to explain')
    def show(ns):
        _emit(describe(parser, ns.name))
        return 0
    info.set_defaults(handler=show)
    compat = subparsers.add_parser('compat', help='read-only app and controller checks; no config required')
    compat.set_defaults(handler=_compat)

    p_init = subparsers.add_parser("init", parents=[state_parent], help="initialize state and config")
    p_init.add_argument("--root", help="existing absolute root; prompts in a terminal if omitted")
    p_init.add_argument("--port", type=int, default=config.DEFAULT_PORT, help="loopback HTTP port")
    p_init.set_defaults(handler=_cmd_init)

    cfg = subparsers.add_parser('config', parents=[state_parent], help='show roots and port or change one setting while stopped')
    setting = cfg.add_mutually_exclusive_group()
    setting.add_argument('--check', action='store_true', help='validate pinned roots without printing paths or contacting Thunder')
    setting.add_argument('--port', type=int, help='change loopback port')
    setting.add_argument('--add-root', metavar='PATH', help='pin another existing, separate root')
    setting.add_argument('--remove-root', metavar='PATH', help='unpin an unused root; never removes files')
    setting.add_argument('--rotate-token', action='store_true', help='invalidate the old bearer token; never print either token')
    cfg.set_defaults(handler=_show_config)
    snapshot = subparsers.add_parser('backup', parents=[state_parent], help='save stopped private state or verify a backup')
    snapshot.add_argument('destination', type=Path, help='absolute private snapshot directory outside downloads and state')
    snapshot.add_argument('--verify', action='store_true', help='verify only, without restoring or reading active state')
    snapshot.set_defaults(handler=_backup)
    restore = subparsers.add_parser('restore', help='verify then recover to a new isolated state; never start a service')
    restore.add_argument('snapshot', type=Path, help='absolute path to a trusted private backup')
    restore.add_argument('--to', type=Path, required=True, help='new non-default state directory')
    restore.add_argument('--port', type=int, required=True, help='choose a different unused loopback port')
    restore.set_defaults(handler=_restore)
    doctor = subparsers.add_parser('doctor', parents=[state_parent], help='check local setup and report service separately')
    doctor.set_defaults(handler=_doctor)

    worker = argparse.ArgumentParser(add_help=False)
    worker.add_argument('--enable-dispatch', action='store_true', help='opt in to delivery for this run only')
    worker.add_argument('--enable-links', action='store_true', help='also permit experimental AX link dispatch')
    worker.add_argument('--accept-backlog', action='store_true', help='permit reviewed queued work on dispatch start')
    svc = subparsers.add_parser('service', parents=[state_parent, worker],
                                help='manage background workers and optional queue-only login startup')
    svc.add_argument('action', choices=service.ACTIONS,
                     help='only start accepts delivery flags; install/uninstall manage next login, not this session')
    svc.set_defaults(handler=_service)
    p_serve = subparsers.add_parser('serve', parents=[state_parent, worker], help='run foreground HTTP service')
    p_serve.add_argument('--managed', action='store_true', help='participate in cooperative service stop (used by service start)')
    p_serve.set_defaults(handler=_cmd_serve)

    p_health = subparsers.add_parser("health", parents=[state_parent], help="check service health")
    p_health.set_defaults(handler=_client)

    p_add = subparsers.add_parser("add", parents=[state_parent], help="enqueue a torrent request")
    p_add.add_argument("file", help="path to .torrent file")
    p_add.add_argument("--dir", dest="directory", required=True, help="absolute task directory")
    p_add.add_argument("--key", required=True, help="idempotency key")
    p_add.set_defaults(handler=_client)

    direct = subparsers.add_parser('add-link', parents=[state_parent], help='read one link from stdin until EOF')
    direct.add_argument('--reserve-bytes', type=int, help='required only for magnets without xl')
    direct.add_argument('--dir', dest='directory', required=True)
    direct.add_argument('--key', required=True)
    direct.set_defaults(handler=_client)

    retry = subparsers.add_parser('retry-link', parents=[state_parent], help='explicit retry of one failed unsent link')
    retry.add_argument('request_id', metavar='ID')
    retry.add_argument('--key', required=True, help='new key for this attempt')
    retry.set_defaults(handler=_client)

    demo = subparsers.add_parser('demo', help='simulate one task offline; no setup or Thunder needed')
    demo.set_defaults(handler=_demo)
    lookup = subparsers.add_parser('lookup', parents=[state_parent], help='recover a receipt without submitting')
    lookup.add_argument('--key', required=True, help='original idempotency key')
    lookup.set_defaults(handler=_track)
    wait = subparsers.add_parser('wait', parents=[state_parent], help='wait for a task ID, not download completion')
    wait.add_argument('request_id', metavar='ID')
    wait.add_argument('--timeout', type=_seconds, default=30, help='poll budget in seconds (1–300, default 30)')
    wait.set_defaults(handler=_track)

    p_req = subparsers.add_parser("request", parents=[state_parent], help="query request receipt")
    p_req.add_argument("request_id", metavar="ID", help="request ID")
    p_req.set_defaults(handler=_client)

    p_rec = subparsers.add_parser("reconcile", parents=[state_parent], help="reconcile request state")
    p_rec.add_argument("request_id", metavar="ID", help="request ID")
    p_rec.add_argument("--standalone", action="store_true", help="check once with serve stopped; never dispatch")
    p_rec.set_defaults(handler=lambda ns: _maintenance(ns) if ns.standalone else _client(ns))

    recovery = subparsers.add_parser("recover", parents=[state_parent], help="preview preference recovery")
    recovery.add_argument("--apply", action="store_true", help="restore and verify pending preferences")
    recovery.set_defaults(handler=_maintenance)

    p_status = subparsers.add_parser("status", parents=[state_parent], help="query adapter task status")
    p_status.add_argument("task_id", metavar="TASK_ID", type=int, help="numeric task ID")
    p_status.set_defaults(handler=_client)

    p_inspect = subparsers.add_parser("inspect", parents=[state_parent], help="inspect a .torrent file")
    p_inspect.add_argument("file", help="path to .torrent file")
    p_inspect.set_defaults(handler=_cmd_inspect)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    raw = sys.argv[1:] if argv is None else argv
    args = argparse.Namespace(command=None)
    mode = _text.set('zh' if raw and raw[0] == '--zh' else False)
    try:
        args = parser.parse_args(raw)
        _text.set('zh' if args.zh else args.text)
        return args.handler(args)
    except Exception as exc:
        error = str(exc) if isinstance(exc, (CliError, config.ConfigError, service.ServiceError, torrent.MetadataError)) else "operation_failed"
        hint = 'Check permissions, native helpers and configuration with thunderctl doctor.'
        if isinstance(exc, service.ServiceError):
            hint = service.HINTS.get(error, 'Check service status and configuration. Do not repeat an unconfirmed start.')
        elif args.command == 'restore':
            hint = 'Verify the snapshot. Choose a new non-default state directory and another port.'
        elif args.command == 'backup':
            hint = 'Check private paths and integrity. Creating a backup requires a stopped service and a new directory.'
        elif isinstance(exc, config.ConfigError):
            hint = 'Check --state and private permissions. For new state use init --root PATH.'
        elif isinstance(exc, storage.StorageError):
            error = 'invalid_root'
            hint = 'Choose an existing absolute directory on a writable mounted volume, without symlinks.'
        elif isinstance(exc, torrent.MetadataError):
            hint = 'Use a valid BitTorrent v1 file up to 1 MiB.'
        elif isinstance(exc, FileNotFoundError) and args.command == 'init':
            hint = 'Check native helpers: run make build from source or reinstall.'
        elif args.command in ('add', 'add-link', 'retry-link'):
            hint = 'Check service and receipt. Never resend automatically or change the key.'
        elif error == 'service_unreachable':
            hint = 'Check the configured port and foreground service with thunderctl doctor.'
        _emit({"ok": False, "schema_version": SCHEMA_VERSION, "error": error, 'hint': hint})
        return 1
    finally:
        _text.reset(mode)
