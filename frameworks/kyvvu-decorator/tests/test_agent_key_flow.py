"""Tests for agent_key flow and register_agent signature.

agent_key is a constructor parameter on Kyvvu. register_agent() takes
only registration metadata (name, purpose, owner_id, metadata).
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu
from tests.registration_adapter import registration_reply


def test_agent_key_on_constructor_register_no_agent_key():
    """agent_key on constructor + register_agent() with no agent_key works."""
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="my-bot")
    mock_runner = MagicMock()
    kv._runner = mock_runner

    with registration_reply({"agent_id": "ag-001", "agent_key": "my-bot"}):
        result = kv.register_agent(name="My Bot", purpose="Testing")

    assert kv.agent_id == "ag-001"
    assert result["agent_key"] == "my-bot"


def test_register_agent_with_agent_key_raises_type_error():
    """register_agent(agent_key="x") raises TypeError — intentional break."""
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="my-bot")
    kv._runner = MagicMock()

    with pytest.raises(TypeError, match="unexpected keyword argument"):
        kv.register_agent(agent_key="x")  # type: ignore[call-arg]


def test_register_agent_with_environment_raises_type_error():
    """register_agent(environment="production") raises TypeError."""
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="my-bot")
    kv._runner = MagicMock()

    with pytest.raises(TypeError, match="unexpected keyword argument"):
        kv.register_agent(environment="production")  # type: ignore[call-arg]


def test_register_agent_with_risk_classification_raises_type_error():
    """register_agent(risk_classification="high") raises TypeError."""
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="my-bot")
    kv._runner = MagicMock()

    with pytest.raises(TypeError, match="unexpected keyword argument"):
        kv.register_agent(risk_classification="high")  # type: ignore[call-arg]
