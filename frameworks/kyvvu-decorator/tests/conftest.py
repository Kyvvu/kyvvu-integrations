"""Shared fixtures for Kyvvu decorator integration tests.

This module provides common test fixtures and utilities used across
all decorator integration test modules.
"""
import sys
from pathlib import Path

import pytest
from unittest.mock import Mock

from kyvvu._task_context import _active_tools, _current_task_id

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))


@pytest.fixture(autouse=True)
def _fresh_task_context():
    """Keep task state from leaking between tests in the same worker."""
    _current_task_id.set(None)
    _active_tools.set(())
    yield
    _current_task_id.set(None)
    _active_tools.set(())


@pytest.fixture
def mock_response():
    """Create a mock HTTP response object.

    Returns:
        Mock response with json() and raise_for_status() methods.
    """
    response = Mock()
    response.json.return_value = {"success": True}
    response.raise_for_status = Mock()
    response.status_code = 200
    return response


@pytest.fixture
def mock_session(mock_response):
    """Create a mock requests session.

    Returns:
        Mock session with post() method returning mock_response.
    """
    session = Mock()
    session.post.return_value = mock_response
    session.headers = {}
    return session


@pytest.fixture
def sample_agent_data():
    """Sample agent registration data.

    Returns:
        Dictionary with valid agent registration fields.
    """
    return {
        "agent_key": "test-agent",
        "name": "Test Agent",
        "purpose": "Testing purposes",
        "risk_classification": "LIMITED",
        "owner_id": "test@example.com"
    }


@pytest.fixture
def sample_log_payload():
    """Sample log payload structure.

    Returns:
        Dictionary with expected log endpoint payload structure.
    """
    return {
        "agent_id": "ag_test123",
        "task_id": "task_abc123",
        "seq": 1,
        "node_type": "START_NODE",
        "node_name": "start",
        "input_data": {},
        "output_data": {},
        "internal_data": {},
        "metadata": {},
        "timestamp": "2024-01-01T12:00:00Z"
    }


@pytest.fixture
def capture_post_payload():
    """Factory fixture to capture POST request payloads.

    Returns:
        Function that returns (captured_payloads_list, mock_response).
    """
    def _capture():
        captured = []
        response = Mock()
        response.json.return_value = {"log_id": "log_001"}
        response.raise_for_status = Mock()

        def capture_func(*args, **kwargs):
            captured.append(kwargs.get("json"))
            return response

        return captured, response, capture_func

    return _capture


@pytest.fixture
def env_with_api_key(monkeypatch):
    """Set KV_API_KEY environment variable.

    Args:
        monkeypatch: pytest monkeypatch fixture.
    """
    monkeypatch.setenv("KV_API_KEY", "test-env-key")
    monkeypatch.setenv("KV_API_URL", "http://localhost:8000")


@pytest.fixture
def clean_env(monkeypatch):
    """Remove all KV_* environment variables.

    Args:
        monkeypatch: pytest monkeypatch fixture.
    """
    monkeypatch.delenv("KV_API_KEY", raising=False)
    monkeypatch.delenv("KV_API_URL", raising=False)
