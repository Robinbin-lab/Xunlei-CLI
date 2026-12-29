"""Isolated unit tests for thunderctl.demo."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from thunderctl import demo


class DemoTests(unittest.TestCase):
    def test_run_returns_offline_summary_without_external_io(self) -> None:
        expected = {
            "ok": True, "schema_version": 1, "simulation": True, "dispatch_enabled": False,
            "states": ["queued", "confirmed"], "reused": True, "simulated_tasks": 1,
        }
        forbid = RuntimeError("external access is forbidden in offline demo")
        with patch("thunderctl.storage.volume", side_effect=forbid), \
             patch("subprocess.check_output", side_effect=forbid), \
             patch("socket.create_connection", side_effect=forbid):
            result = demo.run()

        self.assertEqual(result, expected)
        serialized = json.dumps(result)
        for token in ("task_id", "request_id", "demo-key", "/", "\\"):
            self.assertNotIn(token, serialized)


if __name__ == "__main__":
    unittest.main()
