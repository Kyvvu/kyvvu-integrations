"""A custom template is checked against the four AAG 1.0 boundaries, frozen.

If the coverage check followed the engine's live ``TASK_BOUNDARY_KINDS``, a
later engine that adds a boundary kind would make every 1.0 custom template
fail construction. The check uses a literal copy of the four 1.0 kinds.
"""
from __future__ import annotations

from typing import NamedTuple

import pytest
import yaml

import kyvvu.core
from kyvvu import BehaviorTemplate, Kyvvu, KyvvuConfigError
from kyvvu.integrations import _base
from kyvvu.integrations._base import COVERED_BOUNDARY_KINDS
from tests.template_helpers import covering_yaml


def test_the_covered_boundaries_are_the_four_of_1_0() -> None:
    assert sorted(k.value for k in COVERED_BOUNDARY_KINDS) == [
        "task.end", "task.error", "task.idle", "task.start",
    ]


def test_a_new_engine_boundary_kind_does_not_break_a_1_0_template(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import kyvvu_engine

    class _Future(NamedTuple):
        value: str

    future = _Future("task.suspend")
    grown = frozenset({*kyvvu_engine.TASK_BOUNDARY_KINDS, future})
    monkeypatch.setattr(kyvvu_engine, "TASK_BOUNDARY_KINDS", grown)
    monkeypatch.setattr(kyvvu.core, "TASK_BOUNDARY_KINDS", grown)
    template = BehaviorTemplate(yaml.safe_load(covering_yaml("custom-1.0")))
    Kyvvu(agent_id="agent-1", template=template)


def test_a_template_missing_a_1_0_boundary_is_still_refused() -> None:
    data = yaml.safe_load(covering_yaml("short"))
    data["rules"] = [r for r in data["rules"] if r["match"]["kind"] != "task.idle"]
    with pytest.raises(KyvvuConfigError, match="task.idle"):
        Kyvvu(agent_id="agent-1", template=BehaviorTemplate(data))
    assert _base.COVERED_BOUNDARY_KINDS is COVERED_BOUNDARY_KINDS
