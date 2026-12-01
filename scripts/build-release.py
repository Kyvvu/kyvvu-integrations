"""Resolve a package tag without shell evaluation; refuse version or commit drift."""
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import tomllib

inventory = json.loads(Path('package-publishers.json').read_text())
tag = os.environ['TAG']
match = re.fullmatch(r'([a-z]+)-v([0-9]+\.[0-9]+\.[0-9]+(?:[a-z0-9.+-]*)?)', tag)
if match is None or match[1] not in inventory or match[1] in ('engine', 'cli'):
    raise SystemExit('Unknown integration package tag')
package, version = match.groups()
if os.environ.get('PACKAGE') and os.environ['PACKAGE'] != package:
    raise SystemExit('Package input differs from tag')
head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
tag_commit = subprocess.check_output(['git', 'rev-parse', tag + '^{commit}'], text=True).strip()
if head != tag_commit or head != os.environ['COMMIT']:
    raise SystemExit('Tag does not name candidate commit')
name = 'kyvvu' if package == 'sdk' else 'kyvvu-' + package
paths = [p for p in Path('.').glob('*/*/pyproject.toml') if tomllib.loads(p.read_text()).get('project', {}).get('name') == name]
if len(paths) != 1:
    raise SystemExit('Package must resolve to exactly one project')
if '--validate-only' in sys.argv:
    raise SystemExit(0)
subprocess.run(['python3', 'scripts/prepare-workspace.py'], check=True)
subprocess.run([os.environ.get('UV', 'uv'), 'build', '--package', name, '-o', 'dist'], check=True)
# Check the built metadata as versions may be dynamic.

for wheel in Path('dist').glob('*.whl'):
    with zipfile.ZipFile(wheel) as archive:
        metadata = next(n for n in archive.namelist() if n.endswith('.dist-info/METADATA'))
        if f'\nVersion: {version}\n' not in archive.read(metadata).decode():
            raise SystemExit('Wheel version differs from tag')
