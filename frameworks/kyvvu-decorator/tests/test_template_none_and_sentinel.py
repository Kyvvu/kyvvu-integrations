"""``template=None`` means no template; ``kyvvu.default_template`` means the
built-in or ``KV_TEMPLATE_LOCATION`` (#560). A decorator-slot template must
cover all four ``task.*`` types, checked at construction."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from kyvvu_templates import BehaviorTemplate

import kyvvu
from kyvvu import ActionKind, Kyvvu, Verb
from kyvvu._task_context import _current_task_id
from kyvvu.exceptions import KyvvuConfigError
from tests.template_helpers import covering_yaml

_BARE = BehaviorTemplate({"name": "bare", "version": "1.0", "rules": []})


@pytest.fixture(autouse=True)
def _clear_task_context():
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


def _kv(**kw) -> Kyvvu:  # type: ignore[no-untyped-def]
    kv = Kyvvu(api_key="k", agent_id="ag-1", **kw)
    kv._runner = MagicMock()
    return kv


def test_sentinel_behaves_as_the_old_none(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)
    assert _kv()._template.name == "decorator"  # type: ignore[union-attr]
    assert _kv(template=kyvvu.default_template)._template.name == "decorator"  # type: ignore[union-attr]

    path = tmp_path / "env.yaml"
    path.write_text(covering_yaml("from-env"))
    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(path))
    assert _kv(template=kyvvu.default_template)._template.name == "from-env"  # type: ignore[union-attr]


def test_a_template_that_omits_a_boundary_fails_at_construction() -> None:
    with pytest.raises(KyvvuConfigError, match="task.idle"):
        Kyvvu(api_key="k", agent_id="ag-1", template=_BARE)


def test_none_is_accepted_and_means_no_template() -> None:
    assert _kv(template=None)._template is None


def test_start_task_refuses_on_a_none_template_and_leaves_no_task_behind() -> None:
    kv = _kv(template=None)
    with pytest.raises(KyvvuConfigError, match="template=None"):
        kv.start_task()
    assert kv._active_tasks == set()
    assert kv.current_task_id is None


def test_decorator_builds_from_its_arguments_with_none() -> None:
    kv = _kv(template=None)
    _current_task_id.set("t1")
    kv._active_tasks.add("t1")

    @kv.step(kind="step.resource", verb="GET")
    def fetch() -> str:
        return "ok"

    assert fetch() == "ok"
    recorded = kv._runner.record.call_args.args[0]
    assert (recorded.kind, recorded.verb, recorded.step_name) == (
        ActionKind.step_resource, Verb.GET, "fetch",
    )


def test_add_step_accepts_none() -> None:
    kv = _kv(template=None)
    kv.add_step("task.start", task_id="t1")
    kv.add_step("step.resource", step_name="x", verb="GET", task_id="t1")
    assert kv._runner.record.called
