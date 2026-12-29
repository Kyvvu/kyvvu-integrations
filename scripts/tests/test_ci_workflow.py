"""Pull requests get one full check. Each release commit needs its own push run."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())


def test_prs_run_once_and_every_main_commit_keeps_its_release_evidence():
    # PyYAML reads the unquoted Actions key "on" as True.
    assert CI[True] == {'pull_request': None, 'push': {'branches': ['main']}}
    concurrency = CI['concurrency']
    assert 'github.event.pull_request.number || github.run_id' in concurrency['group']
    assert concurrency['cancel-in-progress'] == "${{ github.event_name == 'pull_request' }}"
