"""CrewAI: the listener's template governs its boundaries and is validated at
construction (#561, #560)."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuConfigError
from kyvvu_crewai import KyvvuCrewAIListener
from kyvvu.templates import load
from kyvvu_templates import BehaviorTemplate


def _kv() -> Kyvvu:
    kv = Kyvvu(api_key="k", agent_id="ag-1")
    kv._runner = MagicMock()
    return kv


def test_crewai_template_governs_task_boundary() -> None:
    data = dict(load("crewai")._data)
    rules = [dict(r) for r in data["rules"]]
    for rule in rules:
        if rule["id"] == "crew_kickoff_started":
            rule["behavior"] = {"kind": "task.start", "step_name": "crew-start"}
    kv = _kv()
    listener = KyvvuCrewAIListener(kv, template=BehaviorTemplate({**data, "rules": rules}))
    listener.emit_task_start({"event": "crew_kickoff_started", "name": "c"})
    recorded = [(c.args[0].kind.value, c.args[0].step_name) for c in kv._runner.record.call_args_list]
    assert ("task.start", "crew-start") in recorded


def test_crewai_incomplete_template_fails_at_construction() -> None:
    bare = BehaviorTemplate({"name": "bare", "version": "1.0", "rules": []})
    with pytest.raises(KyvvuConfigError, match="task.start"):
        KyvvuCrewAIListener(_kv(), template=bare)


def test_crewai_none_is_refused() -> None:
    with pytest.raises(KyvvuConfigError, match="template=None"):
        KyvvuCrewAIListener(_kv(), template=None)
