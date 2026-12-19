"""Promote an immutable release's exact TestPyPI bytes from trusted main code."""
from __future__ import annotations

import email.parser
import importlib.util
import json
import os
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from collections.abc import Callable
from typing import Any

from release_support import GitHub, REPOSITORY, ROOT, git, parse_tag, project_identity, validate_files


def authorize(ref: str, actor: str, approvers: str, enabled: str, rehearsal: bool) -> None:
    if ref != 'refs/heads/main':
        raise ValueError('Promotion requires main')
    if actor not in approvers.split():
        raise ValueError('Triggering actor is not a release approver')
    # The rehearsal exercises the same switch (design v5 I3): no exception for it.
    if enabled != 'true':
        raise ValueError('PyPI publication is not enabled')


def target_index(prefix: str, rehearsal: bool) -> str:
    if (prefix == 'rehearsal') != rehearsal:
        raise ValueError('Rehearsal mode requires only the rehearsal distribution; production excludes it')
    return 'testpypi' if rehearsal else 'pypi'


def validate_run(run: dict[str, Any], workflow: str, commit: str) -> None:
    if (run.get('repository', {}).get('full_name') != REPOSITORY
            or run.get('path') != f'.github/workflows/{workflow}.yml'
            or run.get('event') != 'push' or run.get('head_sha') != commit
            or run.get('status') != 'completed' or run.get('conclusion') != 'success'
            or (workflow == 'ci' and run.get('head_branch') != 'main')):
        raise ValueError('Workflow run does not bind successful push, repository, workflow and commit')


def validate_record(record: dict[str, Any], release: dict[str, Any], run: dict[str, Any],
                    distribution: str, version: str, tag: str, commit: str) -> None:
    if release.get('immutable') is not True or release.get('draft') is not False or release.get('tag_name') != tag:
        raise ValueError('Release must be immutable, published and bound to tag')
    expected = dict(schema=1, distribution=distribution, version=version, tag=tag, commit=commit,
                    workflow='.github/workflows/publish.yml')
    if any(record.get(key) != value for key, value in expected.items()):
        raise ValueError('Release record identity differs from tag/project')
    if type(record.get('run_id')) is not int or record['run_id'] <= 0 or record['run_id'] != run.get('id'):
        raise ValueError('Release record run_id differs from build run')
    validate_run(run, 'publish', commit)
    validate_files(record.get('files'))


def require_ci(github: GitHub, commit: str) -> None:
    page = 1
    while True:
        runs = github.request(f'actions/workflows/ci.yml/runs?event=push&branch=main&head_sha={commit}'
                              f'&per_page=100&page={page}')['workflow_runs']
        for run in runs:
            try:
                validate_run(run, 'ci', commit)
                return
            except ValueError:
                continue
        if len(runs) < 100:
            raise ValueError('No successful ci.yml push on main at tag commit')
        page += 1


def requires_python(wheel: Path) -> list[str]:
    """uv's interpreter request for the wheel's own Requires-Python, if it has one.

    The runner's python3 is whatever its image ships (3.14 on 2026-12-14), which a
    package may exclude, as kyvvu-crewai 2.0.1 does.
    """
    with zipfile.ZipFile(wheel) as archive:
        name = next(item for item in archive.namelist() if item.endswith('.dist-info/METADATA'))
        metadata = email.parser.Parser().parsestr(archive.read(name).decode())
    return ['--python', metadata['Requires-Python']] if metadata['Requires-Python'] else []


def clean_room(wheel: Path, module: str, index: str) -> None:
    with tempfile.TemporaryDirectory(prefix='release-install-') as scratch:
        environment = Path(scratch) / 'venv'
        # No project or user uv configuration: the clean room depends only on the wheel.
        subprocess.run(['uv', 'venv', '--seed', '--no-config', *requires_python(wheel), str(environment)],
                       cwd=scratch, check=True)
        python = str(environment / 'bin/python')
        url = 'https://test.pypi.org/simple' if index == 'testpypi' else 'https://pypi.org/simple'
        # A minimal, credential-free environment: package build hooks and import-time code see no
        # token (GH_TOKEN, ACTIONS_*, UV_*, cloud keys), no pip config and no second index.
        environment_vars = {key: os.environ[key] for key in ('PATH', 'LANG', 'LC_ALL') if key in os.environ}
        environment_vars.update({'HOME': scratch, 'TMPDIR': scratch, 'PIP_CONFIG_FILE': os.devnull,
                                 'PIP_NO_INPUT': '1', 'PIP_DISABLE_PIP_VERSION_CHECK': '1'})
        subprocess.run([python, '-I', '-m', 'pip', '--isolated', 'install', '--no-cache-dir',
                        str(wheel.resolve()), '--index-url', url], cwd=scratch, env=environment_vars, check=True)
        subprocess.run([python, '-I', '-c', f'import {module}'], cwd=scratch, env=environment_vars, check=True)


