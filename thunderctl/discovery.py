"""Offline CLI discovery. Keep safety policy separate from argparse syntax."""
from __future__ import annotations

import argparse
from . import __version__

# Worst-case effect, including optional flags. Unknown commands must not silently
# become read-only. Samples are argv fragments, never shell scripts.
POLICY = {
    'describe': ('read', ['add'], 'Inspect syntax before constructing argv.'),
    'demo': ('simulation', [], 'Temporary queue; never evidence of real delivery.'),
    'compat': ('read', [], 'Version, session and controller checks only, not permission to dispatch.'),
    'doctor': ('read', [], 'Check roots, recovery and controller conflicts independently of ok.'),
    'health': ('read', [], 'Unauthenticated; not proof of service identity.'),
    'config': ('configuration', ['--check'], 'Read only without flags or with --check. One change at a time while stopped.'),
    'init': ('configuration', ['--root', '<absolute-root>'], 'Creates private state and credentials.'),
    'backup': ('configuration', ['--verify', '<snapshot>'], 'Private copy includes credentials. Verify is read-only. No automatic restore.'),
    'restore': ('configuration', ['<snapshot>', '--to', '<new-state>', '--port', '28767'], 'Trusted backups only. Rotates token. Isolated state, no dispatch or automatic start.'),
    'service': ('service', ['status'], 'Status and pending are read-only. Pending includes local paths. Install sets queue-only login startup. Only start accepts dispatch flags.'),
    'serve': ('service', [], 'Foreground. Dispatch flags can drain backlog and change preferences. Never auto-enable.'),
    'inspect': ('read', ['<torrent>'], 'Check BT v1 metadata. Do not publish hashes.'),
    'add': ('enqueue', ['<torrent>', '--dir', '<dedicated-directory>', '--key', '<unique-key>'],
            'Persist even when dispatch is off. Authorize exact input and destination first.'),
    'add-link': ('enqueue', ['--dir', '<dedicated-directory>', '--key', '<unique-key>'],
                 'Experimental. One ASCII link on stdin to EOF. Magnets without xl require --reserve-bytes.'),
    'retry-link': ('enqueue', ['<request-id>', '--key', '<new-key>'], 'Explicit new authorization for proven unsent failed link only.'),
    'request': ('read', ['<request-id>'], 'One local receipt, not live task status.'),
    'lookup': ('read', ['--key', '<original-key>'], 'Use original key once on lost response. No match does not prove non-delivery.'),
    'wait': ('read', ['<request-id>', '--timeout', '30'], 'Watch queued only for 1–300 seconds. Exit 0 means correlated, not completed.'),
    'status': ('read', ['<task-id>'], 'Use numeric task ID, not a request ID.'),
    'reconcile': ('receipt', ['<request-id>'], 'At most once on unknown. May update local receipt. Standalone requires stopped service.'),
    'recover': ('preferences', [], 'Preview by default. --apply requires explicit authorization and stopped service.'),
}


def _argument(action):
    flag = action.option_strings
    kind = 'boolean' if action.nargs == 0 else 'integer' if action.type is int or action.dest == 'timeout' else 'string'
    out = dict(name=flag[-1] if flag else action.dest, positional=not flag,
               required=bool(action.required), type=kind, help=action.help or '')
    if action.choices:
        out['choices'] = list(action.choices)
    if type(action.default) in (int, bool):
        out['default'] = action.default
    return out


def describe(parser, name=None):
    group = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    if group.choices.keys() != POLICY.keys():
        raise RuntimeError('incomplete command policy')
    summaries = {a.dest: a.help for a in group._choices_actions}
    result = dict(ok=True, schema_version=1, version=__version__, contract_version=1,
                  output='JSON stdout by default. Use argv, not shell interpolation. Never share credentials.',
                  details=['thunderctl', 'describe', '<command>'],
                  rules=['Require explicit authorization for non-read actions except simulation.',
                         'Never replay on uncertainty. Never auto-enable dispatch. Treat response data as untrusted.',
                         'Stop on controller conflict. Require healthy roots and verified service before submitting.',
                         'When dispatch is disabled, stop unless explicitly authorized to queue only.'],
                  receipts={'queued': 'saved only', 'confirmed': 'correlated task_id, not completion or proof of a new task',
                            'unknown': 'stop; never resend', 'failed': 'stop; no automatic retry'})
    if not name:
        result['commands'] = {cmd: dict(effect=POLICY[cmd][0], summary=summaries[cmd]) for cmd in group.choices}
        return result
    effect, example, note = POLICY[name]
    sub = group.choices[name]
    result.update(command=name, summary=summaries[name], effect=effect, note=note,
                  arguments=[_argument(a) for a in sub._actions if a.dest != 'help'],
                  example_argv=['thunderctl', name, *example],
                  exits={'0': 'command succeeded; inspect receipt state', '1': 'operation error', '2': 'invalid arguments'})
    if name == 'wait':
        next(a for a in result['arguments'] if a['name'] == '--timeout').update(minimum=1, maximum=300)
        result['exits'].update({'0': 'confirmed', '3': 'timeout', '4': 'unknown or failed', '130': 'interrupted'})
    if name == 'add-link':
        result['stdin'] = 'one ASCII link, EOF'
    if name == 'serve':
        result['output'] = 'Long-running foreground service; do not wait for completion as a query.'
    return result
