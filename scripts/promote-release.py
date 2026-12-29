"""Promote an immutable release's exact TestPyPI bytes from trusted main code."""
from __future__ import annotations

import email.parser
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from collections.abc import Callable
from typing import Any

from release_support import GitHub, REPOSITORY, ROOT, git, parse_tag, project_identity, validate_files

APPROVAL_SCHEMA = 1
RELEASE_PREFIX_ORDER = ('templates', 'sdk', 'claude', 'acs', 'langchain', 'langgraph', 'crewai', 'hermes')


def authorize(ref: str, actor: str, approvers: str, enabled: str, rehearsal: bool) -> None:
    require_main(ref)
    if actor not in approvers.split():
        raise ValueError('Triggering actor is not a release approver')
    # The rehearsal exercises the same switch (design v5 I3): no exception for it.
    if enabled != 'true':
        raise ValueError('PyPI publication is not enabled')


def require_main(ref: str) -> None:
    if ref != 'refs/heads/main':
        raise ValueError('Promotion requires main')


def parse_tags(tag_spec: str, publishers: dict[str, Any], rehearsal: bool) -> list[str]:
    tags = tag_spec.split(',')
    if any(not tag or not tag.isascii() or any(c.isspace() for c in tag) for tag in tags):
        raise ValueError('Invalid tag input')
    if rehearsal and len(tags) != 1:
        raise ValueError('Rehearsal allows a single tag only')
    prefixes = [parse_tag(tag, publishers)[0] for tag in tags]
    if len(set(prefixes)) != len(prefixes):
        raise ValueError('Duplicate release prefix')
    for prefix in prefixes:
        target_index(prefix, rehearsal)
    if not rehearsal and prefixes != sorted(prefixes, key=RELEASE_PREFIX_ORDER.index):
        raise ValueError('Invalid release tag order')
    return tags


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
    if (set(record) != {*expected, 'run_id', 'files'} or type(record['schema']) is not int
            or any(record[key] != value for key, value in expected.items())):
        raise ValueError('Release record identity differs from tag/project')
    validate_build(record['run_id'], run, tag, commit)
    validate_files(record['files'])


def validate_build(run_id: int, run: dict[str, Any], tag: str, commit: str) -> None:
    if type(run_id) is not int or run_id <= 0 or type(run.get('id')) is not int or run_id != run['id']:
        raise ValueError('Release record run_id differs from build run')
    if run.get('head_branch') != tag:
        raise ValueError('Build run belongs to a different tag')
    validate_run(run, 'publish', commit)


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
    if spec is None or spec.loader is None:
        raise RuntimeError('Missing trusted inventory reader')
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


def unique_fields(items: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(items)) != len(items):
        raise ValueError('Duplicate release record field')
    return dict(items)


def load_record(github: GitHub, tag: str, distribution: str, version: str, commit: str) -> tuple[dict[str, Any], str]:
    release = github.release(tag)
    if release is None:
        raise ValueError('Tag has no release')
    raw = github.record(release)
    record = json.loads(raw, object_pairs_hook=unique_fields)
    if not isinstance(record, dict):
        raise ValueError('Expected a release record object')
    run_id = record.get('run_id')
    if type(run_id) is not int or run_id <= 0:
        raise ValueError('Invalid release record run_id')
    run = github.request(f'actions/runs/{run_id}')
    validate_record(record, release, run, distribution, version, tag, commit)
    return record, hashlib.sha256(raw).hexdigest()


def gather_promotion(tag: str, rehearsal: bool, github: GitHub, *, read_git: Any = git,
                     execution_main_sha: str) -> dict[str, Any]:
    if not re.fullmatch('[a-f0-9]{40}', execution_main_sha) or read_git('rev-parse', 'HEAD') != execution_main_sha:
        raise ValueError('Execution must run at pinned main revision')
    prefix, version = parse_tag(tag, json.loads((ROOT / 'package-publishers.json').read_text()))
    target = target_index(prefix, rehearsal)
    commit = read_git('rev-parse', f'refs/tags/{tag}^{{commit}}')
    if not re.fullmatch('[a-f0-9]{40}', commit):
        raise ValueError('Invalid tag commit')
    read_git('merge-base', '--is-ancestor', commit, 'origin/main')
    read_git('merge-base', '--is-ancestor', commit, execution_main_sha)
    distribution = project_identity(tag, commit, read_git=read_git)['distribution']
    require_ci(github, commit)
    record, record_digest = load_record(github, tag, distribution, version, commit)
    return {
        'schema': APPROVAL_SCHEMA,
        'execution_main_sha': execution_main_sha,
        'tag': tag,
        'commit': commit,
        'distribution': distribution,
        'version': version,
        'files': record['files'],
        'record_sha256': record_digest,
        'build_run_id': record['run_id'],
        'target': target,
        'rehearsal': rehearsal,
    }


