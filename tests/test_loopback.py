from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple
import unittest
import urllib.error
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from thunderctl.api import make_server
from thunderctl.config import initialize, load
from thunderctl.queue import Queue
from thunderctl.torrent import inspect as inspect_torrent
from worker_fixture import publish_endpoint


def _bencode(value: Any) -> bytes:
    """Encode Python primitives into canonical BitTorrent bencode bytes."""
    if isinstance(value, bool):
        raise TypeError("bencode does not support bool")
    if isinstance(value, int):
        return b"i" + str(value).encode("ascii") + b"e"
    if isinstance(value, bytes):
        return str(len(value)).encode("ascii") + b":" + value
    if isinstance(value, str):
        return _bencode(value.encode("utf-8"))
    if isinstance(value, list):
        return b"l" + b"".join(_bencode(item) for item in value) + b"e"
    if isinstance(value, dict):
        items: List[Tuple[bytes, Any]] = []
        for k, v in value.items():
            key_bytes = k if isinstance(k, bytes) else str(k).encode("utf-8")
            items.append((key_bytes, v))
        items.sort(key=lambda pair: pair[0])
        body = b"".join(_bencode(k) + _bencode(v) for k, v in items)
        return b"d" + body + b"e"
    raise TypeError(f"unsupported type for bencode: {type(value).__name__}")


def _make_single_file_torrent(name: str, length: int) -> Tuple[bytes, str]:
    """Synthesize a minimal valid single-file BT v1 torrent and return (bytes, btih)."""
    piece_length = max(16384, length)
    piece_digest = hashlib.sha1(f"{name}:{length}".encode("utf-8")).digest()
    info: Dict[bytes, Any] = {
        b"length": length,
        b"name": name.encode("utf-8"),
        b"piece length": piece_length,
        b"pieces": piece_digest,
    }
    info_bytes = _bencode(info)
    btih = hashlib.sha1(info_bytes).hexdigest()
    metainfo = {
        b"announce": b"http://127.0.0.1/announce",
        b"info": info,
    }
    return _bencode(metainfo), btih


