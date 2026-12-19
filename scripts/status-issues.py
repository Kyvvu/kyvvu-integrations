"""Open one deduplicated regression issue per integration using GITHUB_TOKEN."""
from __future__ import annotations

import argparse
import fnmatch
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import status_artifact as artifact  # noqa: E402


def gh(*args: str) -> Any:
    result = subprocess.run(['gh', *args], check=True, text=True, capture_output=True)
    return json.loads(result.stdout) if result.stdout.strip().startswith(('[', '{')) else result.stdout.strip()


def owners(root: Path, package: Path) -> str:
    relative = package.relative_to(root).as_posix() + '/integration.yaml'
    matched: list[str] = []
    for line in (root / '.github/CODEOWNERS').read_text().splitlines():
        fields = line.partition('#')[0].split()
        if len(fields) >= 2:
            pattern = fields[0].lstrip('/')
            if fnmatch.fnmatch(relative, pattern) or (pattern.endswith('/') and relative.startswith(pattern)):
                matched = fields[1:]
    return ' '.join(matched)


def publish(root: Path, regressions: list[tuple[str, str]], engine: str, repository: str) -> None:
    artifact.check_version(engine)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*/[A-Za-z0-9][A-Za-z0-9._-]*', repository):
        raise ValueError('Invalid repository name')
    packages = artifact.packages(root)
    entries = artifact.regressions(regressions, packages)
    if not entries:
        return
    existing = gh('issue', 'list', '--repo', repository, '--state', 'open', '--limit', '1000',
                  '--json', 'number,body')
    for name, failures in entries:
        marker = f'<!-- integration-status:{name} -->'
        if any(marker in (issue.get('body') or '') for issue in existing):
            continue
        # Diagnostic text is untrusted. Render it as indented code, without mentions.
        details = '\n'.join('    ' + line.replace('@', '＠') for line in failures.splitlines())
        body = (f'{marker}\n{name} lost verified against kyvvu-engine {engine}.\n\n'
                f'Failing steps\n\n{details}\n\nCode owners {owners(root, packages[name].path)}\n\n'
                'The integration suite computed contributed. See the status workflow artifact for the full run.\n')
        with tempfile.TemporaryDirectory(prefix='status-issue-') as temporary:
            path = Path(temporary) / 'body.md'
            path.write_text(body)
            gh('issue', 'create', '--repo', repository, '--title', f'{name} lost verified on engine {engine}',
               '--body-file', str(path))


def publish_from_artifact(root: Path, saved: Path, repository: str) -> None:
    for engine, entries in artifact.load(root, saved).reports:
        publish(root, entries, engine, repository)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('regressions', type=Path, nargs='?')
    source.add_argument('--artifact-dir', type=Path)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--engine')
    parser.add_argument('--repo', required=True)
    args = parser.parse_args()
    if args.artifact_dir is not None and args.engine is None:
        publish_from_artifact(args.root, args.artifact_dir, args.repo)
    elif args.regressions is not None and args.engine:
        publish(args.root, json.loads(artifact.read(args.regressions)), args.engine, args.repo)
    else:
        parser.error('Pass regressions with --engine or use --artifact-dir alone')


if __name__ == '__main__':
    main()
