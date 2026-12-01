#!/usr/bin/env python3
"""Test every pinned integration package against a supplied release engine wheel."""
from __future__ import annotations

import os

import argparse
import json
import subprocess
from pathlib import Path

import tomllib

from package_checks import run_tests


def run(root: Path, *command: str) -> None:
    subprocess.run(list(command), cwd=root, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkout', type=Path)
    parser.add_argument('wheel', type=Path)
    args = parser.parse_args()
    root = args.checkout.resolve()
    wheel = args.wheel.resolve()
    if not wheel.is_file() or not wheel.name.startswith('kyvvu_engine-') or wheel.suffix != '.whl':
        parser.error('wheel must be a kyvvu-engine wheel')
    prepare = root / 'scripts/prepare-workspace.py'
    if prepare.is_file():
        run(root, 'python3', str(prepare))
    project = root / 'pyproject.toml'
    original = project.read_text()
    lock = root / 'uv.lock'
    original_lock = lock.read_bytes()
    if 'override-dependencies' in tomllib.loads(original).get('tool', {}).get('uv', {}):
        raise ValueError('Candidate test requires a workspace without existing dependency overrides')
    declaration = 'override-dependencies = [' + json.dumps('kyvvu-engine @ ' + wheel.as_uri()) + ']\n'
    modified = (original.replace('[tool.uv]\n', '[tool.uv]\n' + declaration, 1)
                if '[tool.uv]\n' in original else original + '\n[tool.uv]\n' + declaration)
    try:
        # Populate the exact source pin before replacing the engine with a wheel.
        # The source provides the reviewed conformance corpus, absent from wheels.
        run(root, os.environ.get('UV', 'uv'), 'sync', '--all-packages', '--all-extras', '--group', 'lint', '--locked')
        project.write_text(modified)
        run(root, os.environ.get('UV', 'uv'), 'sync', '--all-packages', '--all-extras', '--group', 'lint', '--no-sources-package', 'kyvvu-engine')
        packages = sorted(path.parent for path in root.glob('*/*/pyproject.toml')
                          if 'project' in tomllib.loads(path.read_text()))
        if not packages:
            raise ValueError('Pinned integrations checkout contains no packages')
        for package in packages:
            if not (package / 'tests').is_dir():
                raise ValueError(f'Integration has no tests: {package.relative_to(root)}')
            run_tests(package)
    finally:
        project.write_text(original)
        lock.write_bytes(original_lock)


if __name__ == '__main__':
    main()
