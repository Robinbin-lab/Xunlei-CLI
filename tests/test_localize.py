"""Unit tests for thunderctl.localize."""
from __future__ import annotations

import contextlib
import io
import unicodedata
import unittest
from unittest.mock import patch

from thunderctl import localize


class LocalizeRenderTests(unittest.TestCase):
    def test_config_and_doctor_chinese_fields_and_status(self):
        cfg = localize.render({
            'ok': True, 'schema_version': 1, 'port': 18767,
            'roots': [{'path': '/example/data', 'volume_uuid': 'vol-123', 'mount_path': '/example/data'}],
        })
        self.assertIn('结果：成功 (OK)', cfg)
        self.assertIn('端口：18767', cfg)
        self.assertIn('路径：/example/data', cfg)
        self.assertIn('卷 UUID：vol-123', cfg)
        self.assertNotIn('schema_version', cfg)

        doc = localize.render({
            'ok': False, 'schema_version': 1, 'roots_ready': False, 'supported_version': True,
            'session_ready': False, 'no_legacy_agent': True, 'service_online': False,
            'no_recovery_log': True, 'dispatch_enabled': None,
            'hints': ['Check the original mount, permissions and native helpers.',
                      'Check the configured port and foreground service.'],
        })
        self.assertIn('本地检查：异常 (ERROR)', doc)
        self.assertIn('根目录就绪：否 (false)', doc)
        self.assertIn('迅雷版本受支持：是 (true)', doc)
        self.assertIn('允许派发：未知 (null)', doc)
        self.assertIn('挂载点', doc)
        self.assertIn('thunderctl serve', doc)

    def test_preserves_machine_states_and_actionable_hints(self):
        receipt = localize.render({
            'ok': False, 'schema_version': 1, 'request_id': '0123456789abcdef0123456789abcdef',
            'state': 'unknown', 'task_id': None, 'error': 'unknown',
            'hint': 'Stop. Never resend automatically.',
        })
        self.assertIn('状态：状态不明 (unknown)', receipt)
        self.assertIn('错误：投递状态不明 (unknown)', receipt)
        self.assertIn('切勿自动重发', receipt)

        timeout = localize.render({
            'ok': False, 'schema_version': 1, 'request_id': 'abcdef0123456789abcdef0123456789',
            'state': 'queued', 'task_id': None, 'error': 'wait_timeout',
        })
        self.assertIn('状态：排队中 (queued)', timeout)
        self.assertIn('错误：等待超时 (wait_timeout)', timeout)
        self.assertIn('保留当前请求 ID', timeout)

        conflict = localize.render({'ok': False, 'schema_version': 1, 'recovery': 'conflict'})
        self.assertIn('恢复状态：存在冲突 (conflict)', conflict)
        self.assertIn('adapter-recovery.json', conflict)

        listening = localize.render({'ok': True, 'schema_version': 1, 'event': 'listening', 'port': 18767, 'dispatch_enabled': False})
        self.assertIn('事件：监听中 (listening)', listening)
        self.assertIn('允许派发：否 (false)', listening)

    def test_prevents_terminal_injection(self):
        out = localize.render({
            'ok': False, 'schema_version': 1,
            'error': 'evil\x1b[31mred\x1b[0m\r\n结果：成功 (OK)',
            'name': 'osc\x1b]52;c;YWJj\x07c1\x9b2Jbidi\u202egnp\u2028bs\x08',
            'bad\x1b[2Jkey\nline': 'val\x00\x7f',
            'hint': 'line1\nline2\x1b[1m',
        })
        self.assertEqual(len(out.splitlines()), 5)
        for line in out.splitlines():
            for ch in line:
                cp = ord(ch)
                self.assertGreaterEqual(cp, 0x20)
                self.assertNotEqual(cp, 0x7F)
                self.assertFalse(0x80 <= cp <= 0x9F)
                self.assertNotIn(unicodedata.category(ch), ('Cc', 'Cf', 'Zl', 'Zp'))
        self.assertIn('\\x1b[31m', out)
        self.assertIn('\\x9b2J', out)
        self.assertIn('\\u202e', out)

    def test_redacts_secrets_without_breaking_safe_fields(self):
        out = localize.render({
            'ok': True, 'schema_version': 1, 'port': 18767, 'token': 'top-secret-token-123',
            'idempotency_key': 'job-key-001', 'session_ready': True, 'private': True,
            'meta': {'authorization': 'Bearer nested-secret', 'cookie': 'sid=cookie-secret', 'path': '/example/data/ok'},
            'reason': 'failed Authorization: Bearer inline-tok1 and https://alice:pw99@host/a?passkey=pk77',
            'hint': 'retry with token=leak88',
        })
        for secret in ('top-secret-token-123', 'nested-secret', 'cookie-secret', 'inline-tok1', 'pw99', 'pk77', 'leak88'):
            self.assertNotIn(secret, out)
        self.assertIn('幂等键：job-key-001', out)
        self.assertIn('会话就绪：是 (true)', out)
        self.assertIn('私有种子：是 (true)', out)
        self.assertIn('路径：/example/data/ok', out)
        self.assertIn('[已隐藏]', out)

    def test_non_dict_payload_and_empty_list(self):
        self.assertEqual(localize.render(None), '结果：失败 (ERROR)')  # type: ignore[arg-type]
        self.assertIn('下载根目录：无', localize.render({'ok': True, 'schema_version': 1, 'roots': []}))


class PromptRootTests(unittest.TestCase):
    def test_prompt_root_reads_path_and_cancels_on_blank(self):
        err = io.StringIO()
        with patch('sys.stdin', io.StringIO('/example/My Disk\n')), contextlib.redirect_stderr(err):
            self.assertEqual(localize.prompt_root(), '/example/My Disk')
        self.assertIn('根目录', err.getvalue())
        self.assertIn('取消', err.getvalue())
        for raw in ('\n', '   \r\n', ''):
            with patch('sys.stdin', io.StringIO(raw)), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(localize.prompt_root(), '')


if __name__ == '__main__':
    unittest.main()
