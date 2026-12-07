"""Tests for decorator template integration.

Verifies that @kv.step produces Behaviors via BehaviorTemplate.match()
and that caller overrides are deep-merged on top of template defaults.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu._task_context import _current_task_id
from kyvvu.schemas import Action, ActionKind, Behavior, EvalResult, Verb


@pytest.fixture(autouse=True)
def clear_task_context():
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


def _make_kv(**kwargs: object) -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1", **kwargs)  # type: ignore[arg-type]
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    return kv


def test_no_overrides_uses_template_defaults():
    """Decorated call with no caller overrides matches template rule."""
    kv = _make_kv()
    kv.start_task()

    @kv.step(ActionKind.step_model)
    def call_llm():
        return "ok"

    call_llm()

    intended: Behavior = kv.runner.evaluate.call_args_list[-1][0][0]
    assert intended.kind == ActionKind.step_model
    assert intended.verb is None
    # Template sets step_name to the function name
    assert intended.step_name == "call_llm"


def test_caller_properties_merge_on_template():
    """Caller properties={} deep-merges on top of template properties."""
    kv = _make_kv()
    kv.start_task()

    @kv.step(ActionKind.step_model, properties={"model_params": {"temperature": "0.5"}})
    def call_llm(model: str = "gpt-4o"):
        return "ok"

    call_llm()

    intended: Behavior = kv.runner.evaluate.call_args_list[-1][0][0]
    # Template provides model identity; caller adds a model parameter.
    assert intended.properties["model"] == "gpt-4o"
    assert intended.properties["model_params"]["temperature"] == "0.5"


def test_caller_step_name_overrides_template():
    """Caller step_name= overrides template step_name."""
    kv = _make_kv()
    kv.start_task()

    @kv.step(ActionKind.step_model, step_name="my-custom-name")
    def call_llm():
        return "ok"

    call_llm()

    intended: Behavior = kv.runner.evaluate.call_args_list[-1][0][0]
    assert intended.step_name == "my-custom-name"


def test_template_match_called_per_invocation():
    """BehaviorTemplate.match() is called once per decorated invocation."""
    kv = _make_kv()
    kv.start_task()

    with patch.object(kv._template, "match", wraps=kv._template.match) as mock_match:

        @kv.step(ActionKind.step_model)
        def call_llm():
            return "ok"

        call_llm()
        mock_match.assert_called_once()


_NAME_TEMPLATE = """\
name: t
version: "1"
rules:
  - id: boundaries
    match: {kind: task.start}
    behavior: {kind: task.start, step_name: "{{ name | default('task.start') }}"}
  - id: end
    match: {kind: task.end}
    behavior: {kind: task.end, step_name: "{{ name | default('task.end') }}"}
  - id: crm
    match: {name_pattern: "^read_crm$"}
    behavior:
      kind: step.resource
      verb: GET
      step_name: "{{ name }}"
      properties: {target: {system: crm}}
  - id: any_name
    match: {name_pattern: ".*"}
    behavior: {kind: step.resource, verb: GET, step_name: "{{ name }}"}
  - id: fallback
    match: {}
    behavior: {kind: step.unknown, step_name: "fallback"}
"""


def _named_kv(tmp_path):
    from kyvvu_templates import BehaviorTemplate

    path = tmp_path / "t.yaml"
    path.write_text(_NAME_TEMPLATE, encoding="utf-8")
    return _make_kv(template=BehaviorTemplate.from_path(path))


def test_name_pattern_matches_the_decorated_function_name(tmp_path):
    kv = _named_kv(tmp_path)
    kv.start_task()

    @kv.step(ActionKind.step_resource, Verb.GET)
    def read_crm():
        return "ok"

    read_crm()

    intended: Behavior = kv.runner.evaluate.call_args_list[-1][0][0]
    assert intended.properties.get("target", {}).get("system") == "crm"
    assert intended.step_name == "read_crm"


def test_name_pattern_non_match_falls_through(tmp_path):
    kv = _named_kv(tmp_path)
    kv.start_task()

    @kv.step(ActionKind.step_resource, Verb.GET)
    def read_other():
        return "ok"

    read_other()

    intended: Behavior = kv.runner.evaluate.call_args_list[-1][0][0]
    assert not intended.properties.get("target")
    assert intended.step_name == "read_other"


def test_step_name_argument_is_not_matched(tmp_path):
    """step_name= is applied after the match, so a rule cannot see it."""
    kv = _named_kv(tmp_path)
    kv.start_task()

    @kv.step(ActionKind.step_resource, Verb.GET, step_name="read_crm")
    def read_other():
        return "ok"

    read_other()

    intended: Behavior = kv.runner.evaluate.call_args_list[-1][0][0]
    assert not intended.properties.get("target")


def test_task_boundary_context_carries_name(tmp_path):
    kv = _named_kv(tmp_path)

    @kv.step(ActionKind.task_start)
    def begin_run():
        return None

    begin_run()
    intended: Behavior = kv.runner.evaluate.call_args_list[-1][0][0]
    assert intended.kind == ActionKind.task_start
    assert intended.step_name == "begin_run"


def test_oversized_input_is_denied_before_evaluation():
    kv = _make_kv()
    kv.start_task()
    kv.runner.evaluate.reset_mock()
    bodies = []

    @kv.step(ActionKind.step_exec)
    def execute(command):
        bodies.append(command)
        return len(command)

    with pytest.raises(KyvvuBlockedError):
        execute('x' * 1_048_576)
    kv.runner.evaluate.assert_not_called()
    denied = kv.runner.record.call_args.args[0]
    assert len(denied.input['command']) < 65_536
    assert denied.properties['template_truncation']
    assert denied.output['status'] == 'blocked'
    assert not bodies


@pytest.mark.parametrize('failure', ['budget', 'invalid'])
def test_mapping_budget_failure_prevents_decorated_body(monkeypatch, failure):
    from kyvvu_templates import limits

    kv = _make_kv()
    kv.start_task()
    executed = []

    @kv.step(ActionKind.step_exec)
    def execute():
        executed.append(True)

    if failure == 'invalid':
        from kyvvu_templates import BehaviorTemplate
        original = BehaviorTemplate.match
        def match(template, context, **kwargs):
            template = template.overlay({'format_version': 2, 'context': {
                'invalid': {'$expr': 'int("echo unsafe")'},
            }, 'rules': []})
            return original(template, context, **kwargs)
        monkeypatch.setattr(BehaviorTemplate, 'match', match)
    else:
        monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 0)
        monkeypatch.setattr(limits, 'WORK_PER_BYTE', 0)
    with pytest.raises(ValueError, match='invalid literal' if failure == 'invalid' else 'budget'):
        execute()
    assert executed == []
