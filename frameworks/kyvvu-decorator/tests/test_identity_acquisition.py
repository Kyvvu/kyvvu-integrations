"""Tests for identity acquisition paths on Kyvvu.

Two mutually exclusive paths:
1. Constructor path: Kyvvu(agent_id="ag_abc123")
2. Registration path: kv.register_agent(name="My Bot")

Using both on the same instance is an error. Using neither before
a @kv.step call is an error.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu._task_context import _current_task_id
from kyvvu.schemas import Action, ActionKind, EvalResult
from tests.registration_adapter import registration_reply


@pytest.fixture(autouse=True)
def clear_task_context():
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


class TestConstructorPath:
    """agent_id supplied at construction time."""

    def test_agent_id_set_from_constructor(self):
        kv = Kyvvu(api_key="KvKey-test", agent_key="my-bot", agent_id="ag_abc123")
        assert kv.agent_id == "ag_abc123"

    def test_no_http_call_during_construction(self):
        with patch("urllib.request.urlopen") as mock_open:
            Kyvvu(api_key="KvKey-test", agent_key="my-bot", agent_id="ag_abc123")
            mock_open.assert_not_called()

    def test_step_uses_constructor_agent_id(self):
        kv = Kyvvu(
            api_url="http://test", api_key="KvKey-test",
            agent_key="my-bot", agent_id="ag_abc123",
        )
        mock_runner = MagicMock()
        mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
        kv._runner = mock_runner
        kv.begin_task()

        @kv.step(ActionKind.step_model)
        def chat():
            return "ok"

        chat()
        intended = kv.runner.evaluate.call_args[0][0]
        assert intended.agent_id == "ag_abc123"


class TestRegisterAgentPath:
    """agent_id acquired via register_agent()."""

    def test_agent_id_from_registration(self):
        kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="my-bot")
        mock_runner = MagicMock()
        kv._runner = mock_runner

        with registration_reply({"agent_id": "ag_platform_001", "agent_key": "my-bot"}):
            result = kv.register_agent(name="My Bot")

        assert kv.agent_id == "ag_platform_001"
        assert result["agent_id"] == "ag_platform_001"


class TestNeitherPath:
    """No agent_id and no register_agent() call."""

    def test_start_task_without_agent_id_raises(self):
        kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="my-bot")
        mock_runner = MagicMock()
        mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
        kv._runner = mock_runner

        with pytest.raises(KyvvuConfigError, match="no agent_id"):
            kv.start_task()

    def test_step_without_agent_id_raises(self):
        kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="my-bot")
        mock_runner = MagicMock()
        mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
        kv._runner = mock_runner
        # Manually set task context to bypass start_task agent_id check
        _current_task_id.set("fake-task")

        @kv.step(ActionKind.step_model)
        def chat():
            return "ok"

        with pytest.raises(KyvvuConfigError, match="no agent_id"):
            chat()


class TestBothPaths:
    """agent_id from constructor + register_agent() call."""

    def test_register_after_constructor_agent_id_raises(self):
        kv = Kyvvu(
            api_url="http://test", api_key="KvKey-test",
            agent_key="my-bot", agent_id="ag_abc123",
        )
        mock_runner = MagicMock()
        kv._runner = mock_runner

        with pytest.raises(KyvvuConfigError, match="agent_id was passed to Kyvvu"):
            kv.register_agent(name="My Bot")
