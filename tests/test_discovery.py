import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from thunderctl import cli
from thunderctl.adapter import Thunder


class DiscoveryTests(unittest.TestCase):
    def test_chinese_cancel_and_abbreviation_rejection(self):
        stdin = io.StringIO('\n')
        stdin.isatty = lambda: True
        with patch('sys.stdin', stdin), contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(['--zh', 'init']), 1)
            self.assertIn('取消', out.getvalue())
            self.assertIn('绝对', err.getvalue())
            with self.assertRaises(SystemExit) as exc:
                cli.main(['recover', '--app'])
            self.assertEqual(exc.exception.code, 2)

    def invoke(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            rc = cli.main(list(args))
        return rc, json.loads(output.getvalue())

    def test_complete_and_no_io(self):
        parser = cli._build_parser()
        with patch.object(cli.config, 'load', side_effect=AssertionError), \
                patch.object(cli, '_request_json', side_effect=AssertionError), \
                patch.object(subprocess, 'Popen', side_effect=AssertionError):
            rc, catalog = self.invoke('describe')
            self.assertEqual(rc, 0)
            self.assertNotIn(str(Path.home()), json.dumps(catalog))
            for command, entry in catalog['commands'].items():
                rc, details = self.invoke('describe', command)
                self.assertEqual(rc, 0)
                self.assertEqual(entry['effect'], details['effect'])
                argv = [x if x != '<task-id>' else '42' for x in details['example_argv'][1:]]
                self.assertEqual(parser.parse_args(argv).command, command)
            self.assertEqual(catalog['commands']['retry-link']['effect'], 'enqueue')
            self.assertEqual(catalog['commands']['recover']['effect'], 'preferences')
            self.assertEqual(self.invoke('describe', 'wait')[1]['exits']['3'], 'timeout')

    def test_compat_stops_on_conflict_without_config_or_database(self):
        with patch.object(cli.config, 'load', side_effect=AssertionError), \
                patch.object(Thunder, '_read_tasks', side_effect=AssertionError), \
                patch.object(Thunder, 'diagnostics', return_value=dict(supported_version=True,
                             session_ready=True, no_legacy_agent=False)):
            rc, data = self.invoke('compat')
            self.assertEqual((rc, data['blockers']), (1, ['no_legacy_agent']))

    @unittest.skipUnless(sys.platform == 'darwin', 'native macOS helper')
    def test_native_session_returns_booleans(self):
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder)/'runtime'
            source = Path(__file__).resolve().parents[1]/'native/runtime-helper.m'
            subprocess.check_call(['clang', '-fobjc-arc', '-framework', 'Foundation', '-framework',
                                   'AppKit', '-framework', 'CoreGraphics', str(source), '-o', str(binary)])
            flags = json.loads(subprocess.check_output([binary, 'session']))
            for key in ('available', 'locked', 'on_console', 'login_done', 'thunder_running'):
                self.assertIs(type(flags[key]), bool)
