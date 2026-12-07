"""Real PyPI publication stays closed until a release enables it."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
GATE = "vars.PYPI_PUBLISH_ENABLED == 'true'"


def publish_steps():
    workflow = yaml.safe_load((ROOT / '.github/workflows/publish.yml').read_text())
    return workflow['jobs']['publish']['steps']


def test_pypi_token_is_only_used_behind_the_release_gate():
    steps = [step for step in publish_steps() if 'secrets.PYPI_TOKEN' in str(step.get('env', {}))]
    assert steps, 'the publish job must use the PyPI token'
    for step in steps:
        assert GATE in step.get('if', '')


def test_a_closed_gate_fails_visibly_before_any_upload():
    steps = publish_steps()
    gate = next(i for i, step in enumerate(steps) if step.get('name') == 'Require release approval for PyPI')
    first_upload = next(i for i, step in enumerate(steps) if 'uv publish' in step.get('run', ''))
    assert gate < first_upload
    assert "!= 'true'" in steps[gate]['if'] and 'exit 1' in steps[gate]['run']
