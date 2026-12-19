"""Publish the same build's record; only same-run failed-job recovery is supported."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

from release_support import GitHub, REPOSITORY, project_identity, validate_files


def make_record(distribution: str, version: str, tag: str, commit: str, run_id: int,
                artifact: Path) -> dict[str, Any]:
    files = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(artifact.iterdir())}
    validate_files(files)
    return dict(schema=1, distribution=distribution, version=version, tag=tag, commit=commit,
                workflow='.github/workflows/publish.yml', run_id=run_id, files=files)


def record_action(release: dict[str, Any] | None, prior: bytes | None, current: bytes) -> str:
    if release is None:
        return 'create'
    if release.get('draft') is True:
        return 'recreate'
    if prior == current:
        return 'accept'
    raise ValueError('Tag is burnt: different or absent record; bump version and create a new tag')


def publish_record(tag: str, record: bytes, github: GitHub, path: Path) -> None:
    release = github.release(tag)
    prior = None
    if release is not None and not release['draft']:
        try:
            prior = github.record(release)
        except ValueError:
            pass
    action = record_action(release, prior, record)
    if action == 'accept':
        return
    if action == 'recreate':
        github.request(f'releases/{release["id"]}', 'DELETE')
    release = github.request('releases', 'POST', {'tag_name': tag, 'name': tag, 'draft': True})
    path.write_bytes(record)
    subprocess.run(['gh', 'release', 'upload', tag, str(path), '--repo', REPOSITORY], check=True)
    github.request(f'releases/{release["id"]}', 'PATCH', {'draft': False})


def main() -> None:
    tag, commit = os.environ['TAG'], os.environ['COMMIT']
    identity = project_identity(tag, commit)
    record = make_record(identity['distribution'], identity['version'], tag, commit,
                         int(os.environ['GITHUB_RUN_ID']), Path('dist'))
    content = (json.dumps(record, sort_keys=True, indent=2) + '\n').encode()
    publish_record(tag, content, GitHub(), Path('release-record.json'))


if __name__ == '__main__':
    main()
