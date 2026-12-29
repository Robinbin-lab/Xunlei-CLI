"""Self-contained offline simulation demo for thunderctl.queue."""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from . import storage, torrent
from .queue import Queue


def _synthetic_v1_torrent() -> bytes:
    """Same one-byte, tracker-free fixture as the tutorial."""
    return (b'd4:infod6:lengthi1e4:name4:demo12:piece lengthi16384e6:pieces20:'
            + hashlib.sha1(b'x').digest() + b'ee')


class _MemoryAdapter:
    """In-memory adapter double simulating single-task creation."""

    def __init__(self) -> None:
        self.tasks: List[Dict[str, Any]] = []
        self.deliver_calls = 0

    def snapshot(self) -> List[Dict[str, Any]]:
        return [dict(t) for t in self.tasks]

    def deliver(self, torrent_path: Path, directory: str) -> None:
        self.deliver_calls += 1
        info = torrent.inspect(torrent_path.read_bytes())
        self.tasks.append({"task_id": len(self.tasks) + 1, "btih": info["btih"].lower(), "directory": directory})


def _check(ok: bool, msg: str) -> None:
    if not ok:
        raise RuntimeError(msg)


def run() -> Dict[str, Any]:
    """Run an offline, config-free queue lifecycle simulation."""
    raw = _synthetic_v1_torrent()
    with tempfile.TemporaryDirectory() as tmp:
        root_dir = Path(tmp).resolve() / "root"
        root_dir.mkdir()
        probe = lambda _p: {"uuid": "demo-vol", "mount_path": str(root_dir), "read_only": False}
        queue = Queue(root_dir.parent / "state", [storage.pin_root(str(root_dir), probe)], probe=probe)
        adapter, dest = _MemoryAdapter(), str(root_dir / "task")

        first = queue.enqueue(raw, dest, "demo-key")
        _check(first["state"] == "queued" and first["reused"] is False, "expected initial queued state")
        dup = queue.enqueue(raw, dest, "demo-key")
        _check(dup["reused"] is True and dup["request_id"] == first["request_id"], "expected idempotent reuse")
        _check(queue.tick(adapter, dispatch=False) is None, "dispatch=False must not dispatch")
        done = queue.tick(adapter, dispatch=True)
        _check(done is not None and done["request_id"] == first["request_id"]
               and done["state"] == "confirmed" and isinstance(done["task_id"], int), "expected confirmed state")
        _check(adapter.deliver_calls == 1 and len(adapter.tasks) == 1, "expected single simulated task")
        _check(queue.tick(adapter, dispatch=True) is None, "expected empty queue after confirmation")
        return {
            "ok": True,
            "schema_version": 1,
            "simulation": True,
            "dispatch_enabled": False,
            "states": [first["state"], done["state"]],
            "reused": bool(dup["reused"]),
            "simulated_tasks": len(adapter.tasks),
        }
