"""Loopback HTTP API server for thunderctl."""
from __future__ import annotations

import base64, binascii, hmac, json, re, socket, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional

SCHEMA_VERSION = 1
MAX_BODY_BYTES = 2 * 1024 * 1024
_REQ_ID_RE = re.compile(r"^/v1/requests/([A-Za-z0-9_-]{1,64})$")
_RECONCILE_RE = re.compile(r"^/v1/requests/([A-Za-z0-9_-]{1,64})/reconcile$")
_STATUS_RE = re.compile(r"^/v1/status/([0-9]{1,18})$")
_REQ_KEYS = frozenset({"torrent_base64", "directory", "idempotency_key"})
_SEC_HDRS = (("Content-Type", "application/json; charset=utf-8"), ("Connection", "close"),
             ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"))


class _APIError(Exception):
    def __init__(self, status: int, error: str, extra: Optional[dict[str, str]] = None) -> None:
        self.status, self.error, self.extra = status, error, extra


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError("duplicate key")
        obj[k] = v
    return obj


def _decode_strict_b64(text: str) -> bytes:
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise _APIError(400, "invalid_base64") from exc
    if not raw or base64.b64encode(raw).decode("ascii") != text:
        raise _APIError(400, "invalid_base64")
    return raw


class _APIServer(ThreadingHTTPServer):
    allow_reuse_address = True
    # Drain accepted requests before releasing the state lock for maintenance.
    daemon_threads = False

    def __init__(self, addr: tuple[str, int], handler: type[BaseHTTPRequestHandler], *,
                 state: Path, queue: Any, adapter: Any, token: str, dispatch: bool, timeout: float) -> None:
        self.state, self.queue, self.adapter = state, queue, adapter
        self.token_bytes, self.dispatch, self.lock, self.timeout = token.encode("utf-8"), dispatch, threading.Lock(), timeout
        super().__init__(addr, handler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Suppress stderr tracebacks to avoid leaking tokens or resource details."""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _APIServer

    def log_message(self, format: str, *args: object) -> None:
        """Suppress access logs so tokens and resource details are never logged."""

    def send_error(self, code: int, message: Optional[str] = None, explain: Optional[str] = None) -> None:
        self._send_json(code, {"ok": False, "schema_version": SCHEMA_VERSION, "error": "request_error"})

    def _send_json(self, status: int, payload: dict[str, Any], extra: Optional[dict[str, str]] = None) -> None:
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        self.close_connection = True
        try:
            self.send_response(status)
            for k, v in _SEC_HDRS + (("Content-Length", str(len(body))),) + tuple((extra or {}).items()):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass

    def _check_request(self) -> None:
        if self.headers.get_all("Origin"):
            raise _APIError(403, "origin_not_allowed")
        port = self.server.server_address[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"} | ({"127.0.0.1", "localhost"} if port == 80 else set())
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0].lower() not in allowed:
            raise _APIError(403, "invalid_host")
        if self.requestline.split()[1].startswith("//") or not self.path.startswith("/") or self.path.startswith("//") or "://" in self.path or any(ord(c) < 32 or ord(c) == 127 for c in self.path):
            raise _APIError(400, "invalid_target")

    def _check_auth(self) -> None:
        auths = self.headers.get_all("Authorization") or []
        if len(auths) == 1:
            scheme, sep, tok = auths[0].partition(" ")
            if sep and scheme.lower() == "bearer" and tok and hmac.compare_digest(tok.encode("utf-8"), self.server.token_bytes):
                return
        raise _APIError(401, "unauthorized", {"WWW-Authenticate": "Bearer"})

    def _read_json_object(self) -> dict[str, Any]:
        if self.headers.get_all("Transfer-Encoding"):
            raise _APIError(400, "unsupported_transfer_encoding")
        lengths = self.headers.get_all("Content-Length") or []
        if not lengths:
            raise _APIError(411, "length_required")
        if len(lengths) != 1 or not (lengths[0].isascii() and lengths[0].isdigit()):
            raise _APIError(400, "invalid_content_length")
        if len(lengths[0]) > 9 or (length := int(lengths[0])) > MAX_BODY_BYTES:
            raise _APIError(413, "payload_too_large")
        ctypes = self.headers.get_all("Content-Type") or []
        if len(ctypes) != 1 or ctypes[0].split(";", 1)[0].strip().lower() != "application/json":
            raise _APIError(415, "unsupported_media_type")
        try:
            raw = self.rfile.read(length)
        except (TimeoutError, socket.timeout) as exc:
            raise _APIError(408, "request_timeout") from exc
        except OSError as exc:
            raise _APIError(400, "incomplete_body") from exc
        if len(raw) != length:
            raise _APIError(400, "incomplete_body")
        try:
            obj = json.loads(raw.decode("utf-8"), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()), object_pairs_hook=_unique_pairs)
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise _APIError(400, "invalid_json") from exc
        if not isinstance(obj, dict):
            raise _APIError(400, "invalid_payload")
        return obj

    def _call(self, fn: Callable[..., dict[str, Any]], *args: Any) -> dict[str, Any]:
        try:
            with self.server.lock:
                res = fn(*args)
        except KeyError as exc:
            raise _APIError(404, "not_found") from exc
        except ValueError as exc:
            raise _APIError(400, "invalid_request") from exc
        except Exception as exc:
            raise _APIError(500, "internal_error") from exc
        if not isinstance(res, dict):
            raise _APIError(500, "internal_error")
        return {**res, "ok": True, "schema_version": SCHEMA_VERSION}

    def _route(self) -> tuple[int, dict[str, Any]]:
        self._check_request()
        if self.command == "GET" and self.path == "/v1/health":
            return 200, {"ok": True, "schema_version": SCHEMA_VERSION, "dispatch_enabled": self.server.dispatch}
        self._check_auth()
        if self.path == "/v1/health":
            raise _APIError(405, "method_not_allowed")
        if self.path == '/v1/lookup':
            if self.command != 'POST':
                raise _APIError(405, 'method_not_allowed')
            p = self._read_json_object()
            key = p.get('idempotency_key')
            if (set(p) != {'idempotency_key'} or not isinstance(key, str)
                    or not key.strip() or '\x00' in key):
                raise _APIError(400, 'invalid_payload')
            return 200, self._call(self.server.queue.lookup, key)
        retry = re.fullmatch(r'/v1/links/([0-9a-f]{32})/retry', self.path)
        if self.path == '/v1/links' or retry:
            if self.command != 'POST':
                raise _APIError(405, 'method_not_allowed')
            if self.server.dispatch and not getattr(self.server.adapter, 'allow_links', False):
                raise _APIError(503, 'links_disabled')
            p = self._read_json_object()
            if retry:
                if set(p) != {'idempotency_key'} or not isinstance(p['idempotency_key'], str) or '\x00' in p['idempotency_key']:
                    raise _APIError(400, 'invalid_payload')
                return 202, self._call(self.server.queue.retry_link, retry[1], p['idempotency_key'])
            if 'reserve_bytes' in p and type(p['reserve_bytes']) is not int:
                raise _APIError(400, 'invalid_payload')
            budget = p.pop('reserve_bytes', None)
            if set(p) != {'link', 'directory', 'idempotency_key'} or not all(
                    isinstance(v, str) and v.strip() and '\x00' not in v for v in p.values()):
                raise _APIError(400, 'invalid_payload')
            return 202, self._call(self.server.queue.enqueue_link, p['link'], p['directory'], p['idempotency_key'], budget)
        if (redo := re.fullmatch(r'/v1/requests/([0-9a-f]{32})/redownload', self.path)):
            if self.command != 'POST':
                raise _APIError(405, 'method_not_allowed')
            p = self._read_json_object()
            key = p.get('idempotency_key')
            preview = p.pop('preview', True)
            if (type(preview) is not bool or set(p) - {'idempotency_key', 'torrent_base64'} or not isinstance(key, str)
                    or not key.strip() or '\x00' in key or not isinstance(p.get('torrent_base64', ''), str)):
                raise _APIError(400, 'invalid_payload')
            if self.server.adapter is None:
                raise _APIError(503, 'adapter_disabled')
            raw = _decode_strict_b64(p['torrent_base64']) if 'torrent_base64' in p else None
            return (200 if preview else 202), self._call(self.server.queue.redownload, redo[1], key,
                self.server.adapter.snapshot, raw, getattr(self.server.adapter, 'allow_links', False), preview)
        if self.path == "/v1/requests":
            if self.command != "POST":
                raise _APIError(405, "method_not_allowed")
            p = self._read_json_object()
            if set(p.keys()) != _REQ_KEYS:
                raise _APIError(400, "invalid_payload")
            b64, d, k = p["torrent_base64"], p["directory"], p["idempotency_key"]
            if not all(isinstance(v, str) and v for v in (b64, d, k)) or not d.strip() or not k.strip() or "\x00" in d or "\x00" in k:
                raise _APIError(400, "invalid_payload")
            return 202, self._call(self.server.queue.enqueue, _decode_strict_b64(b64), d, k)
        if (m := _REQ_ID_RE.match(self.path)):
            if self.command != "GET":
                raise _APIError(405, "method_not_allowed")
            return 200, self._call(self.server.queue.get, m.group(1))
        if (m := _RECONCILE_RE.match(self.path)):
            if self.command != "POST":
                raise _APIError(405, "method_not_allowed")
            if self._read_json_object():
                raise _APIError(400, "invalid_payload")
            if self.server.adapter is None:
                raise _APIError(503, "adapter_disabled")
            return 200, self._call(self.server.queue.reconcile, m.group(1), self.server.adapter)
        if (m := _STATUS_RE.match(self.path)):
            if self.command != "GET":
                raise _APIError(405, "method_not_allowed")
            if self.server.adapter is None:
                raise _APIError(503, "adapter_disabled")
            return 200, self._call(self.server.adapter.status, int(m.group(1)))
        raise _APIError(404, "not_found")

    def _dispatch(self) -> None:
        try:
            status, body = self._route()
            self._send_json(status, body)
        except _APIError as exc:
            self._send_json(exc.status, {"ok": False, "schema_version": SCHEMA_VERSION, "error": exc.error}, exc.extra)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = do_CONNECT = do_TRACE = _dispatch


def make_server(
    state: Path, queue: Any, adapter: Any, token: str, port: int, *, dispatch: bool = False, timeout: float = 5.0
) -> ThreadingHTTPServer:
    """Create a loopback-only HTTP server implementing the thunderctl v1 API."""
    if not isinstance(token, str) or not token or isinstance(port, bool) or not isinstance(port, int) or not (0 <= port <= 65535) or timeout <= 0:
        raise ValueError("invalid server configuration")
    handler_cls = type("_BoundHandler", (_Handler,), {"timeout": timeout})
    return _APIServer(("127.0.0.1", port), handler_cls, state=Path(state), queue=queue, adapter=adapter, token=token, dispatch=bool(dispatch), timeout=timeout)
