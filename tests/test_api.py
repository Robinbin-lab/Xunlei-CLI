"""Tests for thunderctl.api using fake queue/adapter and ephemeral loopback ports."""
from __future__ import annotations

import base64
import contextlib
import http.client
import io
import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

from thunderctl.api import MAX_BODY_BYTES, make_server


class _FakeQueue:
    def __init__(self) -> None:
        self.calls: list[tuple[bytes, str, str]] = []
        self.receipts: dict[str, dict[str, Any]] = {}
        self.fail_enqueue: Exception | None = None

    def enqueue(self, raw: bytes, directory: str, key: str) -> dict[str, Any]:
        if self.fail_enqueue is not None:
            raise self.fail_enqueue
        self.calls.append((raw, directory, key))
        receipt = {"request_id": "req-1", "state": "queued", "task_id": None, "reused": False}
        self.receipts["req-1"] = dict(receipt)
        return receipt

    def get(self, request_id: str) -> dict[str, Any]:
        if request_id not in self.receipts:
            raise KeyError(request_id)
        return dict(self.receipts[request_id])

    def reconcile(self, request_id: str, adapter: Any) -> dict[str, Any]:
        if request_id not in self.receipts:
            raise KeyError(request_id)
        updated = {"request_id": request_id, "state": "confirmed", "task_id": adapter.next_task_id, "reused": False}
        self.receipts[request_id] = dict(updated)
        return updated


class _FakeAdapter:
    def __init__(self) -> None:
        self.next_task_id = 42
        self.statuses: dict[int, dict[str, Any]] = {42: {"task_id": 42, "raw_state": 1}}

    def status(self, task_id: int) -> dict[str, Any]:
        if task_id not in self.statuses:
            raise KeyError(task_id)
        return dict(self.statuses[task_id])