class _FakeAdapter:
    """In-memory Thunder adapter test double supporting delayed snapshot visibility."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_task_id = 100
        self._visible: List[Dict[str, Any]] = []
        self._hidden: List[Dict[str, Any]] = []
        self.deliver_calls = 0
        self.hide_new = False

    def snapshot(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._visible]

    def deliver(self, torrent_path: Path, directory: str) -> None:
        meta = inspect_torrent(Path(torrent_path).read_bytes())
        with self._lock:
            self.deliver_calls += 1
            self._next_task_id += 1
            record = {
                "task_id": self._next_task_id,
                "btih": meta["btih"],
                "directory": directory,
            }
            if self.hide_new:
                self._hidden.append(record)
            else:
                self._visible.append(record)

    def reveal_hidden(self) -> None:
        with self._lock:
            self._visible.extend(self._hidden)
            self._hidden.clear()

    def status(self, task_id: int) -> Dict[str, Any]:
        with self._lock:
            for item in self._visible:
                if item["task_id"] == task_id:
                    return {"task_id": task_id, "raw_state": 8}
        raise KeyError(task_id)


def _clean_subprocess_env() -> Dict[str, str]:
    env = dict(os.environ)
    for var in (
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
    ):
        env.pop(var, None)
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"
    existing_py_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{REPO_ROOT}{os.pathsep}{existing_py_path}" if existing_py_path else str(REPO_ROOT)
    )
    return env


def _update_config_port(state_dir: Path, port: int) -> None:
    config_path = state_dir / "config.json"
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    cfg["port"] = port
    config_path.write_text(json.dumps(cfg), encoding="utf-8")
    os.chmod(config_path, 0o600)


class LoopbackIntegrationTest(unittest.TestCase):
    """Black-box loopback integration tests for thunderctl CLI, HTTP API, and Queue."""

    def test_agent_without_skill(self):
        from thunderctl.demo import _synthetic_v1_torrent
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            root, state, sample = base/'disk', base/'state', base/'a sample.torrent'
            root.mkdir()
            sample.write_bytes(_synthetic_v1_torrent())
            probe = lambda _: dict(uuid='mock', mount_path=str(root), read_only=False)
            initialize(state, str(root), 18767, probe=probe)
            cfg, adapter = load(state), _FakeAdapter()
            srv, thread, queue, _ = self._start_server(state, cfg['roots'], probe, adapter, cfg['token'])
            try:
                def call(*args):
                    return self._run_cli(state, *args)[1]

                self.assertTrue(call('health')['dispatch_enabled'])
                self.assertEqual(call('describe')['commands']['add']['effect'], 'enqueue')
                values = {'file': str(sample), '--key': 'one-byte', '--dir': str(root/'task')}
                argv = ['add']
                for arg in call('describe', 'add')['arguments']:
                    if arg['required']:
                        if not arg['positional']:
                            argv.append(arg['name'])
                        argv.append(values[arg['name']])
                first = call(*argv)
                self.assertEqual(first['state'], 'queued')
                found = call('lookup', '--key', values['--key'])
                self.assertEqual(first['request_id'], found['request_id'])
                queue.tick(adapter, dispatch=True)
                receipt = call('wait', found['request_id'], '--timeout', '2')
                self.assertEqual((receipt['state'], receipt['task_id'], adapter.deliver_calls), ('confirmed', 101, 1))
            finally:
                self._stop_server(srv, thread)

    def _start_server(
        self,
        state_dir: Path,
        roots: List[Dict[str, Any]],
        probe: Callable[[Path], Dict[str, Any]],
        adapter: _FakeAdapter,
        token: str,
    ) -> Tuple[Any, threading.Thread, Queue, int]:
        queue = Queue(state_dir, roots, probe=probe)
        server = make_server(state_dir, queue, adapter, token, 0, dispatch=True)
        port = int(server.server_address[1])
        _update_config_port(state_dir, port)
        server.release_endpoint = publish_endpoint(state_dir, port, dispatch=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread, queue, port

    def _stop_server(self, server: Any, thread: threading.Thread) -> None:
        server.shutdown()
        server.server_close()
        server.release_endpoint()
        thread.join(timeout=5)

    def _run_cli(
        self, state_dir: Path, *args: str, check: bool = True
    ) -> Tuple[subprocess.CompletedProcess[str], Optional[Dict[str, Any]]]:
        cmd = [sys.executable, "-B", "-m", "thunderctl", "--state", str(state_dir), *args]
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            env=_clean_subprocess_env(),
            capture_output=True,
            text=True,
            timeout=15,
        )
        if check:
            self.assertEqual(
                proc.returncode,
                0,
                f"CLI failed ({args}): rc={proc.returncode}, stdout={proc.stdout!r}, stderr={proc.stderr!r}",
            )
        parsed: Optional[Dict[str, Any]] = None
        text = proc.stdout.strip()
        if text.startswith("{"):
            parsed = json.loads(text)
        return proc, parsed

    def _http_json(
        self,
        port: int,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        token: Optional[str] = None,
    ) -> Tuple[int, Dict[str, Any], str]:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        headers: Dict[str, str] = {}
        data: Optional[bytes] = None
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with opener.open(req, timeout=5) as resp:
                raw_text = resp.read().decode("utf-8")
                return int(resp.status), json.loads(raw_text), raw_text
        except urllib.error.HTTPError as exc:
            with exc:
                raw_text = exc.read().decode("utf-8")
            return int(exc.code), json.loads(raw_text), raw_text

    def _assert_no_secrets(self, text: str, secrets: List[str]) -> None:
        for secret in secrets:
            self.assertNotIn(secret, text)

    def test_cli_http_queue_tick_reconcile_status_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            state_dir = base / "state"
            root_dir = base / "root"
            root_dir.mkdir()
            target_dir = root_dir / "downloads"
            target_dir.mkdir()
            outside_dir = base / "outside"
            outside_dir.mkdir()

            def fake_probe(_path: Path) -> Dict[str, Any]:
                return {
                    "uuid": "test",
                    "mount_path": str(root_dir),
                    "read_only": False,
                }

            initialize(state_dir, str(root_dir), 18767, probe=fake_probe)
            cfg = load(state_dir)
            token = str(cfg["token"])
            self.assertTrue(token)
            if os.name == "posix":
                self.assertEqual(state_dir.stat().st_mode & 0o777, 0o700)
                self.assertEqual((state_dir / "config.json").stat().st_mode & 0o777, 0o600)

            raw1, btih1 = _make_single_file_torrent("alpha.bin", 4096)
            raw2, _ = _make_single_file_torrent("beta.bin", 8192)
            torrent1 = base / "alpha.torrent"
            torrent2 = base / "beta.torrent"
            torrent1.write_bytes(raw1)
            torrent2.write_bytes(raw2)

            secrets = [
                token,
                str(base),
                str(state_dir),
                str(root_dir),
                str(target_dir),
                str(outside_dir),
                str(torrent1),
                str(torrent2),
            ]

            fake = _FakeAdapter()
            server1, thread1, queue1, port1 = self._start_server(
                state_dir, cfg["roots"], fake_probe, fake, token
            )
            cleaned_up = False
            try:
                proc, inspected = self._run_cli(state_dir, "inspect", str(torrent1))
                assert inspected is not None
                self.assertTrue(inspected["ok"])
                self.assertEqual(inspected["schema_version"], 1)
                self.assertEqual(inspected["btih"].lower(), btih1.lower())
                self.assertEqual(inspected["total_size"], 4096)
                self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                proc, health = self._run_cli(state_dir, "health")
                assert health is not None
                self.assertTrue(health["ok"])
                self.assertEqual(health["schema_version"], 1)
                self.assertIsInstance(health["dispatch_enabled"], bool)
                self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                status_code, unauth_body, unauth_raw = self._http_json(
                    port1, "GET", "/v1/status/101"
                )
                self.assertIn(status_code, (401, 403))
                self.assertFalse(unauth_body["ok"])
                self.assertEqual(unauth_body["schema_version"], 1)
                self._assert_no_secrets(unauth_raw, secrets)

                status_code, bad_auth_body, bad_auth_raw = self._http_json(
                    port1,
                    "POST",
                    "/v1/requests",
                    {
                        "torrent_base64": base64.b64encode(raw1).decode("ascii"),
                        "directory": str(target_dir),
                        "idempotency_key": "bad-auth",
                    },
                    token="wrong-token",
                )
                self.assertIn(status_code, (401, 403))
                self.assertFalse(bad_auth_body["ok"])
                self._assert_no_secrets(bad_auth_raw, secrets)

                # Flow 1: enqueue -> same-key dedup -> tick -> reconcile -> status.
                proc, add1 = self._run_cli(
                    state_dir,
                    "add",
                    str(torrent1),
                    "--dir",
                    str(target_dir),
                    "--key",
                    "key-one",
                )
                assert add1 is not None
                self.assertTrue(add1["ok"])
                self.assertEqual(add1["schema_version"], 1)
                self.assertEqual(add1["state"], "queued")
                self.assertIsNone(add1["task_id"])
                self.assertFalse(add1["reused"])
                req1_id = str(add1["request_id"])
                self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                proc, add1_dup = self._run_cli(
                    state_dir,
                    "add",
                    str(torrent1),
                    "--dir",
                    str(target_dir),
                    "--key",
                    "key-one",
                )
                assert add1_dup is not None
                self.assertTrue(add1_dup["ok"])
                self.assertTrue(add1_dup["reused"])
                self.assertEqual(add1_dup["request_id"], req1_id)
                self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                code, http_dup, http_dup_raw = self._http_json(
                    port1,
                    "POST",
                    "/v1/requests",
                    {
                        "torrent_base64": base64.b64encode(raw1).decode("ascii"),
                        "directory": str(target_dir),
                        "idempotency_key": "key-one",
                    },
                    token=token,
                )
                self.assertEqual(code, 202)
                self.assertTrue(http_dup["ok"])
                self.assertTrue(http_dup["reused"])
                self.assertEqual(http_dup["request_id"], req1_id)
                self._assert_no_secrets(http_dup_raw, secrets)

                queue1.tick(fake, dispatch=False)
                self.assertEqual(fake.deliver_calls, 0)

                queue1.tick(fake, dispatch=True)
                self.assertEqual(fake.deliver_calls, 1)

                proc, rec1 = self._run_cli(state_dir, "reconcile", req1_id)
                assert rec1 is not None
                self.assertTrue(rec1["ok"])
                self.assertEqual(rec1["request_id"], req1_id)
                self.assertEqual(rec1["state"], "confirmed")
                self.assertIsInstance(rec1["task_id"], int)
                task1_id = int(rec1["task_id"])
                self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                proc, st1 = self._run_cli(state_dir, "status", str(task1_id))
                assert st1 is not None
                self.assertTrue(st1["ok"])
                self.assertEqual(st1["schema_version"], 1)
                self.assertEqual(st1["task_id"], task1_id)
                self.assertIsInstance(st1["raw_state"], int)
                self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                # Flow 2: unknown outcome must not auto-resend, persists across restart.
                fake.hide_new = True
                proc, add2 = self._run_cli(
                    state_dir,
                    "add",
                    str(torrent2),
                    "--dir",
                    str(root_dir / "second"),
                    "--key",
                    "key-two",
                )
                assert add2 is not None
                self.assertTrue(add2["ok"])
                self.assertEqual(add2["state"], "queued")
                req2_id = str(add2["request_id"])
                self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                queue1.tick(fake, dispatch=True)
                self.assertEqual(fake.deliver_calls, 2)

                proc, req2 = self._run_cli(state_dir, "request", req2_id)
                assert req2 is not None
                self.assertEqual(req2["state"], "unknown")
                self.assertIsNone(req2["task_id"])
                self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                # Second tick must not resend an unknown request.
                queue1.tick(fake, dispatch=True)
                self.assertEqual(fake.deliver_calls, 2)

                # Restart server and Queue on the same state directory.
                self._stop_server(server1, thread1)
                cfg2 = load(state_dir)
                server2, thread2, queue2, port2 = self._start_server(
                    state_dir, cfg2["roots"], fake_probe, fake, str(cfg2["token"])
                )
                try:
                    proc, persisted1 = self._run_cli(state_dir, "request", req1_id)
                    assert persisted1 is not None
                    self.assertEqual(persisted1["state"], "confirmed")
                    self.assertEqual(persisted1["task_id"], task1_id)
                    self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                    proc, persisted2 = self._run_cli(state_dir, "request", req2_id)
                    assert persisted2 is not None
                    self.assertEqual(persisted2["state"], "unknown")
                    self.assertIsNone(persisted2["task_id"])
                    self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                    proc, dedup_after_restart = self._run_cli(
                        state_dir,
                        "add",
                        str(torrent1),
                        "--dir",
                        str(target_dir),
                        "--key",
                        "key-one",
                    )
                    assert dedup_after_restart is not None
                    self.assertTrue(dedup_after_restart["reused"])
                    self.assertEqual(dedup_after_restart["request_id"], req1_id)
                    self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                    # Still must not resend unknown after restart.
                    queue2.tick(fake, dispatch=True)
                    self.assertEqual(fake.deliver_calls, 2)

                    fake.reveal_hidden()
                    fake.hide_new = False
                    proc, rec2 = self._run_cli(state_dir, "reconcile", req2_id)
                    assert rec2 is not None
                    self.assertEqual(fake.deliver_calls, 2)
                    self.assertTrue(rec2["ok"])
                    self.assertEqual(rec2["state"], "confirmed")
                    self.assertIsInstance(rec2["task_id"], int)
                    task2_id = int(rec2["task_id"])
                    self.assertNotEqual(task2_id, task1_id)
                    self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                    proc, st2 = self._run_cli(state_dir, "status", str(task2_id))
                    assert st2 is not None
                    self.assertTrue(st2["ok"])
                    self.assertEqual(st2["task_id"], task2_id)
                    self.assertIsInstance(st2["raw_state"], int)
                    self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                    # Error responses must not leak paths or token.
                    proc, err_cli = self._run_cli(
                        state_dir,
                        "add",
                        str(torrent1),
                        "--dir",
                        str(outside_dir),
                        "--key",
                        "key-outside",
                        check=False,
                    )
                    self.assertNotEqual(proc.returncode, 0)
                    if err_cli is not None:
                        self.assertFalse(err_cli["ok"])
                        self.assertEqual(err_cli["schema_version"], 1)
                    self._assert_no_secrets(proc.stdout + proc.stderr, secrets)

                    missing_id = "0" * 32
                    err_code, err_http, err_http_raw = self._http_json(
                        port2, "GET", f"/v1/requests/{missing_id}", token=token
                    )
                    self.assertGreaterEqual(err_code, 400)
                    self.assertFalse(err_http["ok"])
                    self.assertEqual(err_http["schema_version"], 1)
                    self._assert_no_secrets(err_http_raw, secrets)
                finally:
                    self._stop_server(server2, thread2)
                    cleaned_up = True
            finally:
                if not cleaned_up:
                    self._stop_server(server1, thread1)


if __name__ == "__main__":
    unittest.main()
