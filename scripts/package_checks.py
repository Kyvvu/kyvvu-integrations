"""Run package suites with short, isolated paths for Unix socket fixtures."""
import os
import subprocess
import tempfile
from pathlib import Path


def run_tests(package: Path, *, parallel: bool = False) -> None:
    # Hermes's real subprocess tests bind AF_UNIX sockets beneath tmp_path.
    # Keep these small fixtures short enough for the kernel's 104-byte limit.
    suites = ['tests/']
    if (package / 'stub_tests').is_dir():
        suites.append('stub_tests/')
    if any((package / 'examples').rglob('test_*.py')):
        suites.append('examples/')
    for suite in suites:
        workers = ['-n', 'auto', '--dist', 'worksteal'] if parallel and suite == 'tests/' else []
        with tempfile.TemporaryDirectory(prefix='k', dir='/tmp') as directory:
            subprocess.run([
                os.environ.get('UV', 'uv'), 'run', '--no-sync', '--directory', str(package),
                'pytest', suite, '-q', *workers, '--basetemp=' + directory,
            ], check=True)