def download_inventory(*args: Any, **kwargs: Any) -> None:
    spec = importlib.util.spec_from_file_location('reuse_publication', ROOT / 'scripts/reuse-publication.py')
    assert spec and spec.loader
    reuse = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reuse)
    reuse.download_inventory(*args, **kwargs)


def await_inventory(check: Callable[[], None], *, attempts: int = 20,
                    pause: Callable[[float], None] = time.sleep) -> None:
    """Run the post-upload inventory check until the index shows the upload.

    The index's JSON API shows a successful upload only seconds later; on
    2026-12-14 sdk-v2.0.1 reached PyPI intact while the check right after it
    failed. Retries for about five minutes, then refuses with the last answer.
    """
    for _ in range(attempts - 1):
        try:
            return check()
        except ValueError:
            pause(15)
    check()


def execute(tag: str, rehearsal: bool, github: GitHub, *, read_git: Any = git,
            inventory: Any = download_inventory, install: Any = clean_room,
            run_command: Any = subprocess.run, destination: Path = Path('dist'),
            pause: Callable[[float], None] = time.sleep) -> None:
    prefix, version = parse_tag(tag, json.loads((ROOT / 'package-publishers.json').read_text()))
    index = target_index(prefix, rehearsal)
    commit = read_git('rev-parse', f'refs/tags/{tag}^{{commit}}')
    read_git('merge-base', '--is-ancestor', commit, 'origin/main')
    identity = project_identity(tag, commit, read_git=read_git)
    require_ci(github, commit)
    release = github.release(tag)
    if release is None:
        raise ValueError('Tag has no release')
    record = json.loads(github.record(release))
    run_id = record.get('run_id')
    if type(run_id) is not int or run_id <= 0:
        raise ValueError('Invalid release record run_id')
    run = github.request(f'actions/runs/{run_id}')
    validate_record(record, release, run, identity['distribution'], version, tag, commit)
    inventory(identity['distribution'], version, commit, record['files'], destination, index='testpypi')
    wheel = next(destination.glob('*.whl'))
    install(wheel, identity['module'], index)
    host = 'test.pypi.org' if rehearsal else 'pypi.org'
    publish = ['uv', 'publish', '--check-url', f'https://{host}/simple/']
    environment = dict(os.environ)
    if rehearsal:
        publish += ['--publish-url', 'https://test.pypi.org/legacy/', '--trusted-publishing', 'never']
    else:
        # PyPI Trusted Publishing: OIDC from this workflow and environment, no stored token.
        # uv refuses any credential alongside it, and reads promote.yml's empty token as one.
        publish += ['--trusted-publishing', 'always']
        for key in ('UV_PUBLISH_TOKEN', 'UV_PUBLISH_USERNAME', 'UV_PUBLISH_PASSWORD'):
            environment.pop(key, None)
    run_command([*publish, *(str(destination / name) for name in sorted(record['files']))], check=True,
                env=environment)
    def check() -> None:
        with tempfile.TemporaryDirectory(prefix='release-inventory-') as scratch:
            inventory(identity['distribution'], version, commit, record['files'], Path(scratch), index=index)
    await_inventory(check, pause=pause)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tag', required=True)
    parser.add_argument('--rehearsal', action='store_true')
    args = parser.parse_args()
    authorize(os.environ['GITHUB_REF'], os.environ['TRIGGERING_ACTOR'], os.environ['RELEASE_APPROVERS'],
              os.environ.get('PYPI_PUBLISH_ENABLED', ''), args.rehearsal)
    execute(args.tag, args.rehearsal, GitHub())


if __name__ == '__main__':
    main()
