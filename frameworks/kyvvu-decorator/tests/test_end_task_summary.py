"""The issue's offline reproduction through the decorator (#579)."""
from __future__ import annotations

import logging

import pytest
from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings

LOGGER = "kyvvu_engine.io.runner"
EXPECTED = "ended \u2014 4 steps (task.start\u00d71, step.model\u00d72, task.end\u00d71)"


def test_the_sdk_repro_two_decorated_steps_give_four(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Two @kv.step calls inside start_task/end_task, log_location=none."""
    caplog.set_level(logging.INFO, logger=LOGGER)
    kv = Kyvvu(
        agent_id="agent_x",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
    )

    @kv.step(kind="step.model")
    def f(x: int) -> int:
        return x

    task_id = kv.start_task()
    f(1)
    f(2)
    kv.end_task(task_id)
    assert any(EXPECTED in r.getMessage() for r in caplog.records if r.name == LOGGER)
