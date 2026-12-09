"""Resolve a package tag without shell evaluation; refuse version or commit drift."""
import os
import subprocess
import sys
import zipfile
from pathlib import Path

from release_support import git, project_identity


def main() -> None:
    tag = os.environ['TAG']
    head = git('rev-parse', 'HEAD')
    tag_commit = git('rev-parse', f'refs/tags/{tag}^{{commit}}')
    if head != tag_commit or head != os.environ['COMMIT']:
        raise ValueError('Tag does not name candidate commit')
    identity = project_identity(tag, head)
    if '--validate-only' in sys.argv:
        return
    subprocess.run(['python3', 'scripts/prepare-workspace.py'], check=True)
    command = [os.environ.get('UV', 'uv'), 'build']
    if identity['distribution'] == 'kyvvu-release-rehearsal':
        command += [identity['path']]
    else:
        command += ['--package', identity['distribution']]
    subprocess.run([*command, '-o', 'dist'], check=True)
    for wheel in Path('dist').glob('*.whl'):
        with zipfile.ZipFile(wheel) as archive:
            metadata = next(n for n in archive.namelist() if n.endswith('.dist-info/METADATA'))
            if f'\nVersion: {identity["version"]}\n' not in archive.read(metadata).decode():
                raise ValueError('Wheel version differs from tag')


if __name__ == '__main__':
    main()
