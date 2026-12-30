"""Published docs never tell people to install a package version that was not released.

VERSIONS is the release roster: a workspace package is on PyPI only when it has an
entry there. A package without one is installed from source, and its docs say so.
"""
import re
import tomllib
from pathlib import Path

import pytest
from kyvvu_integration_tests.release import released_version

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = {name: released_version(ROOT, name)
            for path in ROOT.glob('*/*/pyproject.toml')
            if (name := tomllib.loads(path.read_text())['project']['name']).startswith('kyvvu')}
UNRELEASED = sorted(name for name, version in PACKAGES.items() if version is None)
PAGES = sorted([ROOT / 'README.md', *(path for pattern in ('frameworks/**/*.md', 'harnesses/**/*.md', 'shared/**/*.md')
                                      for path in ROOT.glob(pattern) if 'CHANGELOG' not in path.name)])
INSTALL = re.compile(r'\b(?:pip|uv pip|uv tool) install\b[^`\n]*')
PIN = re.compile(r'(?<![\w-])(kyvvu(?:-[a-z]+)*)==([0-9][\w.+-]*)')


def problems(text: str) -> list[str]:
    found = [f'{name}=={version} is not the version VERSIONS records as released: {PACKAGES[name]}'
             for name, version in PIN.findall(text) if name in PACKAGES and version != PACKAGES[name]]
    for command in INSTALL.findall(text):
        # A direct reference ("name @ git+https://...") installs from source, not PyPI.
        words = set(re.split(r'[\s"\'\[]+', re.sub(r'[\w-]+\s*@\s*\S+', '', command)))
        found += [f'unreleased {name} installed from PyPI: {command.strip()}' for name in UNRELEASED if name in words]
    return found


def test_roster_covers_released_packages():
    assert PACKAGES['kyvvu'] and None in PACKAGES.values() and len(PACKAGES) > 5


@pytest.mark.parametrize('page', PAGES, ids=lambda p: str(p.relative_to(ROOT)))
def test_install_instructions_name_released_versions(page):
    assert problems(page.read_text()) == []


def test_readme_marks_unreleased_packages():
    rows = [line for line in (ROOT / 'README.md').read_text().splitlines() if line.startswith('|')]
    unmarked = [name for name in UNRELEASED
                if any(f'`{name}`' in row and 'not yet released' not in row for row in rows)]
    assert unmarked == []


def test_an_unreleased_pin_is_caught():
    PACKAGES['kyvvu-example'] = None
    UNRELEASED.append('kyvvu-example')
    try:
        assert problems('Install `kyvvu-example==0.1.0`.\n\n    python -m pip install kyvvu-example\n') == [
            'kyvvu-example==0.1.0 is not the version VERSIONS records as released: None',
            'unreleased kyvvu-example installed from PyPI: pip install kyvvu-example']
        assert problems('pip install "kyvvu-example @ git+https://github.com/Kyvvu/kyvvu-integrations.git'
                        '#subdirectory=frameworks/kyvvu-example"') == []
    finally:
        del PACKAGES['kyvvu-example']
        UNRELEASED.remove('kyvvu-example')


RELEASED_READMES = sorted(path for pattern in ('frameworks', 'harnesses', 'shared') for path in ROOT.glob(f'{pattern}/*/README.md')
                          if PACKAGES.get(tomllib.loads((path.parent / 'pyproject.toml').read_text())['project']['name']))


@pytest.mark.parametrize('page', RELEASED_READMES, ids=lambda p: str(p.relative_to(ROOT)))
def test_readme_links_work_on_pypi(page):
    assert re.findall(r'\]\((?!https?://|#|mailto:)[^)]*\)', page.read_text()) == []
