"""Unit tests for thunderctl.queue using generated torrents and a fake adapter."""

from __future__ import annotations

import hashlib
import stat
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from thunderctl import storage, torrent
from thunderctl.queue import Queue


def _bencode(value: Any) -> bytes:
    if isinstance(value, int) and not isinstance(value, bool):
        return f"i{value}e".encode("ascii")
    if isinstance(value, bytes):
        return f"{len(value)}:".encode("ascii") + value
    if isinstance(value, list):
        return b"l" + b"".join(_bencode(item) for item in value) + b"e"
    if isinstance(value, dict):
        items = sorted(
            ((k.encode("utf-8") if isinstance(k, str) else k), v) for k, v in value.items()
        )
        return b"d" + b"".join(_bencode(k) + _bencode(v) for k, v in items) + b"e"
    raise TypeError(f"unsupported bencode type: {type(value)!r}")


def _make_torrent(name: bytes, length: int = 4096, seed: bytes = b"seed") -> Tuple[bytes, str]:
    info = {
        "length": length,
        "name": name,
        "piece length": max(16384, length),
        "pieces": hashlib.sha1(seed).digest(),
    }
    raw = _bencode({"announce": b"http://127.0.0.1:9/announce", "info": info})
    btih = hashlib.sha1(_bencode(info)).hexdigest().lower()
    return raw, btih


