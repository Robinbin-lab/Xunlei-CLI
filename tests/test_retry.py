"""Synthetic unit tests for Queue.enqueue_link reserve_bytes and Queue.retry_link."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Optional
from unittest.mock import Mock, patch

from test_links import _ed2k, _magnet
from test_queue import FakeAdapter, _make_torrent
from thunderctl import links, storage
from thunderctl.queue import Queue


def _btih(seed: int) -> str:
    return bytes((seed * 17 + i * 7 + 3) % 256 for i in range(20)).hex()


def _ed2k_hash(seed: int) -> str:
    return bytes((seed * 13 + i * 11 + 5) % 256 for i in range(16)).hex()


def _sizeless_magnet(btih: Optional[str] = None, dn: Optional[str] = None) -> str:
    return _magnet(btih=btih, xl="1024", dn=dn).replace("&xl=1024", "")


class RetryAndReserveTests(unittest.TestCase):
    """Validate reserve_bytes budget handling and failed direct-link retries."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.state = base / "state"
        self.root = base / "root"
        self.root.mkdir()
        self.probe = lambda _: dict(uuid="fake", mount_path=str(self.root), read_only=False)
        self.roots = [storage.pin_root(self.root, self.probe)]
        self.q = Queue(self.state, self.roots, probe=self.probe)
        self.a = FakeAdapter()
        self.a.allow_links = True
        self.a.deliver_link = Mock()

    def _dest(self, name: str) -> str:
        return str(self.root / name)

    def test_sizeless_magnet_requires_positive_int_reserve_bytes(self) -> None:
        link = _sizeless_magnet(btih=_btih(1), dn="sample.bin")
        dest = self._dest("sizeless-validation")

        with self.assertRaises(ValueError):
            self.q.enqueue_link(link, dest, "k-missing")

        for invalid in (None, 0, -1, -4096, False, True, 1.5, "1024"):
            with self.assertRaises(ValueError):
                self.q.enqueue_link(link, dest, "k-invalid", reserve_bytes=invalid)  # type: ignore[arg-type]

        rec = self.q.enqueue_link(link, dest, "k-valid", reserve_bytes=4096)
        self.assertEqual(len(rec["request_id"]), 32)
        self.assertEqual(rec["state"], "queued")
        self.assertIsNone(rec["task_id"])
        self.assertFalse(rec["reused"])
        self.assertEqual(
            self.q.get(rec["request_id"]),
            {"request_id": rec["request_id"], "state": "queued", "task_id": None},
        )

    def test_sizeless_magnet_budget_accounting_and_same_key_conflict(self) -> None:
        link_a = _sizeless_magnet(btih=_btih(2))
        link_b = _sizeless_magnet(btih=_btih(3))
        link_c = _sizeless_magnet(btih=_btih(4))
        dest_a = self._dest("budget-a")
        dest_b = self._dest("budget-b")
        dest_c = self._dest("budget-c")

        with patch("thunderctl.storage.shutil.disk_usage", return_value=Mock(free=67108864 + 5000)):
            with self.assertRaises(ValueError):
                self.q.enqueue_link(link_a, dest_a, "k-too-large", reserve_bytes=5001)

            rec = self.q.enqueue_link(link_a, dest_a, "k-res", reserve_bytes=4096)
            reused = self.q.enqueue_link(link_a, dest_a, "k-res", reserve_bytes=4096)
            self.assertEqual(reused["request_id"], rec["request_id"])
            self.assertEqual(reused["state"], "queued")
            self.assertIsNone(reused["task_id"])
            self.assertTrue(reused["reused"])

            for changed in (2048, 4097, None):
                with self.assertRaises(ValueError):
                    self.q.enqueue_link(link_a, dest_a, "k-res", reserve_bytes=changed)

            with self.assertRaises(ValueError):
                self.q.enqueue_link(link_b, dest_b, "k-over", reserve_bytes=2048)

            ok = self.q.enqueue_link(link_c, dest_c, "k-fits", reserve_bytes=512)
            self.assertEqual(ok["state"], "queued")

    def test_sized_magnet_and_ed2k_forbid_reserve_bytes(self) -> None:
        sized = _magnet(btih=_btih(5), xl="1024")
        ed2k = _ed2k(size="2048", digest=_ed2k_hash(5))

        for idx, link in enumerate((sized, ed2k)):
            for bad_reserve in (0, -1, 1024, 2048, True, "1024"):
                with self.assertRaises(ValueError):
                    self.q.enqueue_link(
                        link,
                        self._dest(f"forbid-{idx}"),
                        f"k-forbid-{idx}",
                        reserve_bytes=bad_reserve,  # type: ignore[arg-type]
                    )

            rec = self.q.enqueue_link(link, self._dest(f"ok-{idx}"), f"k-ok-{idx}")
            self.assertEqual(rec["state"], "queued")

    def test_retry_failed_direct_link_replay_rekey_and_confirm(self) -> None:
        link = _ed2k(size="2048", digest=_ed2k_hash(6))
        identity = links.inspect(link)["identity"]
        dest = self._dest("retry-ed2k")
        parent = self.q.enqueue_link(link, dest, "orig-key")

        self.a.deliver_link.side_effect = links.NotBound
        failed = self.q.tick(self.a, dispatch=True)
        self.assertEqual(failed, {"request_id": parent["request_id"], "state": "failed", "task_id": None})

        for bad_key in ("orig-key", "", "   ", None):
            with self.assertRaises(ValueError):
                self.q.retry_link(parent["request_id"], bad_key)  # type: ignore[arg-type]

        child = self.q.retry_link(parent["request_id"], "retry-key-1")
        self.assertEqual(len(child["request_id"]), 32)
        self.assertNotEqual(child["request_id"], parent["request_id"])
        self.assertEqual(child["state"], "queued")
        self.assertIsNone(child["task_id"])
        self.assertFalse(child["reused"])
        self.assertEqual(self.q.get(parent["request_id"])["state"], "failed")
        self.assertEqual(
            self.q.get(child["request_id"]),
            {"request_id": child["request_id"], "state": "queued", "task_id": None},
        )

        replayed = self.q.retry_link(parent["request_id"], "retry-key-1")
        self.assertEqual(
            replayed,
            {"request_id": child["request_id"], "state": "queued", "task_id": None, "reused": True},
        )

        with self.assertRaises(ValueError):
            self.q.retry_link(parent["request_id"], "retry-key-2")

        self.a.deliver_link.reset_mock()
        self.a.deliver_link.side_effect = lambda url, d: self.a.tasks.append(
            {"task_id": 77, "btih": identity, "directory": d, "link_size": 2048, "eligible": True}
        )
        done = self.q.tick(self.a, dispatch=True)
        self.assertEqual(done, {"request_id": child["request_id"], "state": "confirmed", "task_id": 77})
        self.a.deliver_link.assert_called_once_with(link, str(Path(dest).resolve()))

        replayed_after = self.q.retry_link(parent["request_id"], "retry-key-1")
        self.assertEqual(
            replayed_after,
            {"request_id": child["request_id"], "state": "confirmed", "task_id": 77, "reused": True},
        )
        with self.assertRaises(ValueError):
            self.q.retry_link(parent["request_id"], "retry-key-2")

    def test_retry_failed_sizeless_magnet_preserves_link_and_directory(self) -> None:
        btih = _btih(7)
        link = _sizeless_magnet(btih=btih)
        dest = self._dest("retry-sizeless")
        parent = self.q.enqueue_link(link, dest, "sl-orig", reserve_bytes=4096)

        self.a.deliver_link.side_effect = links.NotBound
        self.assertEqual(self.q.tick(self.a, dispatch=True)["state"], "failed")

        child = self.q.retry_link(parent["request_id"], "sl-retry-1")
        self.assertNotEqual(child["request_id"], parent["request_id"])
        self.assertEqual(child["state"], "queued")
        self.assertFalse(child["reused"])
        self.assertTrue(self.q.retry_link(parent["request_id"], "sl-retry-1")["reused"])
        with self.assertRaises(ValueError):
            self.q.retry_link(parent["request_id"], "sl-retry-2")

        self.a.deliver_link.reset_mock()
        self.a.deliver_link.side_effect = lambda url, d, *, reserve_bytes: self.a.tasks.append(
            {"task_id": 88, "btih": btih, "directory": d, "eligible": True}
        )
        done = self.q.tick(self.a, dispatch=True)
        self.assertEqual(done, {"request_id": child["request_id"], "state": "confirmed", "task_id": 88})
        self.a.deliver_link.assert_called_once_with(link, str(Path(dest).resolve()), reserve_bytes=4096)

    def test_retry_rejects_non_failed_states_torrents_and_unknown_ids(self) -> None:
        with self.assertRaises(KeyError):
            self.q.retry_link("0" * 32, "k-missing")

        link = _ed2k(size="2048", digest=_ed2k_hash(8))
        identity = links.inspect(link)["identity"]
        link_dest = self._dest("link-states")
        link_rid = self.q.enqueue_link(link, link_dest, "k-link")["request_id"]

        # queued direct link cannot be retried
        with self.assertRaises(ValueError):
            self.q.retry_link(link_rid, "k-link-queued")

        # unknown direct link cannot be retried
        self.a.deliver_link.side_effect = TimeoutError
        self.assertEqual(self.q.tick(self.a, dispatch=True)["state"], "unknown")
        with self.assertRaises(ValueError):
            self.q.retry_link(link_rid, "k-link-unknown")

        # confirmed direct link cannot be retried
        self.a.tasks.append(
            {
                "task_id": 91,
                "btih": identity,
                "directory": str(Path(link_dest).resolve()),
                "link_size": 2048,
                "eligible": True,
            }
        )
        self.assertEqual(self.q.reconcile(link_rid, self.a)["state"], "confirmed")
        with self.assertRaises(ValueError):
            self.q.retry_link(link_rid, "k-link-confirmed")

        # queued and confirmed torrents cannot be retried
        raw_ok, _ = _make_torrent(b"ok.bin", seed=b"t-ok")
        t_ok = self.q.enqueue(raw_ok, self._dest("t-ok"), "k-t-ok")["request_id"]
        with self.assertRaises(ValueError):
            self.q.retry_link(t_ok, "k-t-ok-queued")
        self.assertEqual(self.q.tick(self.a, dispatch=True)["state"], "confirmed")
        with self.assertRaises(ValueError):
            self.q.retry_link(t_ok, "k-t-ok-confirmed")

        # failed torrent cannot be retried
        raw_fail, _ = _make_torrent(b"fail.bin", seed=b"t-fail")
        fail_dir = Path(self._dest("t-fail"))
        t_fail = self.q.enqueue(raw_fail, str(fail_dir), "k-t-fail")["request_id"]
        fail_dir.mkdir()
        (fail_dir / "intruder.txt").write_text("x", encoding="utf-8")
        self.assertEqual(self.q.tick(self.a, dispatch=True)["state"], "failed")
        with self.assertRaises(ValueError):
            self.q.retry_link(t_fail, "k-t-fail-retry")

        # unknown torrent cannot be retried
        raw_unk, _ = _make_torrent(b"unk.bin", seed=b"t-unk")
        t_unk = self.q.enqueue(raw_unk, self._dest("t-unk"), "k-t-unk")["request_id"]
        self.a.fail_deliver = RuntimeError("simulated")
        self.assertEqual(self.q.tick(self.a, dispatch=True)["state"], "unknown")
        with self.assertRaises(ValueError):
            self.q.retry_link(t_unk, "k-t-unk-retry")


if __name__ == "__main__":
    unittest.main()
