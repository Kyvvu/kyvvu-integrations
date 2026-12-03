"""The factory rejects incomplete evidence and stale documentation."""
from pathlib import Path

import pytest

from kyvvu_integration_tests.catalogue import Catalogue
from kyvvu_integration_tests.coverage import render_coverage


def test_catalogue_rejects_an_unaccounted_event(tmp_path: Path) -> None:
    (tmp_path / 'catalogue.yaml').write_text(
        'version: 1\nsources: [{url: "https://example.com/events", version: "1"}]\n'
        'events: [{name: tool, rules: []}]\n'
    )
    (tmp_path / 'ignored.yaml').write_text('ignored: {}\n')
    (tmp_path / 'captured.yaml').write_text('cases: []\n')
    with pytest.raises(ValueError, match='tool.*mapped or ignored'):
        Catalogue.load(tmp_path, [])


def test_all_integrations_have_generated_coverage() -> None:
    root = Path(__file__).resolve().parents[3]
    for folder in ('sdk', 'langchain', 'langgraph', 'crewai', 'claude', 'acs'):
        package = next(
            path.parent for path in root.glob('*/*/integration.yaml')
            if path.parent.name == ('kyvvu-decorator' if folder == 'sdk' else 'kyvvu-' + folder)
        )
        statement = render_coverage(package)
        assert statement in (package / 'docs/index.md').read_text()


def test_shared_suite_rejects_a_mapper_bypassing_template_loading(tmp_path: Path) -> None:
    from kyvvu_integration_tests.suite import IntegrationTests

    class Broken(IntegrationTests):
        package = Path(__file__).resolve().parents[3] / "frameworks/kyvvu-decorator"
        replay = staticmethod(lambda case, path: [])

    with pytest.raises(AssertionError, match="bypasses BehaviorTemplate.from_path"):
        Broken().test_step_3_capture_uses_shared_template_functions(tmp_path)


def test_expected_properties_cannot_silently_disappear() -> None:
    from kyvvu_integration_tests.suite import contains_fields

    assert contains_fields({"target": {"host": "local", "trust": "internal"}}, {"target": {"host": "local"}})
    assert not contains_fields({"target": {}}, {"target": {"host": "local"}})


def test_coverage_depends_only_on_catalogue_template_and_ignore_list(tmp_path: Path) -> None:
    import shutil

    source = Path(__file__).resolve().parents[3] / "frameworks/kyvvu-decorator"
    shutil.copytree(source / "events", tmp_path / "events")
    shutil.copytree(source / "kyvvu/templates", tmp_path / "kyvvu/templates")
    shutil.copyfile(source / "pyproject.toml", tmp_path / "pyproject.toml")
    (tmp_path / "events/captured.yaml").unlink()
    assert render_coverage(tmp_path) == render_coverage(source)


def test_shared_suite_supports_format_2_capture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Derived facts and finalized fields remain part of the shared contract."""
    from types import SimpleNamespace
    from kyvvu_templates import BehaviorTemplate
    from kyvvu_integration_tests import suite

    template = tmp_path / 'example.template.yaml'
    template.write_text('''format_version: 2
context:
  z_name: {$expr: "raw['tool']"}
  name: {$expr: "z_name"}
rules:
- id: example
  match: {name: local}
  behavior: {kind: step.exec, step_name: local, properties: {$expr: "dict(source=raw['tool'])"}}
finalize:
  input: {$expr: "raw"}
''')
    case = {'id': 'example', 'rule': 'example', 'context': {'tool': 'local'},
            'expected': {'kind': 'step.exec', 'step_name': 'local', 'input': {'tool': 'local'},
                         'properties': {'source': 'local'}}}
    monkeypatch.setattr(suite, 'template_path', lambda package: template)
    monkeypatch.setattr(suite, 'load_catalogue', lambda package: SimpleNamespace(cases=[case]))

    class FormatTwo(suite.IntegrationTests):
        package = tmp_path

        @staticmethod
        def replay(case, path):
            return [BehaviorTemplate.from_path(path).capture(
                case['context'], task_id='task', seq=1, agent_id='offline',
            )]

    checks = FormatTwo()
    checks.test_step_3_every_rule_maps_a_captured_event()
    checks.test_step_3_capture_uses_shared_template_functions(tmp_path)


@pytest.mark.parametrize('variant', ['own-sections', 'misplaced-section', 'wrong-order', 'extra-limitation'])
def test_docs_contract_preserves_section_order_and_scopes_limitations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variant: str,
) -> None:
    from kyvvu_integration_tests import suite

    headings = list(suite.SECTIONS)
    if variant == 'own-sections':
        headings.insert(3, 'Human approval')
    elif variant == 'misplaced-section':
        headings.insert(1, 'Human approval')
    elif variant == 'wrong-order':
        headings[0], headings[1] = headings[1], headings[0]
    page = '\n\n'.join(f'## {heading}\n\nDetails.' for heading in headings)
    if variant == 'own-sections':
        page = page.replace('## Human approval', '### Offline setup\n\nDetails.\n\n## Human approval')
    page += '\n\n' + '\n\n'.join(f'### {heading}\n\nDetails.' for heading in suite.LIMITATIONS)
    if variant == 'extra-limitation':
        page += '\n\n### Another limitation\n\nDetails.\n'
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'docs/index.md').write_text(page)
    monkeypatch.setattr(suite, 'render_coverage', lambda package: 'Details.')

    class Docs(suite.IntegrationTests):
        package = tmp_path

    if variant == 'own-sections':
        Docs().test_step_7_docs()
    else:
        with pytest.raises(AssertionError):
            Docs().test_step_7_docs()
