"""The public naming guard rejects retired vocabulary with narrow exceptions."""
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('naming', Path(__file__).parents[1] / 'check-naming.py')
assert spec and spec.loader
naming = importlib.util.module_from_spec(spec)
spec.loader.exec_module(naming)


@pytest.mark.parametrize('text', [
    'from kyvvu_engine.' + 'agent_' + 'decision import decision',
    'agents' + '/' + 'kyvvu-claude', 'utilities/skeletons/' + 'agent/',
    'kind: ' + 'agent', 'agent' + ': Claude Code',
    'kind = "' + 'host"', 'kind = "' + 'library"',
    'agent' + ' integration', 'behav' + 'iour', '__' + 'host__',
    'Python' + ' decorators', 'The ' + 'S' + 'DK evaluates policies.',
])
def test_rejects_retired_names(text):
    assert naming.violations(Path('example.py'), text)


@pytest.mark.parametrize('path,text', [
    ('harnesses/example/CHANGELOG.md', 'Migration from agent_' + 'decision'),
    ('package-publishers.json', '{"sdk": {"tag_pattern": "sdk-v{version}"}}'),
    ('VERSIONS', 'SDK_VERSION=2.0.0'),
    ('scripts/check-versions.py', "keys = {'kyvvu': 'S" + "DK'}"),
    ('example.py', 'SDK_VERSION = "2.0.0"'),
    ('example.py', 'OpenAI Agents SDK'),
    ('example.py', 'Claude Agent SDK'),
    ('example.py', 'OTEL_SDK_DISABLED'),
    ('example.py', 'kind: harness\nfrom kyvvu_engine.harness_decision import harness_decision'),
])
def test_allows_current_names_and_preserved_release_or_upstream_names(path, text):
    assert not naming.violations(Path(path), text)


def test_release_allowlist_does_not_hide_unrelated_retired_terms():
    assert naming.violations(Path('package-publishers.json'), '"kind": "' + 'agent"')


def test_pinned_acs_trigger_is_not_an_engine_import_exception():
    trigger = "agent_" + "decision"
    assert not naming.violations(naming.ACS_LOAD_SCHEMA, f'"enum": ["{trigger}"]')
    assert naming.violations(naming.ACS_LOAD_SCHEMA, f"from kyvvu_engine.{trigger} import decision")


def test_upstream_plugin_artifact_exception_does_not_hide_repo_paths():
    path = Path("harnesses/kyvvu-claude/tests/test_native_approval_settings.py")
    assert not naming.violations(path, "agents" + "/change.md")
    assert naming.violations(path, "agents" + "/kyvvu-claude")
