"""The checkout is a complete integration workspace with one reviewed engine pin."""
import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_workspace_contains_every_package_and_only_the_external_engine():

    workspace = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    pin = (ROOT / 'engine-source.pin').read_text().strip()
    source = workspace['tool']['uv']['sources']['kyvvu-engine']
    assert source['rev'] == pin
    assert source['subdirectory'] == 'kyvvu-engine'
    assert len(pin) == 40
    assert json.loads((ROOT / 'scripts/public-content.json').read_text())['engine_source_revision'] == pin
    assert not (ROOT / 'kyvvu-engine').exists()
    expected = {
        'kyvvu', 'kyvvu-langchain', 'kyvvu-langgraph', 'kyvvu-crewai',
        'kyvvu-claude', 'kyvvu-acs', 'kyvvu-templates', 'kyvvu-integration-tests', 'kyvvu-pydantic-ai',
    }
    projects = {
        tomllib.loads(path.read_text())['project']['name']
        for pattern in workspace['tool']['uv']['workspace']['members']
        for path in ROOT.glob(pattern + '/pyproject.toml')
    }
    assert projects == expected
    assert len(list(ROOT.rglob('uv.lock'))) == 1
    # Build adapters must remain standalone and match their canonical source.
    canonical = (ROOT / 'scripts/build_backend.py').read_bytes()
    for backend in ROOT.glob('*/*/_build_backend.py'):
        assert backend.read_bytes() == canonical
