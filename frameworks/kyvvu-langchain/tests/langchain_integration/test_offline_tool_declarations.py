"""Offline tool declarations govern LangChain callbacks with the bundled baseline."""
from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError
from importlib.resources import files
from kyvvu_engine import load_manifest_policies
from kyvvu_langchain import KyvvuLangChainHandler
from kyvvu_engine import AgentProfile, KyvvuSettings, PlatformClient
from kyvvu_engine.io.platform import Registration
from kyvvu_engine.schemas import Action, EvalResult, PolicySourceKind


@pytest.fixture(autouse=True)
def _offline_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep these local policy tests independent of a developer's API credentials."""
    for name in ("KV_API_KEY", "KV_AGENT_KEY", "KV_POLICY_FILE", "KV_DECLARED_TOOLS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def clients() -> Any:
    """Stop local runners after each test so no background task reaches another test."""
    built: list[Kyvvu] = []
    yield built
    for client in built:
        if client._runner is not None:
            client._runner.stop()


def _assert_handler_allows_only(
    client: Kyvvu, *, allowed: str, blocked: str,
) -> None:
    handler = KyvvuLangChainHandler(client)
    root = uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)

    allowed_run = uuid4()
    handler.on_tool_start(
        {"name": allowed}, "query", run_id=allowed_run, parent_run_id=root,
    )
    handler.on_tool_end("found", run_id=allowed_run, parent_run_id=root)

    with pytest.raises(KyvvuBlockedError) as denied:
        handler.on_tool_start(
            {"name": blocked}, "query", run_id=uuid4(), parent_run_id=root,
        )
    assert "Tool calls must be in the declared allowlist" in [
        policy.name for policy in denied.value.result.policies if policy.violated
    ]
    assert client.runner.settings.policy_source_kind() is PolicySourceKind.local


def _registered(
    client: PlatformClient, profile: AgentProfile, *, risk_classification: str | None = None,
) -> Registration:
    return PlatformClient._registration(
        {"agent_id": "ag-1"}, client._caller_fields(profile, risk_classification), "platform",
    )


def test_constructor_policies_and_tools_govern_a_handler_without_an_api_key(
    clients: list[Kyvvu],
) -> None:
    """The bundled baseline allows a declared tool and blocks an undeclared one offline."""
    policies = load_manifest_policies(str(files("kyvvu_langchain") / "manifests" / "example.yaml"))
    client = Kyvvu(
        agent_id="offline-agent",
        policies=policies,
        declared_tools=["read_crm"],
        log_location="none",
    )
    clients.append(client)

    assert client._settings.api_key is None
    assert client._settings.policies == policies
    _assert_handler_allows_only(client, allowed="read_crm", blocked="read_payroll")


def test_constructor_preserves_a_caller_supplied_policy_set(
    clients: list[Kyvvu],
) -> None:
    """An inline set reaches settings instead of being replaced by the baseline."""
    policies = [{
        "name": "Require a step name",
        "enforcement_point": "step_execution",
        "rule_type": "field_not_empty",
        "params": {"field": "step_name"},
        "severity": "low",
        "enabled": True,
    }]
    client = Kyvvu(agent_id="offline-agent", policies=policies, log_location="none")
    clients.append(client)

    assert client._settings.policies == policies
    assert client.runner.settings.policies == policies
    assert client.runner.settings.policy_source_kind() is PolicySourceKind.local


def test_settings_tools_govern_a_handler_without_registration(
    clients: list[Kyvvu],
) -> None:
    """A prebuilt settings object can declare tools for a local policy source."""
    settings = KyvvuSettings(
        policies=load_manifest_policies(str(files("kyvvu_langchain") / "manifests" / "example.yaml")),
        declared_tools=["read_crm"],
        log_location=None,
        incident_location=None,
        sweep_enabled=False,
    )
    client = Kyvvu(settings=settings, agent_id="offline-agent")
    clients.append(client)

    _assert_handler_allows_only(client, allowed="read_crm", blocked="read_payroll")


