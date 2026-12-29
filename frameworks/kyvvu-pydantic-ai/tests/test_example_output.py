"""The offline example gives a short, useful result without dumping its trace."""
import os
from pathlib import Path
import subprocess
import sys


def test_offline_example_summary(tmp_path):
    example = Path(__file__).parents[1] / 'examples/offline.py'
    env = {key: value for key, value in os.environ.items() if not key.startswith('KV_')}
    result = subprocess.run([sys.executable, str(example)], cwd=tmp_path, env=env,
                            capture_output=True, text=True, check=True, timeout=30)
    assert result.stdout.splitlines() == ['ALLOWED: read_record', 'BLOCKED: delete_record (body did not run)']
