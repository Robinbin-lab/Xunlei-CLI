"""Command-line interface for thunderctl."""
from __future__ import annotations

import argparse
import base64
import fcntl
import http.client
import json
import os
import signal
import threading
import urllib.parse
from pathlib import Path

from . import __version__, config, torrent

SCHEMA_VERSION = 1
LOOPBACK_HOST = "127.0.0.1"
HTTP_TIMEOUT_SECONDS = 30.0
WORKER_POLL_SECONDS = 0.25


class CliError(RuntimeError):
    """Raised when a CLI request or server interaction fails."""


class _JsonArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that reports syntax errors as JSON on stdout."""

    def error(self, message: str) -> None:
        _emit({"ok": False, "schema_version": SCHEMA_VERSION, "error": message})
        raise SystemExit(2)


def _emit(payload: dict) -> None:
    print(json.dumps(payload), flush=True)


def _request_json(
    port: int,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict | None = None,
) -> tuple[int, dict]:
    headers: dict[str, str] = {"Accept": "application/json"}
    raw_body: bytes | None = None
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        raw_body = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    conn = http.client.HTTPConnection(LOOPBACK_HOST, port, timeout=HTTP_TIMEOUT_SECONDS)
    try:
        conn.request(method, path, body=raw_body, headers=headers)
        resp = conn.getresponse()
        raw_resp = resp.read(65537)
        if len(raw_resp) > 65536:
            raise CliError("unexpected response size")
    except (OSError, http.client.HTTPException) as exc:
        raise CliError(f"request to {LOOPBACK_HOST}:{port} failed: {exc}") from exc
    finally:
        conn.close()

    try:
        parsed = json.loads(raw_resp.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        if resp.status >= 400:
            raise CliError(f"HTTP {resp.status}: {resp.reason}") from exc
        raise CliError("server returned invalid JSON") from exc

    if not isinstance(parsed, dict) or parsed.get("schema_version") != 1:
        raise CliError("invalid v1 response")
    return resp.status, parsed


def _handle_api_response(status_code: int, payload: dict) -> int:
    _emit(payload)
    if not 200 <= status_code < 300 or payload.get("ok") is not True:
        return 1
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    config.initialize(args.state, args.root, args.port)
    loaded = config.load(args.state)
    _emit(
        {
            "ok": True,
            "schema_version": SCHEMA_VERSION,
            "port": loaded["port"],
            "roots": loaded["roots"],
        }
    )
    return 0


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


def _client(args: argparse.Namespace) -> int:
    cfg = config.load(args.state)
    body = None
    token = cfg["token"]
    if args.command == "health":
        path, token = "/v1/health", None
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
    return _handle_api_response(*_request_json(cfg["port"], method, path, token=token, body=body))


def _acquire_instance_lock(state: Path) -> int:
    lock_path = state / "serve.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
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
    cfg = config.load(state)
    fd = _acquire_instance_lock(state)
    try:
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


def _cmd_serve(args: argparse.Namespace) -> int:
    from . import api, queue

    state = Path(args.state).expanduser()
    cfg = config.load(state)
    dispatch = bool(args.enable_dispatch)

    if dispatch:
        _require_account_state(state)
    lock_fd = _acquire_instance_lock(state)
    stop_event = threading.Event()
    previous_handlers: dict[int, object] = {}

    try:
        if dispatch:
            from .adapter import Thunder

            adapter = Thunder(state=state)
            adapter.preflight()
        else:
            adapter = None

        q = queue.Queue(state, cfg["roots"], capacity_snapshot=adapter.snapshot if adapter else None)
        server = api.make_server(
            state,
            q,
            adapter,
            cfg["token"],
            cfg["port"],
            dispatch=dispatch,
        )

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
                if dispatch:
                    try:
                        q.tick(adapter, dispatch=True)
                    except Exception as exc:
                        raise CliError("worker stopped; inspect the last receipt") from exc
                stop_event.wait(WORKER_POLL_SECONDS)
        finally:
            server.shutdown()
            server.server_close()
            http_thread.join(timeout=5.0)

        if server_error is not None:
            raise CliError(f"http server failed: {server_error}") from server_error
        return 0
    finally:
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)
        _release_instance_lock(lock_fd)


def _build_parser() -> argparse.ArgumentParser:
    state_parent = argparse.ArgumentParser(add_help=False)
    state_parent.add_argument("--state", type=Path, default=argparse.SUPPRESS)

    parser = _JsonArgumentParser(prog="thunderctl")
    parser.add_argument("--state", type=Path, default=config.DEFAULT_STATE, help="state directory path")
    parser.add_argument("--version", action="version", version=f"thunderctl {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    p_init = subparsers.add_parser("init", parents=[state_parent], help="initialize state and config")
    p_init.add_argument("--root", required=True, help="pinned download root path")
    p_init.add_argument("--port", type=int, default=config.DEFAULT_PORT, help="loopback HTTP port")
    p_init.set_defaults(handler=_cmd_init)

    p_serve = subparsers.add_parser("serve", parents=[state_parent], help="run foreground HTTP service")
    p_serve.add_argument(
        "--enable-dispatch",
        action="store_true",
        help="enable adapter dispatch (disabled by default)",
    )
    p_serve.set_defaults(handler=_cmd_serve)

    p_health = subparsers.add_parser("health", parents=[state_parent], help="check service health")
    p_health.set_defaults(handler=_client)

    p_add = subparsers.add_parser("add", parents=[state_parent], help="enqueue a torrent request")
    p_add.add_argument("file", help="path to .torrent file")
    p_add.add_argument("--dir", dest="directory", required=True, help="absolute task directory")
    p_add.add_argument("--key", required=True, help="idempotency key")
    p_add.set_defaults(handler=_client)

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
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except Exception as exc:
        error = str(exc) if isinstance(exc, (CliError, config.ConfigError, torrent.MetadataError)) else "operation_failed"
        _emit({"ok": False, "schema_version": SCHEMA_VERSION, "error": error})
        return 1