def test_environment_tools_are_split_and_govern_a_handler(
    monkeypatch: pytest.MonkeyPatch, clients: list[Kyvvu],
) -> None:
    """KV_DECLARED_TOOLS accepts comma-separated names with surrounding spaces."""
    monkeypatch.setenv("KV_DECLARED_TOOLS", " read_crm, search_orders ")
    settings = KyvvuSettings(
        policies=load_manifest_policies(str(files("kyvvu_langchain") / "manifests" / "example.yaml")),
        log_location=None,
        incident_location=None,
        sweep_enabled=False,
    )
    client = Kyvvu(settings=settings, agent_id="offline-agent")
    clients.append(client)

    handler = KyvvuLangChainHandler(client)
    root = uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    for tool_name in ("read_crm", "search_orders"):
        tool_run = uuid4()
        handler.on_tool_start(
            {"name": tool_name}, "query", run_id=tool_run, parent_run_id=root,
        )
        handler.on_tool_end("found", run_id=tool_run, parent_run_id=root)

    with pytest.raises(KyvvuBlockedError) as denied:
        handler.on_tool_start(
            {"name": "read_payroll"}, "query", run_id=uuid4(), parent_run_id=root,
        )
    assert "Tool calls must be in the declared allowlist" in [
        policy.name for policy in denied.value.result.policies if policy.violated
    ]
    assert client.runner.settings.policy_source_kind() is PolicySourceKind.local


def test_environment_tools_govern_a_constructor_created_client(
    monkeypatch: pytest.MonkeyPatch, clients: list[Kyvvu],
) -> None:
    """Kyvvu() reads KV_DECLARED_TOOLS when it builds its own settings."""
    monkeypatch.setenv("KV_DECLARED_TOOLS", " read_crm ")
    client = Kyvvu(
        agent_id="offline-agent",
        policies=load_manifest_policies(str(files("kyvvu_langchain") / "manifests" / "example.yaml")),
        log_location="none",
    )
    clients.append(client)

    _assert_handler_allows_only(client, allowed="read_crm", blocked="read_payroll")


def test_constructor_tools_take_precedence_over_environment_tools(
    monkeypatch: pytest.MonkeyPatch, clients: list[Kyvvu],
) -> None:
    """The handler uses explicit constructor tools when the environment differs."""
    monkeypatch.setenv("KV_DECLARED_TOOLS", "read_payroll")
    client = Kyvvu(
        agent_id="offline-agent",
        policies=load_manifest_policies(str(files("kyvvu_langchain") / "manifests" / "example.yaml")),
        declared_tools=["read_crm"],
        log_location="none",
    )
    clients.append(client)

    _assert_handler_allows_only(client, allowed="read_crm", blocked="read_payroll")


def test_registration_tools_replace_constructor_tools(
    clients: list[Kyvvu],
) -> None:
    """An explicit registration declaration wins over the client's initial list."""
    client = Kyvvu(
        api_url="http://example.invalid",
        api_key="KvKey-test",
        agent_key="registered-agent",
        declared_tools=["read_crm"],
        log_location="none",
    )
    clients.append(client)
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    client._runner = runner

    with (
        patch.object(PlatformClient, "register_agent", _registered),
    ):
        client.register_agent(declared_tools=["search_orders"])

    handler = KyvvuLangChainHandler(client)
    root = uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    handler.on_tool_start(
        {"name": "search_orders"}, "query", run_id=uuid4(), parent_run_id=root,
    )
    context = runner.evaluate.call_args.args[1]
    assert context.agent_allowed_tools == ["search_orders"]


def test_registration_without_tools_preserves_constructor_tools(
    clients: list[Kyvvu],
) -> None:
    """Omitting registration tools leaves the constructor's declaration active."""
    client = Kyvvu(
        api_url="http://example.invalid",
        api_key="KvKey-test",
        agent_key="registered-agent",
        declared_tools=["read_crm"],
        log_location="none",
    )
    clients.append(client)
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    client._runner = runner

    with (
        patch.object(PlatformClient, "register_agent", _registered),
    ):
        client.register_agent()

    handler = KyvvuLangChainHandler(client)
    root = uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    handler.on_tool_start(
        {"name": "read_crm"}, "query", run_id=uuid4(), parent_run_id=root,
    )
    context = runner.evaluate.call_args.args[1]
    assert context.agent_allowed_tools == ["read_crm"]
