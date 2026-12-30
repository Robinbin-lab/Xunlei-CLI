"""Unit tests for thunderctl.config and CLI --state loopback integration."""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from thunderctl import config
from worker_fixture import publish_endpoint

REPO_ROOT = Path(__file__).resolve().parents[1]


def _fake_probe(path: Path) -> dict:
    return {
        "uuid": "TEST-VOL-UUID-0001",
        "mount_path": str(path),
        "read_only": False,
    }


def _make_single_file_torrent(name: bytes = b"sample.bin", length: int = 4) -> bytes:
    piece = hashlib.sha1(b"\x00" * length).digest()
    info = (
        b"d"
        + b"6:lengthi"
        + str(length).encode("ascii")
        + b"e"
        + b"4:name"
        + f"{len(name)}:".encode("ascii")
        + name
        + b"12:piece lengthi16384e"
        + b"6:pieces20:"
        + piece
        + b"e"
    )
    return b"d4:info" + info + b"e"


class ConfigTests(unittest.TestCase):
    def test_default_state_constant(self) -> None:
        self.assertEqual(
            config.DEFAULT_STATE,
            Path.home() / "Library/Application Support/thunderctl-public",
        )
        self.assertEqual(config.DEFAULT_PORT, 18767)

    def test_initialize_and_load_permissions_and_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "downloads"
            root.mkdir()
            state = base / "state"

            config.initialize(state, str(root), 18888, probe=_fake_probe)

            self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)
            cfg_file = state / "config.json"
            self.assertEqual(stat.S_IMODE(cfg_file.stat().st_mode), 0o600)

            loaded = config.load(state)
            self.assertEqual(loaded["port"], 18888)
            self.assertIsInstance(loaded["token"], str)
            self.assertGreaterEqual(len(loaded["token"]), 16)
            self.assertEqual(
                loaded["roots"],
                [
                    {
                        "path": str(root),
                        "volume_uuid": "TEST-VOL-UUID-0001",
                        "mount_path": str(root),
                    }
                ],
            )

    def test_refuses_overwrite_existing_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "downloads"
            root.mkdir()
            state = base / "state"

            config.initialize(state, str(root), probe=_fake_probe)
            before = (state / "config.json").read_text(encoding="utf-8")

            with self.assertRaises(config.ConfigError):
                config.initialize(state, str(root), 19000, probe=_fake_probe)

            self.assertEqual((state / "config.json").read_text(encoding="utf-8"), before)

    def test_refuses_legacy_or_nonempty_state_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "downloads"
            root.mkdir()
            legacy_state = base / "legacy_state"
            legacy_state.mkdir()
            (legacy_state / "old_queue.db").write_text("legacy", encoding="utf-8")

            with self.assertRaises(config.ConfigError):
                config.initialize(legacy_state, str(root), probe=_fake_probe)

            with self.assertRaises(config.ConfigError):
                config.load(legacy_state)

    def test_load_rejects_legacy_schema_and_bad_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            state = base / "state"
            state.mkdir()
            cfg_path = state / "config.json"

            # Missing schema_version (legacy config)
            cfg_path.write_text(
                json.dumps(
                    {
                        "roots": [{"path": "/tmp", "volume_uuid": "u", "mount_path": "/tmp"}],
                        "port": 18767,
                        "token": "abc123",
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(config.ConfigError):
                config.load(state)

            # Unsupported schema_version
            cfg_path.write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "roots": [{"path": "/tmp", "volume_uuid": "u", "mount_path": "/tmp"}],
                        "port": 18767,
                        "token": "abc123",
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(config.ConfigError):
                config.load(state)

    def test_rejects_invalid_port_and_symlink_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "downloads"
            root.mkdir()
            real_dir = base / "real"
            real_dir.mkdir()
            link_state = base / "link_state"
            os.symlink(real_dir, link_state)

            with self.assertRaises(config.ConfigError):
                config.initialize(link_state, str(root), probe=_fake_probe)

            for bad_port in (0, -1, 65536, True, "18767"):
                with self.assertRaises(config.ConfigError):
                    config.initialize(base / f"s_{bad_port}", str(root), bad_port, probe=_fake_probe)


class CliSubprocessLoopbackTests(unittest.TestCase):
    def test_separate_state_and_disabled_custom_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "root"
            root.mkdir()
            with self.assertRaises(config.ConfigError):
                config.initialize(root / "state", str(root), probe=_fake_probe)
            state = base / "custom"
            config.initialize(state, str(root), probe=_fake_probe)
            proc = self._run_cli("--state", str(state), "serve", "--enable-dispatch")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("default state", proc.stdout)
            self.assertFalse((state / "queue.db").exists())

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", "-m", "thunderctl", *args],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_cli_inspect_and_version_and_uninitialized_state(self) -> None:
        ver = self._run_cli("--version")
        self.assertEqual(ver.returncode, 0)
        from thunderctl import __version__
        self.assertEqual(f'thunderctl {__version__}', ver.stdout.strip())

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            torrent_path = base / "sample.torrent"
            torrent_path.write_bytes(_make_single_file_torrent())

            res = self._run_cli("inspect", str(torrent_path))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            payload = json.loads(res.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["schema_version"], 1)
            self.assertEqual(payload["total_size"], 4)
            self.assertEqual(len(payload["btih"]), 40)

            missing_health = self._run_cli("--state", str(base / "missing"), "health")
            self.assertNotEqual(missing_health.returncode, 0)
            err_payload = json.loads(missing_health.stdout)
            self.assertFalse(err_payload["ok"])
            self.assertEqual(err_payload["schema_version"], 1)

    def test_cli_subprocess_against_fake_loopback_server(self) -> None:
        recorded: list[tuple[str, str, str | None, dict | None]] = []

        class FakeHandler(http.server.BaseHTTPRequestHandler):
            expected_token = ""

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _send(self, code: int, data: dict) -> None:
                raw = json.dumps(data).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                auth = self.headers.get("Authorization")
                recorded.append(("GET", self.path, auth, None))
                if self.path == "/v1/health":
                    self._send(200, {"ok": True, "schema_version": 1, "dispatch_enabled": False})
                    return
                if auth != f"Bearer {self.expected_token}":
                    self._send(401, {"ok": False, "schema_version": 1, "error": "unauthorized"})
                    return
                if self.path == "/v1/requests/req123":
                    self._send(
                        200,
                        {
                            "ok": True,
                            "schema_version": 1,
                            "request_id": "req123",
                            "state": "queued",
                            "task_id": None,
                        },
                    )
                    return
                if self.path == "/v1/status/42":
                    self._send(200, {"ok": True, "schema_version": 1, "task_id": 42, "raw_state": 1})
                    return
                self._send(404, {"ok": False, "schema_version": 1, "error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                auth = self.headers.get("Authorization")
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                recorded.append(("POST", self.path, auth, body))
                if auth != f"Bearer {self.expected_token}":
                    self._send(401, {"ok": False, "schema_version": 1, "error": "unauthorized"})
                    return
                if self.path == "/v1/requests":
                    self._send(
                        202,
                        {
                            "ok": True,
                            "schema_version": 1,
                            "request_id": "req123",
                            "state": "queued",
                            "task_id": None,
                            "reused": False,
                        },
                    )
                    return
                if self.path == "/v1/requests/req123/reconcile":
                    self._send(
                        200,
                        {
                            "ok": True,
                            "schema_version": 1,
                            "request_id": "req123",
                            "state": "confirmed",
                            "task_id": 42,
                        },
                    )
                    return
                self._send(404, {"ok": False, "schema_version": 1, "error": "not found"})

        server = http.server.HTTPServer(("127.0.0.1", 0), FakeHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp).resolve()
                root = base / "downloads"
                root.mkdir()
                state = base / "state"
                config.initialize(state, str(root), port, probe=_fake_probe)
                cfg = config.load(state)
                FakeHandler.expected_token = cfg["token"]

                torrent_bytes = _make_single_file_torrent()
                torrent_path = base / "item.torrent"
                torrent_path.write_bytes(torrent_bytes)

                health = self._run_cli("--state", str(state), "health")
                self.assertEqual(health.returncode, 0, health.stdout + health.stderr)
                self.assertEqual(
                    json.loads(health.stdout),
                    {"ok": True, "schema_version": 1, "dispatch_enabled": False},
                )

                # A health response alone is never grounds for sending a token.
                blocked = self._run_cli('--state', str(state), 'add', str(torrent_path),
                                        '--dir', str(root / 'task1'), '--key', 'k1')
                self.assertEqual(blocked.returncode, 1)
                self.assertEqual(json.loads(blocked.stdout)['error'], 'service_mismatch')
                self.assertNotIn(cfg['token'], blocked.stdout + blocked.stderr)
                self.assertEqual(recorded, [('GET', '/v1/health', None, None)])
                self.addCleanup(publish_endpoint(state, port))
                add = self._run_cli(
                    "--state",
                    str(state),
                    "add",
                    str(torrent_path),
                    "--dir",
                    str(root / "task1"),
                    "--key",
                    "k1",
                )
                self.assertEqual(add.returncode, 0, add.stdout + add.stderr)
                self.assertEqual(json.loads(add.stdout)["request_id"], "req123")

                req = self._run_cli("--state", str(state), "request", "req123")
                self.assertEqual(req.returncode, 0, req.stdout + req.stderr)
                self.assertEqual(json.loads(req.stdout)["state"], "queued")

                rec = self._run_cli("--state", str(state), "reconcile", "req123")
                self.assertEqual(rec.returncode, 0, rec.stdout + rec.stderr)
                self.assertEqual(json.loads(rec.stdout)["state"], "confirmed")

                st = self._run_cli("--state", str(state), "status", "42")
                self.assertEqual(st.returncode, 0, st.stdout + st.stderr)
                self.assertEqual(json.loads(st.stdout)["raw_state"], 1)

                missing = self._run_cli("--state", str(state), "request", "missing")
                self.assertNotEqual(missing.returncode, 0)
                self.assertFalse(json.loads(missing.stdout)["ok"])

                self.assertEqual(
                    recorded[1],
                    (
                        "POST",
                        "/v1/requests",
                        f"Bearer {cfg['token']}",
                        {
                            "torrent_base64": base64.b64encode(torrent_bytes).decode("ascii"),
                            "directory": str(root / "task1"),
                            "idempotency_key": "k1",
                        },
                    ),
                )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
