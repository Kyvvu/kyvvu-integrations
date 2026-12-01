"""Open one deduplicated regression issue per integration using GITHUB_TOKEN."""
from __future__ import annotations

import argparse
import fnmatch
import json
from pathlib import Path
import subprocess
import tempfile
from typing import Any

import yaml


def gh(*args: str) -> Any:
    result = subprocess.run(['gh', *args], check=True, text=True, capture_output=True)
    return json.loads(result.stdout) if result.stdout.strip().startswith(('[', '{')) else result.stdout.strip()


def owners(root: Path, name: str) -> str:
    package = next(path.parent for path in root.glob('*/*/integration.yaml')
                   if yaml.safe_load(path.read_text())['name'] == name)
    relative = package.relative_to(root).as_posix() + '/integration.yaml'
    matched: list[str] = []
    for line in (root / '.github/CODEOWNERS').read_text().splitlines():
        fields = line.partition('#')[0].split()
        if len(fields) >= 2 and (fields[0] == '*' or fnmatch.fnmatch(relative, fields[0].lstrip('/'))):
            matched = fields[1:]
    return ' '.join(matched)


def publish(root: Path, regressions: list[list[str]], engine: str, repository: str) -> None:
    existing = gh('issue', 'list', '--repo', repository, '--state', 'open', '--limit', '1000',
                  '--json', 'number,body')
    for name, failures in regressions:
        marker = f'<!-- integration-status:{name} -->'
        if any(marker in issue['body'] for issue in existing):
            continue
        body = (f'{marker}\n{name} lost verified against kyvvu-engine {engine}.\n\n'
                f'Failing steps:\n\n{failures}\n\nCode owners: {owners(root, name)}\n\n'
                'The integration suite computed contributed. See the status workflow artifact for the full run.\n')
        with tempfile.TemporaryDirectory(prefix='status-issue-') as temporary:
            path = Path(temporary) / 'body.md'
            path.write_text(body)
            gh('issue', 'create', '--repo', repository, '--title', f'{name} lost verified on engine {engine}',
               '--body-file', str(path))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('regressions', type=Path)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--engine', required=True)
    parser.add_argument('--repo', required=True)
    args = parser.parse_args()
    publish(args.root, json.loads(args.regressions.read_text()), args.engine, args.repo)


if __name__ == '__main__':
    main()
