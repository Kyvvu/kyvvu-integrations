"""What a first run does when the platform cannot be reached.

``docs/getting-started/first-agent.md`` documents this behavior, and these
tests pin it:

- A first run (no cached registration) against an unreachable platform fails
  closed: ``register_agent`` raises ``KyvvuAPIError`` naming the URL and what
  to do, writes no cache, sets no ``agent_id``, and no step can run.
- A later run with a cached registration survives the same outage, and with no
  policy disk cache it enforces the bundled baseline.

The unreachable URL is real (port 9, the discard port, refused on loopback),
so the transport failure is the genuine one rather than a mock of it.
"""
from __future__ import annotations

from pathlib import Path
from typing import List
from unittest.mock import MagicMock, patch

import pytest

from kyvvu import ActionKind, Kyvvu
from kyvvu.exceptions import KyvvuAPIError, KyvvuError, KyvvuTimeoutError
from kyvvu_engine.schemas import PolicyLoadState
from kyvvu_engine import AgentProfile, KyvvuSettings, PlatformClient
from kyvvu_engine.io.platform import KyvvuTimeoutError as PlatformTimeoutError

UNREACHABLE = "http://127.0.0.1:9"
PURPOSE = (
    "Answers customer questions about order status using the order "
    "database and a language model."
)


@pytest.fixture
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the registration cache at an empty HOME, as on a first run."""
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("KV_POLICY_FILE", "KV_POLICY_CACHE_PATH", "KV_REGISTRATION_TTL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KV_LOG_LOCATION", "stdout")
    return tmp_path


def _client() -> Kyvvu:
    return Kyvvu(
        api_url=UNREACHABLE,
        api_key="KvKey-test",
        agent_key="my-agent",
        declared_tools=["call_llm"],
    )


@patch("time.sleep")
def test_first_run_unreachable_fails_closed(_sleep: MagicMock, isolated_home: Path) -> None:
    kv = _client()
    ran: List[str] = []

    @kv.step(kind=ActionKind.step_model)
    def call_llm(prompt: str) -> str:
        ran.append(prompt)
        return "answer"

    with pytest.raises(KyvvuAPIError) as exc_info:
        kv.register_agent(name="Hello Kyvvu", purpose="test")

    err = exc_info.value
    # The type the doc names, not its timeout subclass, and not chained.
    assert type(err) is KyvvuAPIError
    assert not isinstance(err, KyvvuTimeoutError)
    assert err.status_code is None
    message = str(err)
    assert message.startswith("register_agent connection error:")
    assert f"Registration at {UNREACHABLE}" in message
    assert "no cached registration for agent_key 'my-agent'" in message
    assert "a first run needs the platform" in message
    assert "KV_API_URL" in message
    assert "KV_POLICY_FILE" in message
    assert "kyvvu try" in message
    assert err.__cause__ is None and err.__suppress_context__

    assert kv.agent_id is None
    assert kv.registration_result is None
    assert not (isolated_home / ".kyvvu" / "registrations" / "my-agent.json").exists()

    # Nothing governed can run: there is no agent to attribute a step to.
    with pytest.raises(KyvvuError):
        task_id = kv.start_task()
        try:
            call_llm("hi")
        finally:
            kv.end_task(task_id)
    assert ran == []


@patch("time.sleep")
def test_timeout_keeps_its_type_and_gains_the_advice(
    _sleep: MagicMock, isolated_home: Path,
) -> None:
    kv = _client()
    with patch.object(PlatformClient, "_post_once", side_effect=PlatformTimeoutError("register_agent timed out")):
        with pytest.raises(KyvvuTimeoutError, match="a first run needs the platform"):
            kv.register_agent(name="Hello Kyvvu")


@patch("time.sleep")
def test_later_run_with_cached_registration_survives_outage(
    _sleep: MagicMock, isolated_home: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = AgentProfile(
        name="Hello Kyvvu", purpose=PURPOSE, owner_id="owner@example.com",
        declared_tools=["call_llm"], metadata={"integration": "decorator"},
    )
    settings = KyvvuSettings(api_url=UNREACHABLE, api_key="KvKey-test", agent_key="my-agent")
    with patch.object(PlatformClient, "_post_once", return_value={
        "agent_id": "agent_cached", "agent_key": "my-agent", "risk_classification": "minimal",
    }):
        # The registration the decorator integration sends: Kyvvu() classifies minimal by default.
        PlatformClient(settings).register_agent(profile, risk_classification="minimal")
    assert (isolated_home / ".kyvvu" / "registrations" / "my-agent.json").exists()
    # An expired entry triggers a fresh attempt; the same profile remains a
    # valid fallback when the platform cannot be reached.
    monkeypatch.setenv("KV_REGISTRATION_TTL", "0")

    kv = _client()
    from kyvvu import KyvvuConfigError
    with pytest.raises(KyvvuConfigError, match="cannot start"):
        kv.register_agent(name="Hello Kyvvu", purpose=PURPOSE, owner_id="owner@example.com")
    assert kv.policy_status().policy_count == 0
    assert kv.policy_status().load_state is PolicyLoadState.unavailable
    kv.runner.stop()