class FakeAdapter:
    """In-memory test double for Thunder adapter interface."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.tasks: List[Dict[str, Any]] = []
        self.next_task_id = 100
        self.snapshot_calls = 0
        self.deliver_calls: List[Tuple[Path, str]] = []
        self.fail_deliver: Optional[Exception] = None
        self.auto_register = True
        self.on_deliver: Optional[Callable[[Path, str], None]] = None

    def snapshot(self) -> List[Dict[str, Any]]:
        with self.lock:
            self.snapshot_calls += 1
            return [dict(item) for item in self.tasks]

    def deliver(self, torrent_path: Path, directory: str) -> None:
        if self.on_deliver is not None:
            self.on_deliver(torrent_path, directory)
        with self.lock:
            self.deliver_calls.append((torrent_path, directory))
            if self.fail_deliver is not None:
                raise self.fail_deliver
            if self.auto_register:
                info = torrent.inspect(torrent_path.read_bytes())
                self.next_task_id += 1
                self.tasks.append(
                    {
                        "task_id": self.next_task_id,
                        "btih": str(info["btih"]).lower(),
                        "directory": directory,
                    }
                )

    def status(self, task_id: int) -> Dict[str, Any]:
        with self.lock:
            for item in self.tasks:
                if item["task_id"] == task_id:
                    return {"task_id": task_id, "raw_state": 1}
        raise KeyError(task_id)


class QueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.state_dir = self.base / "state"
        self.root_dir = self.base / "root"
        self.root_dir.mkdir()
        self.probe = lambda _: dict(uuid="fake", mount_path=str(self.root_dir), read_only=False)
        self.pinned = storage.pin_root(str(self.root_dir), self.probe)
        self.queue = Queue(self.state_dir, [self.pinned], probe=self.probe)
        self.adapter = FakeAdapter()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_explicit_successor_requires_settled_lineage_and_clear_snapshot(self):
        q, adapter = self.queue, self.adapter
        raw, _ = _make_torrent(b'one')
        path = str(self.root_dir / 'target')
        rid = q.enqueue(raw, path, 'old')['request_id']
        with self.assertRaises(ValueError):
            q.redownload(rid, 'new', adapter.snapshot)
        q.tick(adapter, dispatch=True)
        with self.assertRaises(ValueError):
            q.redownload(rid, 'new', adapter.snapshot)
        adapter.tasks.clear()
        replacement = _make_torrent(b'two')[0]
        result = q.redownload(rid, 'new', adapter.snapshot, replacement)
        self.assertTrue(q.redownload(rid, 'new', adapter.snapshot, replacement)['reused'])
        with self.assertRaises(ValueError):
            q.redownload(rid, 'another', adapter.snapshot)
        adapter.tasks.append(dict(task_id=999, btih='', directory=path))
        self.assertEqual(q.tick(adapter, dispatch=True)['state'], 'failed')
        self.assertEqual(len(adapter.deliver_calls), 1)
        adapter.tasks.clear()
        q.redownload(result['request_id'], 'next', adapter.snapshot)
        self.assertEqual(q.tick(adapter, dispatch=True)['state'], 'confirmed')

    def test_enqueue_get_idempotency_and_private_permissions(self) -> None:
        raw, _ = _make_torrent(b"alpha.bin", seed=b"a")
        dest = self.root_dir / "task-a"

        rec = self.queue.enqueue(raw, str(dest), "key-1")
        self.assertEqual(set(rec.keys()), {"request_id", "state", "task_id", "reused"})
        self.assertEqual(len(rec["request_id"]), 32)
        self.assertEqual(rec["state"], "queued")
        self.assertIsNone(rec["task_id"])
        self.assertFalse(rec["reused"])

        got = self.queue.get(rec["request_id"])
        self.assertEqual(set(got.keys()), {"request_id", "state", "task_id"})
        self.assertEqual(got, {"request_id": rec["request_id"], "state": "queued", "task_id": None})

        with self.assertRaises(KeyError):
            self.queue.get("0" * 32)

        self.assertEqual(stat.S_IMODE(self.state_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.state_dir / "queue.db").stat().st_mode), 0o600)
        tfile = self.state_dir / "torrents" / f"{rec['request_id']}.torrent"
        self.assertFalse(tfile.exists())

        # Dispatch and create a file inside dest; idempotent retry must still succeed.
        done = self.queue.tick(self.adapter, dispatch=True)
        self.assertIsNotNone(done)
        self.assertEqual(done["state"], "confirmed")
        self.assertEqual(stat.S_IMODE(tfile.stat().st_mode), 0o600)
        self.assertEqual(tfile.read_bytes(), raw)

        (dest / "downloaded.bin").write_bytes(b"data")

        reused = self.queue.enqueue(raw, str(dest), "key-1")
        self.assertEqual(reused["request_id"], rec["request_id"])
        self.assertEqual(reused["state"], "confirmed")
        self.assertEqual(reused["task_id"], done["task_id"])
        self.assertTrue(reused["reused"])

        # Same key with different payload or directory must conflict.
        other_raw, _ = _make_torrent(b"beta.bin", seed=b"b")
        with self.assertRaises(ValueError):
            self.queue.enqueue(other_raw, str(dest), "key-1")
        with self.assertRaises(ValueError):
            self.queue.enqueue(raw, str(self.root_dir / "task-other"), "key-1")

    def test_directory_exclusivity_emptiness_capacity_and_245_byte_limit(self) -> None:
        raw, _ = _make_torrent(b"item.bin", seed=b"item")

        # Non-empty directory rejected.
        nonempty = self.root_dir / "nonempty"
        nonempty.mkdir()
        (nonempty / "leftover").write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.queue.enqueue(raw, str(nonempty), "k-nonempty")

        # Outside pinned root rejected.
        outside = self.base / "outside"
        with self.assertRaises(ValueError):
            self.queue.enqueue(raw, str(outside), "k-outside")

        # Excess capacity rejected.
        huge_raw, _ = _make_torrent(b"huge.bin", length=10**18, seed=b"huge")
        with self.assertRaises(ValueError):
            self.queue.enqueue(huge_raw, str(self.root_dir / "huge"), "k-huge")

        # Exact 245 UTF-8 byte path succeeds; 246 UTF-8 byte path fails (including multi-byte UTF-8).
        resolved_root = str(self.root_dir.resolve())
        prefix_bytes = len(resolved_root.encode("utf-8")) + 1
        rem_245 = 245 - prefix_bytes
        part1 = "a" * min(100, rem_245 - 2)
        part2 = "b" * (rem_245 - len(part1) - 1)
        exact_245 = f"{resolved_root}/{part1}/{part2}"
        self.assertEqual(len(exact_245.encode("utf-8")), 245)
        ok_rec = self.queue.enqueue(raw, exact_245, "k-245")
        self.assertEqual(ok_rec["state"], "queued")

        too_long = f"{resolved_root}/{'测' * 80}/x"
        self.assertGreater(len(too_long.encode("utf-8")), 245)
        with self.assertRaises(ValueError):
            self.queue.enqueue(raw, too_long, "k-246")

        # Overlapping or duplicate exclusive directory rejected for a new key.
        claimed = self.root_dir / "exclusive"
        self.queue.enqueue(_make_torrent(b"exclusive.bin")[0], str(claimed), "k-excl-1")
        raw = _make_torrent(b"different.bin")[0]
        with self.assertRaises(ValueError):
            self.queue.enqueue(raw, str(claimed), "k-excl-2")
        with self.assertRaises(ValueError):
            self.queue.enqueue(raw, str(claimed / "nested"), "k-excl-3")

    def test_confirmed_budget_requires_matching_completion_and_rechecks(self):
        from unittest.mock import Mock, patch
        one, two = (str(self.root_dir / name) for name in ('one', 'two'))
        self.queue.enqueue(_make_torrent(b'one')[0], one, 'first')
        self.assertEqual(self.queue.tick(self.adapter, dispatch=True)['state'], 'confirmed')
        task = self.adapter.tasks[0]
        raw = _make_torrent(b'two')[0]
        with patch('thunderctl.storage.shutil.disk_usage', return_value=Mock(free=67108864 + 5000)):
            with self.assertRaisesRegex(ValueError, 'capacity'):
                self.queue.enqueue(raw, two, 'second')
            q = Queue(self.state_dir, [self.pinned], probe=self.probe, capacity_snapshot=self.adapter.snapshot)
            task.update(eligible=True, completed_bytes=4096)
            for change in [dict(eligible=False), dict(completed_bytes=4095), dict(directory=two),
                           dict(btih=''), dict(task_id=999)]:
                with patch.dict(task, change), self.assertRaisesRegex(ValueError, 'capacity'):
                    q.enqueue(raw, two, 'second')
            q.enqueue(raw, two, 'second')
            task['completed_bytes'] = None
            self.assertEqual(q.tick(self.adapter, dispatch=True)['state'], 'failed')
            self.assertEqual(len(self.adapter.deliver_calls), 1)

    def test_pending_budget_duplicate_and_preflight(self):
        from unittest.mock import Mock, patch
        dest = self.root_dir / "one"
        other = str(self.root_dir / "two")
        raw = _make_torrent(b"one.bin")[0]
        rec = self.queue.enqueue(raw, str(dest), "one")
        with self.assertRaisesRegex(ValueError, "torrent already claimed"):
            self.queue.enqueue(raw, other, "other")
        with patch("thunderctl.storage.shutil.disk_usage", return_value=Mock(free=67108864 + 5000)):
            with self.assertRaisesRegex(ValueError, "capacity"):
                self.queue.enqueue(_make_torrent(b"two.bin")[0], other, "two")
        self.adapter.preflight = Mock(side_effect=RuntimeError("locked"))
        with self.assertRaisesRegex(RuntimeError, "locked"):
            self.queue.tick(self.adapter, dispatch=True)
        self.assertEqual(self.queue.get(rec["request_id"])["state"], "queued")
        self.assertFalse(dest.exists())
        self.assertEqual(self.adapter.deliver_calls, [])

    def test_tick_dispatch_guard_and_snapshot_correlation(self) -> None:
        raw, btih = _make_torrent(b"movie.bin", seed=b"movie")
        dest = self.root_dir / "movie"
        norm_dest = str(dest.resolve())

        # A known conflict must not cross the delivery boundary.
        self.adapter.tasks.append({"task_id": 50, "btih": btih, "directory": norm_dest})
        self.queue.enqueue(raw, norm_dest, "blocked")
        self.assertEqual(self.queue.tick(self.adapter, dispatch=True)["state"], "failed")
        self.assertEqual(self.adapter.deliver_calls, [])
        self.adapter.tasks.clear()
        # A task without metadata still contributes to the pre-delivery ID set.
        self.adapter.tasks.append({"task_id": 50, "btih": "", "directory": ""})

        observed_during_deliver: List[str] = []

        def check_state(_tpath: Path, _dir: str) -> None:
            observed_during_deliver.append(self.queue.get(rec["request_id"])["state"])

        self.adapter.on_deliver = check_state
        rec = self.queue.enqueue(raw, str(dest), "k-corr")

        self.assertIsNone(self.queue.tick(self.adapter, dispatch=False))
        self.assertEqual(self.adapter.deliver_calls, [])

        res = self.queue.tick(self.adapter, dispatch=True)
        self.assertEqual(observed_during_deliver, ["unknown"])
        self.assertIsNotNone(res)
        self.assertEqual(res["state"], "confirmed")
        self.assertEqual(res["task_id"], 101)
        self.assertNotEqual(res["task_id"], 50)

    def test_unknown_blocks_subsequent_never_resends_and_reconciles_readonly(self) -> None:
        raw1, btih1 = _make_torrent(b"first.bin", seed=b"first")
        raw2, btih2 = _make_torrent(b"second.bin", seed=b"second")
        dest1 = self.root_dir / "d1"
        dest2 = self.root_dir / "d2"

        r1 = self.queue.enqueue(raw1, str(dest1), "k-u1")
        r2 = self.queue.enqueue(raw2, str(dest2), "k-u2")

        self.adapter.fail_deliver = RuntimeError("simulated delivery failure")
        res1 = self.queue.tick(self.adapter, dispatch=True)
        self.assertIsNotNone(res1)
        self.assertEqual(res1["state"], "unknown")
        self.assertIsNone(res1["task_id"])
        self.assertEqual(len(self.adapter.deliver_calls), 1)

        # Unknown blocks subsequent ticks and never resends r1.
        self.adapter.fail_deliver = None
        self.assertIsNone(self.queue.tick(self.adapter, dispatch=True))
        self.assertEqual(len(self.adapter.deliver_calls), 1)

        # Reconcile with wrong directory / wrong hash does not confirm.
        self.adapter.tasks.append({"task_id": 200, "btih": btih1, "directory": str(dest2.resolve())})
        self.adapter.tasks.append({"task_id": 201, "btih": btih2, "directory": str(dest1.resolve())})
        self.assertEqual(self.queue.reconcile(r1["request_id"], self.adapter)["state"], "unknown")
        self.assertEqual(len(self.adapter.deliver_calls), 1)

        # Ambiguous match (two new matching tasks) stays unknown.
        self.adapter.tasks.append({"task_id": 202, "btih": btih1, "directory": str(dest1.resolve())})
        self.adapter.tasks.append({"task_id": 203, "btih": btih1, "directory": str(dest1.resolve())})
        self.assertEqual(self.queue.reconcile(r1["request_id"], self.adapter)["state"], "unknown")

        # Unique match confirms r1 and unblocks r2.
        self.adapter.tasks = [{"task_id": 202, "btih": btih1, "directory": str(dest1.resolve())}]
        rec1 = self.queue.reconcile(r1["request_id"], self.adapter)
        self.assertEqual(rec1, {"request_id": r1["request_id"], "state": "confirmed", "task_id": 202})
        self.assertEqual(len(self.adapter.deliver_calls), 1)

        rec2 = self.queue.tick(self.adapter, dispatch=True)
        self.assertIsNotNone(rec2)
        self.assertEqual(rec2["request_id"], r2["request_id"])
        self.assertEqual(rec2["state"], "confirmed")
        self.assertEqual(len(self.adapter.deliver_calls), 2)

        with self.assertRaises(KeyError):
            self.queue.reconcile("f" * 32, self.adapter)

    def test_pre_dispatch_recheck_marks_failed_without_deliver(self) -> None:
        raw, _ = _make_torrent(b"recheck.bin", seed=b"recheck")
        dest1 = self.root_dir / "pop-before-tick"
        dest2 = self.root_dir / "vol-fail"

        r1 = self.queue.enqueue(raw, str(dest1), "k-f1")
        dest1.mkdir()
        (dest1 / "intruder.txt").write_text("bad", encoding="utf-8")

        res1 = self.queue.tick(self.adapter, dispatch=True)
        self.assertEqual(res1, {"request_id": r1["request_id"], "state": "failed", "task_id": None})
        self.assertEqual(self.adapter.deliver_calls, [])

        # Volume probe failure during tick also marks failed without delivering.
        allow_probe = True

        def gated_probe(path: Path) -> dict:
            if not allow_probe:
                raise ValueError("volume offline")
            return self.probe(path)

        q2 = Queue(self.base / "state2", [self.pinned], probe=gated_probe)
        r2 = q2.enqueue(raw, str(dest2), "k-f2")
        allow_probe = False
        res2 = q2.tick(self.adapter, dispatch=True)
        self.assertEqual(res2, {"request_id": r2["request_id"], "state": "failed", "task_id": None})
        self.assertEqual(self.adapter.deliver_calls, [])

    def test_concurrent_enqueue_and_tick_dedup(self) -> None:
        raw, _ = _make_torrent(b"conc.bin", seed=b"conc")
        dest_same = self.root_dir / "conc-same"
        barrier = threading.Barrier(8)

        def worker_same(idx: int) -> Dict[str, Any]:
            barrier.wait()
            return self.queue.enqueue(raw, str(dest_same), "conc-shared-key")

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(worker_same, range(8)))

        ids = {r["request_id"] for r in results}
        self.assertEqual(len(ids), 1)
        self.assertEqual(sum(1 for r in results if not r["reused"]), 1)
        self.assertEqual(sum(1 for r in results if r["reused"]), 7)

        # Different keys racing for the same directory: only one wins.
        dest_race = self.root_dir / "conc-race"
        race_barrier = threading.Barrier(6)

        def worker_race(idx: int) -> Optional[str]:
            race_barrier.wait()
            try:
                return self.queue.enqueue(_make_torrent(b"race.bin")[0], str(dest_race), f"race-key-{idx}")["request_id"]
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            race_out = [x for x in pool.map(worker_race, range(6)) if x is not None]
        self.assertEqual(len(race_out), 1)

        # Enqueue a third item and race tick() across threads: each item delivered at most once.
        self.queue.enqueue(_make_torrent(b"third.bin")[0], str(self.root_dir / "conc-third"), "conc-third-key")
        tick_barrier = threading.Barrier(6)

        def worker_tick(_idx: int) -> List[Dict[str, Any]]:
            tick_barrier.wait()
            seen: List[Dict[str, Any]] = []
            for _ in range(4):
                res = self.queue.tick(self.adapter, dispatch=True)
                if res is not None:
                    seen.append(res)
            return seen

        with ThreadPoolExecutor(max_workers=6) as pool:
            tick_lists = list(pool.map(worker_tick, range(6)))

        dispatched = [item for sub in tick_lists for item in sub]
        self.assertEqual(len(dispatched), 3)
        self.assertEqual(len(self.adapter.deliver_calls), 3)
        self.assertEqual(len({d["request_id"] for d in dispatched}), 3)
        self.assertTrue(all(d["state"] == "confirmed" for d in dispatched))


if __name__ == "__main__":
    unittest.main()
