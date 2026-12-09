"""Promote frozen TestPyPI bytes without rebuilding, then verify PyPI equality."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path


def read_url(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        content: bytes = response.read()
        return content


def promote(tag: str, commit: str, expected: dict[str, str], destination: Path, *,
            index: str = 'testpypi', read: Callable[[str], bytes] = read_url) -> None:
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('Invalid candidate commit')
    package, version = tag.split('-v', 1)
    if not re.fullmatch('[a-z][a-z0-9-]*', package) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9.+_-]*', version):
        raise ValueError('Invalid package identity')
    name = 'kyvvu' if package == 'sdk' else 'kyvvu-' + package
    download_inventory(name, version, commit, expected, destination, index=index, read=read)


def download_inventory(name: str, version: str, commit: str, expected: dict[str, str], destination: Path, *,
                       index: str = 'testpypi', read: Callable[[str], bytes] = read_url) -> None:
    if index not in {'testpypi', 'pypi'}:
        raise ValueError('Unknown index')
    host = 'test.pypi.org' if index == 'testpypi' else 'pypi.org'
    release = json.loads(read(f'https://{host}/pypi/{name}/{version}/json'))
    files = release.get('urls', [])
    actual = {item['filename']: item['digests']['sha256'] for item in files}
    if not expected or actual != expected or len(actual) != len(files):
        raise ValueError('Index inventory differs from frozen candidate')
    destination.mkdir(parents=True, exist_ok=True)
    # A previous invocation must not leave additional files for uv publish's glob.
    if any(p.name not in expected for p in destination.iterdir()):
        raise ValueError('Destination inventory contains unexpected files')
    for item in files:
        filename = item['filename']
        file_host = 'test-files.pythonhosted.org' if index == 'testpypi' else 'files.pythonhosted.org'
        if Path(filename).name != filename or not item['url'].startswith(f'https://{file_host}/'):
            raise ValueError('Unsafe package file location')
        content = read(item['url'])
        if hashlib.sha256(content).hexdigest() != expected[filename]:
            raise ValueError('Downloaded hash differs from frozen candidate')
        if filename.endswith('.whl'):
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                records = [path for path in archive.namelist() if path.endswith('/_build_info.json')]
                if len(records) != 1 or json.loads(archive.read(records[0]))['commit'] != commit:
                    raise ValueError('Wheel does not name candidate commit')
        (destination / filename).write_bytes(content)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-pypi', action='store_true')
    args = parser.parse_args()
    hashes = json.loads(os.environ['CANDIDATE_HASHES'])
    promote(os.environ['TAG'], os.environ['COMMIT'], hashes,
            Path('verified-pypi') if args.verify_pypi else Path('dist'),
            index='pypi' if args.verify_pypi else 'testpypi')


if __name__ == '__main__':
    main()