def approval_digest(packet: dict[str, Any]) -> str:
    material = json.dumps(packet, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(material).hexdigest()


def packet_digest(execution_main_sha: str, rehearsal: bool, entries: list[dict[str, Any]]) -> str:
    if len(entries) == 1:
        return approval_digest(entries[0])
    return approval_digest({
        'schema': APPROVAL_SCHEMA,
        'execution_main_sha': execution_main_sha,
        'rehearsal': rehearsal,
        'entries': smoke_matrix(entries),
    })


def smoke_matrix(entries: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [{'tag': entry['tag'], 'digest': approval_digest(entry)} for entry in entries]


def write_packet(entries: list[dict[str, Any]], digest: str) -> None:
    first = entries[0]
    lines = [
        '## Promotion approval packet',
        '',
        f'Publish to `{first["target"]}` from main `{first["execution_main_sha"]}`.',
        '',
        f'Packet SHA-256 `{digest}`',
    ]
    for item in entries:
        lines.extend([
            '',
            f'### `{item["tag"]}` · `{item["distribution"]}` {item["version"]}',
            '',
            f'Package revision `{item["commit"]}` · Build run `{item["build_run_id"]}`',
            '',
            f'Release record SHA-256 `{item["record_sha256"]}`',
            '',
            '| File | SHA-256 |',
            '| --- | --- |',
        ])
        for name, value in sorted(item['files'].items()):
            lines.append(f'| `{name}` | `{value}` |')
    if path := os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(path, 'a', encoding='utf-8') as summary:
            summary.write('\n'.join(lines) + '\n')
    if path := os.environ.get('GITHUB_OUTPUT'):
        matrix = json.dumps(smoke_matrix(entries), separators=(',', ':'))
        with open(path, 'a', encoding='utf-8') as output:
            output.write(f'digest={digest}\nmatrix={matrix}\n')


def gather_entries(tags: list[str], rehearsal: bool, github: GitHub, *, read_git: Any = git,
                   execution_main_sha: str) -> list[dict[str, Any]]:
    return [gather_promotion(tag, rehearsal, github, read_git=read_git, execution_main_sha=execution_main_sha)
            for tag in tags]


def verify_packet_digest(digest: str, tags: list[str], rehearsal: bool, github: GitHub, *,
                         read_git: Any = git, execution_main_sha: str) -> list[dict[str, Any]]:
    entries = gather_entries(tags, rehearsal, github, read_git=read_git, execution_main_sha=execution_main_sha)
    if packet_digest(execution_main_sha, rehearsal, entries) != digest:
        raise ValueError('Approval digest mismatch')
    return entries


def require_selector_digest(approved: str, preflight_digest: str) -> str:
    if not approved:
        raise ValueError('Approved digest required')
    if not re.fullmatch('[a-f0-9]{64}', approved):
        raise ValueError('Approved digest malformed')
    if approved != preflight_digest:
        raise ValueError('Approved digest mismatch')
    return approved


def preflight(tag_spec: str, rehearsal: bool, github: GitHub, *, read_git: Any = git,
              execution_main_sha: str) -> str:
    publishers = json.loads((ROOT / 'package-publishers.json').read_text())
    tags = parse_tags(tag_spec, publishers, rehearsal)
    entries = gather_entries(tags, rehearsal, github, read_git=read_git, execution_main_sha=execution_main_sha)
    digest = packet_digest(execution_main_sha, rehearsal, entries)
    if approved := os.environ.get('APPROVED_DIGEST'):
        require_selector_digest(approved, digest)
    write_packet(entries, digest)
    print(digest)
    return digest


def verify_approval_digest(digest: str, tag: str, rehearsal: bool, github: GitHub, *,
                           read_git: Any = git, execution_main_sha: str) -> dict[str, Any]:
    context = gather_promotion(tag, rehearsal, github, read_git=read_git,
                               execution_main_sha=execution_main_sha)
    if approval_digest(context) != digest:
        raise ValueError('Approval digest mismatch')
    return context


def smoke_prepare(digest: str, tag: str, rehearsal: bool, github: GitHub, *, read_git: Any = git,
                  execution_main_sha: str, inventory: Any = download_inventory,
                  destination: Path = Path('dist')) -> dict[str, Any]:
    context = verify_approval_digest(digest, tag, rehearsal, github, read_git=read_git,
                                     execution_main_sha=execution_main_sha)
    inventory(context['distribution'], context['version'], context['commit'], context['files'],
              destination, index='testpypi')
    return context


def smoke_install(tag: str, rehearsal: bool, *, read_git: Any = git, install: Any = clean_room,
                  destination: Path = Path('dist')) -> None:
    prefix, _ = parse_tag(tag, json.loads((ROOT / 'package-publishers.json').read_text()))
    commit = read_git('rev-parse', f'refs/tags/{tag}^{{commit}}')
    identity = project_identity(tag, commit, read_git=read_git)
    wheel, = destination.glob('*.whl')
    install(wheel, identity['module'], target_index(prefix, rehearsal))


def publish_context(context: dict[str, Any], rehearsal: bool, *, inventory: Any, run_command: Any,
                    destination: Path, pause: Callable[[float], None]) -> None:
    record_files = context['files']
    index = context['target']
    host = 'test.pypi.org' if rehearsal else 'pypi.org'
    publish = ['uv', 'publish', '--no-config', '--check-url', f'https://{host}/simple/']
    environment = dict(os.environ)
    for key in ('GH_TOKEN', 'GITHUB_TOKEN', 'UV_PUBLISH_URL', 'UV_PUBLISH_CHECK_URL'):
        environment.pop(key, None)
    if rehearsal:
        publish += ['--publish-url', 'https://test.pypi.org/legacy/', '--trusted-publishing', 'never']
    else:
        # PyPI Trusted Publishing: OIDC from this workflow and environment, no stored token.
        # uv refuses any credential alongside it, and reads promote.yml's empty token as one.
        publish += ['--trusted-publishing', 'always']
        for key in ('UV_PUBLISH_TOKEN', 'UV_PUBLISH_USERNAME', 'UV_PUBLISH_PASSWORD'):
            environment.pop(key, None)
    run_command([*publish, *(str(destination / name) for name in sorted(record_files))], check=True,
                env=environment)

    def check() -> None:
        with tempfile.TemporaryDirectory(prefix='release-inventory-') as scratch:
            inventory(context['distribution'], context['version'], context['commit'], record_files,
                      Path(scratch), index=index)

    await_inventory(check, pause=pause)


def execute(tag_spec: str, rehearsal: bool, github: GitHub, *, digest: str, read_git: Any = git,
            inventory: Any = download_inventory, run_command: Any = subprocess.run,
            destination: Path = Path('dist'), pause: Callable[[float], None] = time.sleep,
            execution_main_sha: str) -> None:
    publishers = json.loads((ROOT / 'package-publishers.json').read_text())
    tags = parse_tags(tag_spec, publishers, rehearsal)

    def verified() -> list[tuple[dict[str, Any], Path]]:
        entries = verify_packet_digest(digest, tags, rehearsal, github, read_git=read_git,
                                       execution_main_sha=execution_main_sha)
        return [(item, destination / item['tag'] if len(tags) > 1 else destination) for item in entries]

    for item, folder in verified():
        folder.mkdir(parents=True, exist_ok=True)
        inventory(item['distribution'], item['version'], item['commit'], item['files'], folder, index='testpypi')
    # Re-read the complete ordered packet after staging. An invalid final item
    # must prevent even the first upload.
    for item, folder in verified():
        publish_context(item, rehearsal, inventory=inventory, run_command=run_command,
                        destination=folder, pause=pause)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tag', required=True)
    parser.add_argument('--rehearsal', action='store_true')
    parser.add_argument('--phase', choices=('preflight', 'smoke', 'smoke-install', 'promote'), required=True)
    parser.add_argument('--digest', default='')
    args = parser.parse_args()
    require_main(os.environ['GITHUB_REF'])
    execution_main_sha = os.environ['GITHUB_SHA']
    github = GitHub()
    if args.phase == 'preflight':
        if not os.environ.get('GITHUB_STEP_SUMMARY') or not os.environ.get('GITHUB_OUTPUT'):
            raise SystemExit('Missing approval summary or digest output')
        preflight(args.tag, args.rehearsal, github, execution_main_sha=execution_main_sha)
        return
    if args.phase == 'smoke':
        if not args.digest:
            raise SystemExit('--digest is required for smoke')
        smoke_prepare(args.digest, args.tag, args.rehearsal, github, execution_main_sha=execution_main_sha)
        return
    if args.phase == 'smoke-install':
        smoke_install(args.tag, args.rehearsal)
        return
    authorize(os.environ['GITHUB_REF'], os.environ['TRIGGERING_ACTOR'], os.environ['RELEASE_APPROVERS'],
              os.environ.get('PYPI_PUBLISH_ENABLED', ''), args.rehearsal)
    approved = os.environ.get('APPROVED_DIGEST', '')
    preflight_digest = os.environ.get('PREFLIGHT_DIGEST', '')
    digest = require_selector_digest(approved, preflight_digest)
    with tempfile.TemporaryDirectory(prefix='publish-inventory-') as scratch:
        execute(args.tag, args.rehearsal, github, digest=digest, execution_main_sha=execution_main_sha,
                destination=Path(scratch))


if __name__ == '__main__':
    main()
