"""Lint, type check and test each workspace package from its own environment."""

import os
import argparse
import subprocess
from pathlib import Path

import tomllib

from package_checks import run_tests

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--no-sync', action='store_true', help='Keep an explicitly installed candidate engine')
parser.add_argument('--package', action='append', help='Check only these distribution names')
args = parser.parse_args()
packages = sorted(path.parent for path in root.glob('*/*/pyproject.toml')
                  if 'project' in tomllib.loads(path.read_text()))
if not packages:
    raise SystemExit('No integration packages found')
if args.package:
    names = {tomllib.loads((package / 'pyproject.toml').read_text())['project']['name'] for package in packages}
    unknown = set(args.package) - names
    if unknown:
        parser.error('Unknown packages: ' + ', '.join(sorted(unknown)))
for package in packages:
    config = tomllib.loads((package / 'pyproject.toml').read_text())
    if args.package and config['project']['name'] not in args.package:
        continue
    if not args.no_sync:
        subprocess.run([os.environ.get('UV', 'uv'), 'sync', '--package', config['project']['name'],
                        '--all-extras', '--group', 'lint', '--locked'], cwd=root, check=True)
    source = package / 'src' if (package / 'src').is_dir() else package
    includes = config.get('tool', {}).get('setuptools', {}).get('packages', {}).get('find', {}).get('include', [])
    modules = sorted({pattern.split('.')[0] for pattern in includes}) if includes else [
        config['project']['name'].replace('-', '_')]
    if not modules or any(not (source / module / '__init__.py').is_file() for module in modules):
        raise SystemExit(f'No import modules found in {package}')
    for command in (['ruff', 'check', '.'], ['mypy', '--strict', *modules]):
        subprocess.run([os.environ.get('UV', 'uv'), 'run', '--no-sync', '--directory', str(package), *command], check=True)
    run_tests(package)
