#!/usr/bin/env python3
"""Rehearse a local release from a clean checkout, without network access."""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import subprocess
import sys

from formula import source_version

ROOT = Path(__file__).resolve().parents[1]
FILES = ['Makefile', 'scripts/install.py', 'native/*.m', 'thunderctl/*.py',
         'README.md', 'README.zh-CN.md', 'NOTICE.md', 'CONTRIBUTING.md', 'SECURITY.md',
         'docs/*.md', 'skills/thunderctl/SKILL.md', 'examples/*.py']


def package(output):
    def run(*args):
        return subprocess.check_output(args, cwd=ROOT)

    if output.is_symlink() or output.resolve().is_relative_to(ROOT):
        raise ValueError('use a separate output directory outside the checkout')
    if Path(os.fsdecode(run('git', 'rev-parse', '--show-toplevel')).strip()).resolve() != ROOT:
        raise ValueError('expected an independent checkout')
    if run('git', 'status', '--porcelain', '--untracked-files=all'):
        raise ValueError('review and commit changes first')
    run(sys.executable, '-B', 'scripts/check_public.py')
    version = source_version()
    output = output.resolve()
    archive = output / f'thunderctl-{version}.tar.gz'
    sums, formula = output / 'SHA256SUMS', output / 'thunderctl.rb'
    if any(os.path.lexists(p) for p in (archive, sums, formula)):
        raise ValueError('refusing to overwrite existing output')
    files = FILES + (['LICENSE'] if (ROOT / 'LICENSE').is_file() else [])
    tar = run('git', 'archive', '--format=tar', f'--prefix=thunderctl-{version}/',
              'HEAD', '--', *files)
    output.mkdir(parents=True, exist_ok=True)
    created = []

    def save(path, data):
        with path.open('xb') as stream:
            created.append(path)
            stream.write(data)

    try:
        data = gzip.compress(tar, mtime=0)
        save(archive, data)
        save(sums, f'{hashlib.sha256(data).hexdigest()}  {archive.name}\n'.encode())
        save(formula, run(sys.executable, '-B', 'scripts/formula.py', archive))
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    print('Created local archive, SHA256SUMS and machine-specific formula. Do not publish.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output_dir', type=Path)
    try:
        package(parser.parse_args().output_dir.expanduser())
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'package: {exc}\n')
