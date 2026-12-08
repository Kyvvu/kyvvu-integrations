"""The decorator integration evaluates registration using the platform's accepted agent profile."""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from kyvvu import Action, ActionKind, Kyvvu
from tests.example_policies import load_example_policies
from kyvvu_engine import AgentProfile, KyvvuSettings, PlatformClient
from kyvvu_engine.io.platform import Registration


_NAME = "Customer order research and support assistant"
_PURPOSE = "Research orders and explain their status to support staff"
_OWNER = "platform-owner@example.com"
_AGENT_ID = "agent_order_research"


class _Platform:
    """Answer registrations with a platform-assigned owner and record requests."""

    def __init__(self) -> None:
        self.api_version = "1.0.0"
        self.requests: list[dict[str, Any]] = []
        platform = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                body = json.dumps(load_example_policies()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802 - http.server's handler API
                length = int(self.headers.get("Content-Length", "0"))
                platform.requests.append({
                    "path": self.path,
                    "body": json.loads(self.rfile.read(length)),
                })
                body = json.dumps({
                    "agent_id": _AGENT_ID,
                    "agent_key": "order-research",
                    "owner_id": _OWNER,
                    "risk_classification": "minimal",
                    "declared_tools": ["lookup_order"],
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("X-Kyvvu-API-Version", platform.api_version)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


@pytest.fixture
def platform(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[_Platform]:
    monkeypatch.setenv("HOME", str(tmp_path))
    server = _Platform()
    yield server
    server.close()


@pytest.fixture
def client_for() -> Iterator[Callable[[str], Kyvvu]]:
    clients: list[Kyvvu] = []

    def create(url: str) -> Kyvvu:
        settings = KyvvuSettings(
            api_url=url,
            api_key="KvKey-registration-test",
            agent_key="order-research",
            policies=load_example_policies(),
            explicit_fields=frozenset({"policies"}),
            log_location="none",
            incident_location="none",
            sweep_enabled=False,
        )
        client = Kyvvu(settings=settings)
        clients.append(client)
        return client

    yield create
    for client in clients:
        if client._runner is not None:
            client._runner.stop()


def _register(client: Kyvvu, *, owner_id: str | None = None) -> None:
    client.register_agent(
        name=_NAME,
        purpose=_PURPOSE,
        owner_id=owner_id,
        declared_tools=["lookup_order"],
        store_metadata=True,
    )


def _assert_owner_policy_passed(client: Kyvvu) -> None:
    assert client.agent_id == _AGENT_ID
    result = client.registration_result
    assert result is not None
    owner_results = [
        policy for policy in result.policies
        if policy.name == "Agent must have a designated owner"
    ]
    assert len(owner_results) == 1
    assert owner_results[0].violated is False
    assert [policy.name for policy in result.policies if policy.violated] == []
    assert result.action is Action.allow


def test_registration_accepts_owner_supplied_by_platform(
    platform: _Platform, client_for: Callable[[str], Kyvvu],
) -> None:
    client = client_for(platform.url)

    with patch.object(
        client.runner, "evaluate_registration", wraps=client.runner.evaluate_registration,
    ) as evaluation:
        _register(client)

    assert len(platform.requests) == 1
    assert platform.requests[0]["path"] == "/api/v1/agents"
    assert platform.requests[0]["body"].get("owner_id") is None
    evaluation.assert_called_once()
    assert evaluation.call_args.args[0]["owner_id"] == _OWNER
    _assert_owner_policy_passed(client)


def test_cached_registration_accepts_owner_supplied_by_platform(
    platform: _Platform, client_for: Callable[[str], Kyvvu],
) -> None:
    _register(client_for(platform.url))
    cached_client = client_for(platform.url)

    with patch.object(
        cached_client.runner, "evaluate_registration", wraps=cached_client.runner.evaluate_registration,
    ) as evaluation:
        _register(cached_client)

    assert len(platform.requests) == 1
    evaluation.assert_called_once()
    assert evaluation.call_args.args[0]["owner_id"] == _OWNER
    _assert_owner_policy_passed(cached_client)


def test_registration_evaluates_the_platform_client_registration(
    platform: _Platform, client_for: Callable[[str], Kyvvu],
) -> None:
    client = client_for(platform.url)
    original_register = PlatformClient.register_agent
    registrations: list[tuple[AgentProfile, Registration]] = []

    def record_registration(
        platform_client: PlatformClient, profile: AgentProfile, *, risk_classification: str | None = None,
    ) -> Registration:
        registration = original_register(
            platform_client, profile, risk_classification=risk_classification,
        )
        registrations.append((profile, registration))
        return registration

    with (
        patch.object(PlatformClient, "register_agent", record_registration),
        patch.object(
            client.runner, "evaluate_registration", wraps=client.runner.evaluate_registration,
        ) as evaluation,
    ):
        _register(client)

    assert client.declared_tools == ["lookup_order"]
    with patch.object(client.runner, "record", wraps=client.runner.record) as recorded:
        task_id = client.start_task("registration-followup")
        try:
            start = recorded.call_args.args[0]
            assert start.kind is ActionKind.task_start
            assert start.properties["agent"]["purpose"] == _PURPOSE
            assert client.make_eval_context(_AGENT_ID, task_id).agent_allowed_tools == ["lookup_order"]
        finally:
            client.end_task(task_id)

    assert len(registrations) == 1
    profile, registration = registrations[0]
    assert profile.name == _NAME
    assert profile.purpose == _PURPOSE
    assert profile.owner_id is None
    assert profile.declared_tools == ["lookup_order"]
    assert registration.agent_id == _AGENT_ID
    assert registration.evaluation_data["owner_id"] == _OWNER
    evaluation.assert_called_once()
    assert evaluation.call_args.args[0] == registration.evaluation_data
    _assert_owner_policy_passed(client)


def test_registration_succeeds_with_older_api_version_header(
    platform: _Platform, client_for: Callable[[str], Kyvvu],
) -> None:
    platform.api_version = "0.1.0"
    client = client_for(platform.url)

    _register(client, owner_id=_OWNER)

    assert len(platform.requests) == 1
    _assert_owner_policy_passed(client)