class APIServerTests(unittest.TestCase):
    TOKEN = "test-bearer-token-value"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        self.queue = _FakeQueue()
        self.adapter = _FakeAdapter()
        self.server, self.thread, self.port = self._start_server(dispatch=False, timeout=2.0)

    def tearDown(self) -> None:
        self._stop_server(self.server, self.thread)
        self.tmp.cleanup()

    def _start_server(self, *, dispatch: bool = False, timeout: float = 2.0) -> tuple[Any, threading.Thread, int]:
        srv = make_server(self.state, self.queue, self.adapter, self.TOKEN, 0, dispatch=dispatch, timeout=timeout)
        thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        return srv, thread, srv.server_address[1]

    @staticmethod
    def _stop_server(srv: Any, thread: threading.Thread) -> None:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=2.0)

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        port: int | None = None,
    ) -> tuple[int, dict[str, Any]]:
        conn = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=3.0)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, json.loads(raw.decode("utf-8"))
        finally:
            conn.close()

    def _raw_http(self, raw_request: bytes, port: int | None = None) -> tuple[int, dict[str, Any]]:
        with socket.create_connection(("127.0.0.1", port or self.port), timeout=3.0) as sock:
            sock.sendall(raw_request)
            chunks: list[bytes] = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
        head, _, body = b"".join(chunks).partition(b"\r\n\r\n")
        status = int(head.split(b"\r\n", 1)[0].split(b" ", 2)[1])
        return status, json.loads(body.decode("utf-8"))

    def _auth_headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        hdrs = {"Authorization": f"Bearer {self.TOKEN}", "Content-Type": "application/json"}
        if extra:
            hdrs.update(extra)
        return hdrs

    def test_health_no_auth_and_dispatch_flag(self) -> None:
        status, data = self._request("GET", "/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "schema_version": 1, "dispatch_enabled": False})

        srv2, thr2, port2 = self._start_server(dispatch=True)
        try:
            status2, data2 = self._request("GET", "/v1/health", port=port2)
            self.assertEqual(status2, 200)
            self.assertEqual(data2, {"ok": True, "schema_version": 1, "dispatch_enabled": True})
        finally:
            self._stop_server(srv2, thr2)

    def test_auth_required_for_protected_endpoints(self) -> None:
        for method, path in [
            ("GET", "/v1/requests/req-1"),
            ("GET", "/v1/status/42"),
            ("POST", "/v1/requests"),
            ("POST", "/v1/requests/req-1/reconcile"),
        ]:
            status, data = self._request(method, path)
            self.assertEqual(status, 401)
            self.assertEqual(data, {"ok": False, "schema_version": 1, "error": "unauthorized"})

        for bad_auth in ["Basic dGVzdDp0ZXN0", "Bearer wrong-token", "Bearer"]:
            status, _ = self._request("GET", "/v1/requests/req-1", headers={"Authorization": bad_auth})
            self.assertEqual(status, 401)

    def test_rejects_abnormal_host_origin_and_proxy_targets(self) -> None:
        cases = [
            f"GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nOrigin: http://localhost:3000\r\n\r\n".encode(),
            f"GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nOrigin: null\r\n\r\n".encode(),
            f"GET /v1/health HTTP/1.1\r\nHost: evil.example:{self.port}\r\n\r\n".encode(),
            b"GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1:1\r\n\r\n",
            b"GET /v1/health HTTP/1.0\r\n\r\n",
            f"GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nHost: localhost:{self.port}\r\n\r\n".encode(),
        ]
        for raw_req in cases:
            status, data = self._raw_http(raw_req)
            self.assertEqual(status, 403)
            self.assertFalse(data["ok"])

        for target in ["http://example.com/v1/health", "//evil.example/v1/health"]:
            raw_req = f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode()
            status, data = self._raw_http(raw_req)
            self.assertEqual(status, 400)
            self.assertEqual(data["error"], "invalid_target")

    def test_routing_and_method_validation(self) -> None:
        for path in ["/", "/v1", "/v1/unknown", "/v1/health?x=1", "/v1/status/abc", "/v1/requests/req-1/extra"]:
            status, data = self._request("GET", path, headers={"Authorization": f"Bearer {self.TOKEN}"})
            self.assertEqual(status, 404)
            self.assertFalse(data["ok"])

        for method, path in [
            ("POST", "/v1/health"),
            ("GET", "/v1/requests"),
            ("DELETE", "/v1/requests/req-1"),
            ("PUT", "/v1/requests/req-1/reconcile"),
            ("POST", "/v1/status/42"),
        ]:
            status, data = self._request(method, path, headers={"Authorization": f"Bearer {self.TOKEN}"})
            self.assertEqual(status, 405)
            self.assertEqual(data["error"], "method_not_allowed")

    def test_enqueue_get_reconcile_status_lifecycle(self) -> None:
        payload_bytes = b"d4:infod4:name4:teste4:teste"
        b64 = base64.b64encode(payload_bytes).decode("ascii")
        body = json.dumps({"torrent_base64": b64, "directory": "/fake/root/item", "idempotency_key": "k-1"}).encode()
        status, data = self._request("POST", "/v1/requests", body=body, headers=self._auth_headers())
        self.assertEqual(status, 202)
        self.assertEqual(data, {"ok": True, "schema_version": 1, "request_id": "req-1", "state": "queued", "task_id": None, "reused": False})
        self.assertEqual(self.queue.calls, [(payload_bytes, "/fake/root/item", "k-1")])

        status, data = self._request("GET", "/v1/requests/req-1", headers={"Authorization": f"Bearer {self.TOKEN}"})
        self.assertEqual(status, 200)
        self.assertEqual(data["state"], "queued")

        status, _ = self._request("GET", "/v1/requests/missing", headers={"Authorization": f"Bearer {self.TOKEN}"})
        self.assertEqual(status, 404)

        status, data = self._request("POST", "/v1/requests/req-1/reconcile", body=b"{}", headers=self._auth_headers())
        self.assertEqual(status, 200)
        self.assertEqual(data["state"], "confirmed")
        self.assertEqual(data["task_id"], 42)

        status, _ = self._request("POST", "/v1/requests/missing/reconcile", body=b"{}", headers=self._auth_headers())
        self.assertEqual(status, 404)

        status, data = self._request("GET", "/v1/status/42", headers={"Authorization": f"Bearer {self.TOKEN}"})
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "schema_version": 1, "task_id": 42, "raw_state": 1})

        status, _ = self._request("GET", "/v1/status/999", headers={"Authorization": f"Bearer {self.TOKEN}"})
        self.assertEqual(status, 404)

    def test_strict_json_types_unknown_fields_and_limits(self) -> None:
        valid_b64 = base64.b64encode(b"sample").decode("ascii")
        bad_bodies = [
            b"[]",
            b"null",
            b"{not-json",
            b'{"torrent_base64":"' + valid_b64.encode() + b'","directory":"/fake/dir"}',
            b'{"torrent_base64":"' + valid_b64.encode() + b'","directory":"/fake/dir","idempotency_key":"k","extra":1}',
            b'{"torrent_base64":"' + valid_b64.encode() + b'","directory":123,"idempotency_key":"k"}',
            b'{"torrent_base64":"' + valid_b64.encode() + b'","directory":"   ","idempotency_key":"k"}',
            b'{"torrent_base64":"' + valid_b64.encode() + b'","directory":"/fake/dir","idempotency_key":"k","idempotency_key":"k2"}',
            b'{"torrent_base64":NaN,"directory":"/fake/dir","idempotency_key":"k"}',
        ]
        for raw in bad_bodies:
            status, data = self._request("POST", "/v1/requests", body=raw, headers=self._auth_headers())
            self.assertEqual(status, 400)
            self.assertFalse(data["ok"])

        status, _ = self._request("POST", "/v1/requests/req-1/reconcile", body=b'{"extra":true}', headers=self._auth_headers())
        self.assertEqual(status, 400)

        raw_no_len = f"POST /v1/requests HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nAuthorization: Bearer {self.TOKEN}\r\nContent-Type: application/json\r\n\r\n".encode()
        self.assertEqual(self._raw_http(raw_no_len)[0], 411)

        status, _ = self._request("POST", "/v1/requests", body=b"{}", headers={"Authorization": f"Bearer {self.TOKEN}", "Content-Type": "text/plain"})
        self.assertEqual(status, 415)

        raw_too_big = (
            f"POST /v1/requests HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {self.TOKEN}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {MAX_BODY_BYTES + 1}\r\n\r\n"
        ).encode()
        self.assertEqual(self._raw_http(raw_too_big)[0], 413)

    def test_strict_base64_validation(self) -> None:
        bad_b64 = ["", "AQI", "AQI=\n", "AQI= ", "AB==", "SGVs-G8=", "not!b64!"]
        for val in bad_b64:
            body = json.dumps({"torrent_base64": val, "directory": "/fake/dir", "idempotency_key": "k"}).encode()
            status, data = self._request("POST", "/v1/requests", body=body, headers=self._auth_headers())
            self.assertEqual(status, 400)
            self.assertFalse(data["ok"])

    def test_backend_errors_and_logs_exclude_secrets_and_paths(self) -> None:
        secret_dir = "/secret/machine/dir/item"
        b64 = base64.b64encode(b"payload-data").decode("ascii")
        self.queue.fail_enqueue = ValueError(f"outside root: {secret_dir}")
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            body = json.dumps({"torrent_base64": b64, "directory": secret_dir, "idempotency_key": "k-secret"}).encode()
            status, data = self._request("POST", "/v1/requests", body=body, headers=self._auth_headers())
        self.assertEqual(status, 400)
        self.assertNotIn(secret_dir, data["error"])
        logs = buf.getvalue()
        self.assertNotIn(self.TOKEN, logs)
        self.assertNotIn(secret_dir, logs)
        self.assertNotIn(b64, logs)

    def test_request_timeout_does_not_hang(self) -> None:
        srv, thr, port = self._start_server(timeout=0.2)
        try:
            stalled = (
                f"POST /v1/requests HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                f"Authorization: Bearer {self.TOKEN}\r\nContent-Type: application/json\r\n"
                f"Content-Length: 50\r\n\r\n{{\"a\":"
            ).encode()
            status, data = self._raw_http(stalled, port=port)
            self.assertEqual(status, 408)
            self.assertEqual(data["error"], "request_timeout")

            ok_status, ok_data = self._request("GET", "/v1/health", port=port)
            self.assertEqual(ok_status, 200)
            self.assertTrue(ok_data["ok"])
        finally:
            self._stop_server(srv, thr)


if __name__ == "__main__":
    unittest.main()
