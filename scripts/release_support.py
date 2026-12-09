"""Shared, stdlib-only identities and GitHub transport for package releases."""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPOSITORY = 'Kyvvu/kyvvu-integrations'
ROOT = Path(__file__).resolve().parents[1]


def parse_tag(tag: str, publishers: dict[str, Any]) -> tuple[str, str]:
    match = re.fullmatch(r'([a-z][a-z0-9]*(?:-[a-z0-9]+)*)-v(\d+\.\d+\.\d+(?:[a-z0-9.+-]*)?)', tag)
    if match is None or match[1] not in publishers or match[1] in {'engine', 'cli'}:
        raise ValueError('Unknown integration package tag')
    return match[1], match[2]


def git(*args: str) -> str:
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()


def project_identity(tag: str, commit: str, *, read_git: Callable[..., str] = git) -> dict[str, str]:
    publishers = json.loads((ROOT / 'package-publishers.json').read_text())
    prefix, version = parse_tag(tag, publishers)
    name = {'sdk': 'kyvvu', 'rehearsal': 'kyvvu-release-rehearsal'}.get(prefix, 'kyvvu-' + prefix)
    projects = []
    for path in read_git('ls-tree', '-r', '--name-only', commit).splitlines():
        if path.endswith('/pyproject.toml') and len(Path(path).parts) in {2, 3}:
            config = tomllib.loads(read_git('show', f'{commit}:{path}'))
            if config.get('project', {}).get('name') == name:
                projects.append((path, config))
    if len(projects) != 1:
        raise ValueError('Package must resolve to exactly one project')
    path, config = projects[0]
    module = config['tool']['setuptools']['packages']['find']['include'][0]
    actual = config['project'].get('version')
    if actual is None:
        attr = config['tool']['setuptools']['dynamic']['version']['attr']
        source, variable = attr.rsplit('.', 1)
        tree = ast.parse(read_git('show', f'{commit}:{Path(path).parent}/{source.replace(".", "/")}.py'))
        actual = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == variable for target in node.targets))
    if actual != version:
        raise ValueError('Project version differs from tag')
    return {'distribution': name, 'version': version, 'module': module, 'path': str(Path(path).parent)}


def validate_files(files: Any) -> None:
    if not isinstance(files, dict) or len(files) != 2:
        raise ValueError('Record inventory must contain one wheel and one sdist')
    if sum(name.endswith('.whl') for name in files) != 1 or sum(name.endswith('.tar.gz') for name in files) != 1:
        raise ValueError('Record inventory must contain one wheel and one sdist')
    for name, digest in files.items():
        if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.+-]*', name)
                or not isinstance(digest, str) or re.fullmatch('[0-9a-f]{64}', digest) is None):
            raise ValueError('Invalid record inventory filename or sha256')


class GitHub:
    """Never send the GitHub token to an index or an asset redirect."""

    def request(self, path: str, method: str = 'GET', data: Any = None, *, raw: bool = False) -> Any:
        url = f'https://api.github.com/repos/{REPOSITORY}/{path}'
        headers = {'Authorization': 'Bearer ' + os.environ['GH_TOKEN'],
                   'Accept': 'application/octet-stream' if raw else 'application/vnd.github+json',
                   'X-GitHub-Api-Version': '2022-11-28', 'Content-Type': 'application/json'}
        body = json.dumps(data).encode() if data is not None else None
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        # urllib drops Authorization on neither every redirect nor every host. gh
        # handles authenticated release-asset redirects without forwarding credentials.
        if raw:
            return subprocess.check_output(['gh', 'api', f'repos/{REPOSITORY}/{path}',
                                            '-H', 'Accept: application/octet-stream'])
        with urllib.request.urlopen(request, timeout=60) as response:
            result = response.read()
        return json.loads(result) if result else None

    def release(self, tag: str) -> Any:
        try:
            return self.request('releases/tags/' + tag)
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
        # The tag endpoint only returns published releases. Draft recovery must
        # inspect the authenticated release list, including older pages.
        page = 1
        while True:
            releases = self.request(f'releases?per_page=100&page={page}')
            matching = [release for release in releases if release['tag_name'] == tag]
            if matching:
                if len(matching) != 1:
                    raise ValueError('Ambiguous releases for tag')
                return matching[0]
            if len(releases) < 100:
                return None
            page += 1

    def record(self, release: dict[str, Any]) -> bytes:
        assets = [asset for asset in release['assets'] if asset['name'] == 'release-record.json']
        if len(assets) != 1:
            raise ValueError('Release must contain exactly one release-record.json')
        content: bytes = self.request(f'releases/assets/{int(assets[0]["id"])}', raw=True)
        return content
