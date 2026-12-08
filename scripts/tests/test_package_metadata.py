"""Published packages carry repository licensing and supported Python versions."""

from pathlib import Path
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('package', [
    'frameworks/kyvvu-decorator', 'frameworks/kyvvu-langchain', 'frameworks/kyvvu-langgraph',
    'frameworks/kyvvu-crewai', 'frameworks/kyvvu-pydantic-ai',
    'harnesses/kyvvu-claude', 'harnesses/kyvvu-acs',
    'shared/kyvvu-templates',
])
def test_package_license_matches_repository(package):
    project = ROOT / package
    metadata = tomllib.loads((project / 'pyproject.toml').read_text())['project']
    assert metadata['license'] == 'Apache-2.0'
    assert metadata['license-files'] == ['LICENSE']
    license_file = project / metadata['license-files'][0]
    assert license_file.read_text() == (ROOT / 'LICENSE').read_text()



def test_templates_advertise_supported_python_versions():
    def python_classifiers(package):
        project = tomllib.loads((ROOT / package / 'pyproject.toml').read_text())['project']
        return {value for value in project.get('classifiers', [])
                if value.startswith('Programming Language :: Python ::')}

    expected = python_classifiers('frameworks/kyvvu-decorator')
    assert expected
    assert python_classifiers('shared/kyvvu-templates') == expected
