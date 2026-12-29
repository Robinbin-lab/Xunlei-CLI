"""Minimal subprocess client. No Skill, service, credentials or real input needed."""
import json
import subprocess
import sys


def discover(executable):
    def call(*args):
        raw = subprocess.check_output([executable, *args], timeout=15, stdin=subprocess.DEVNULL)
        result = json.loads(raw)
        if result.get('schema_version') != 1 or result.get('ok') is not True:
            raise ValueError('unexpected response')
        return result

    catalog = call('describe')
    if catalog.get('contract_version') != 1:
        raise ValueError('unsupported command contract')
    # Never execute an example, server response or arbitrary catalog entry.
    for name, effect in [('demo', 'simulation'), ('add', 'enqueue'), ('wait', 'read')]:
        if catalog['commands'][name]['effect'] != effect:
            raise ValueError('unexpected effect')
    required = [a['name'] for a in call('describe', 'add')['arguments'] if a['required']]
    if set(required) != {'file', '--dir', '--key'}:
        raise ValueError('unexpected submission contract')
    result = call('demo')
    if result.get('simulation') is not True or result.get('simulated_tasks') != 1:
        raise ValueError('unexpected simulation')
    print(json.dumps({'required': required, 'simulation': True, 'states': result['states']}))


if __name__ == '__main__':
    discover(sys.argv[1] if len(sys.argv) == 2 else 'thunderctl')
