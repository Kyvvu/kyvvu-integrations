"""Run each package's tests in a separate process to avoid module name collisions."""

import os
import subprocess
from pathlib import Path

from package_checks import run_tests

root = Path(__file__).resolve().parents[1]
for project in sorted(root.glob('*/*/pyproject.toml')):
    run_tests(project.parent)
subprocess.run([os.environ.get('UV', 'uv'), 'run', '--no-sync', 'pytest', 'scripts/tests/', '-q'], cwd=root, check=True)
