"""Lint, type check and test each workspace package from its own environment."""

import os
import argparse
import subprocess
from pathlib import Path

import tomllib

from package_checks import run_tests

# These suites repay xdist's worker startup and collection cost.
PARALLEL_SUITES = {
    'kyvvu', 'kyvvu-acs', 'kyvvu-claude', 'kyvvu-hermes', 'kyvvu-langchain', 'kyvvu-langgraph', 'kyvvu-templates',
}

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--no-sync', action='store_true', help='Keep an explicitly installed candidate engine')
parser.add_argument('--package', action='append', help='Check only these distribution names')
parser.add_argument('--parallel', action='store_true', help='Use pytest-xdist for long suites')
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
    name = config['project']['name']
    if args.package and name not in args.package:
        continue
    parallel = args.parallel and name in PARALLEL_SUITES
    if not args.no_sync:
        # A package-only sync omits the workspace's default test group.
        groups = ['--group', 'test'] if parallel else []
        subprocess.run([os.environ.get('UV', 'uv'), 'sync', '--package', name,
                        '--all-extras', '--group', 'lint', *groups, '--locked'], cwd=root, check=True)
    source = package / 'src' if (package / 'src').is_dir() else package
    includes = config.get('tool', {}).get('setuptools', {}).get('packages', {}).get('find', {}).get('include', [])
    modules = sorted({pattern.split('.')[0] for pattern in includes}) if includes else [
        name.replace('-', '_')]
    if not modules or any(not (source / module / '__init__.py').is_file() for module in modules):
        raise SystemExit(f'No import modules found in {package}')
    for command in (['ruff', 'check', '.'], ['mypy', '--strict', *modules]):
        subprocess.run([os.environ.get('UV', 'uv'), 'run', '--no-sync', '--directory', str(package), *command], check=True)
    run_tests(package, parallel=parallel)
