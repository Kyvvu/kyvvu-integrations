"""Prepare provenance for moved packages before editable installs or builds."""
import json
import subprocess
from pathlib import Path

import tomllib

root = Path(__file__).resolve().parents[1]
result = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root, text=True, capture_output=True)
commit = result.stdout.strip() if result.returncode == 0 else (root / 'engine-source.pin').read_text().strip()
versions = dict(line.partition('#')[0].strip().split('=', 1)
                for line in (root / 'VERSIONS').read_text().splitlines()
                if line.partition('#')[0].strip())
for project in [*root.glob('*/*/pyproject.toml'), root / 'rehearsal/pyproject.toml']:
    config = tomllib.loads(project.read_text())
    dynamic = config.get('tool', {}).get('setuptools', {}).get('dynamic', {}).get('version', {})
    if 'attr' not in dynamic:
        continue
    module = dynamic['attr'].split('.')[0]
    path = project.parent / module / '_build_info.json'
    path.write_text(json.dumps({'commit': commit, 'versions': versions}, indent=2, sort_keys=True) + '\n')
