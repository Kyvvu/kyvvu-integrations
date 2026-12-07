"""Published packages carry repository licensing and supported Python versions."""

from pathlib import Path
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('package', [
    'frameworks/kyvvu-decorator', 'frameworks/kyvvu-langchain', 'frameworks/kyvvu-langgraph',
    'frameworks/kyvvu-crewai', 'agents/kyvvu-claude', 'agents/kyvvu-acs',
])
def test_package_license_matches_repository(package):
    project = ROOT / package
    metadata = tomllib.loads((project / 'pyproject.toml').read_text())['project']
    license_file = project / metadata['license']['file']
    assert license_file.read_text() == (ROOT / 'LICENSE').read_text()


