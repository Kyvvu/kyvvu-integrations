"""Shared fixtures for LangChain handler tests."""
from __future__ import annotations

from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest

from kyvvu._task_context import _current_task_id


@pytest.fixture(autouse=True)
def _clear_task_context():
    """Reset the task context var before and after every test."""
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


@pytest.fixture
def handler():
    """Return a KyvvuLangChainHandler wired to a mock runner."""
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler
    from kyvvu_engine.schemas import Action, EvalResult

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="lc-agent", agent_id="agent-001",
        risk_classification="high",
        read_only_tools=["get_invoice"],  # type: ignore[call-arg]
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    return KyvvuLangChainHandler(kv)


def run_id() -> UUID:
    return uuid4()
