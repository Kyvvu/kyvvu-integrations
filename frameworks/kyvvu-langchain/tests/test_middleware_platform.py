"""``KyvvuMiddleware()`` with an API key: it registers the agent and uses the platform's policies."""
from __future__ import annotations

import http.server
import json
import logging
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Self
from unittest.mock import patch

import pytest
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu.exceptions import KyvvuAPIError, KyvvuKeyRevokedError
from kyvvu_langchain.middleware import KyvvuMiddleware

AGENT_ID = "agent_fake_platform"
GO = {"messages": [("user", "go")]}
UNREACHABLE = "http://127.0.0.1:9"
NO_DELETE = {
    "name": "No delete", "rule_type": "not", "severity": "critical", "enforcement_point": "step_execution",
    "params": {"condition": {"rule_type": "current_is", "params": {"kind": "step.resource", "verb": "DELETE"}}},
}


class FakePlatform:
    """A local Kyvvu API: it registers agents, serves policies and receives logs."""

    def __init__(self, *policies: dict[str, Any], accepts_key: bool = True) -> None:
        self.policies = list(policies)
        self.accepts_key = accepts_key
        self.registrations: list[dict[str, Any]] = []
        self.policy_fetches = 0
        self.steps: list[dict[str, Any]] = []
        platform = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                platform.policy_fetches += 1
                self.reply(platform.policies, {"X-Kyvvu-Agent-Id": AGENT_ID})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path.endswith("/logs/batch"):
                    platform.steps += body["steps"]
                    self.reply({"steps_logged": len(body["steps"]), "hash_tail": body["steps"][-1].get("hash")}, 201)
                elif self.path.endswith("/incidents"):
                    self.reply({}, 201)
                else:
                    platform.registrations.append(body)
                    self.reply({"agent_id": AGENT_ID})

            def reply(self, body: object, headers_or_status: Any = None, status: int = 200) -> None:
                headers = headers_or_status if isinstance(headers_or_status, dict) else {}
                status = headers_or_status if isinstance(headers_or_status, int) else status
                if not platform.accepts_key:
                    body, status = {"detail": "Invalid API key"}, 401
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class ScriptedModel(GenericFakeChatModel):
    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedModel:
        return self


def deletes() -> ScriptedModel:
    call = {"name": "delete_customer", "args": {"customer_id": "c-1"}, "id": "call-0"}
    return ScriptedModel(messages=iter([AIMessage("", tool_calls=[call]), AIMessage("done")]))


@pytest.fixture
def deleted() -> list[str]:
    return []


@pytest.fixture
def delete_customer(deleted: list[str]) -> Any:
    @tool
    def delete_customer(customer_id: str) -> str:
        """Delete a customer."""
        deleted.append(customer_id)
        return "deleted"

    return delete_customer


@pytest.fixture
def connect(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """Set what ``kyvvu connect`` writes, with the caches of this test only."""
    built: list[Kyvvu] = []

    def configure(url: str) -> None:
        monkeypatch.setenv("KV_API_URL", url)
        monkeypatch.setenv("KV_API_KEY", "KvKey-test")
        monkeypatch.setenv("KV_AGENT_KEY", "connected-agent")

    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("KV_POLICY_FILE", "KV_DECLARED_TOOLS", "KV_REGISTRATION_TTL", "KV_TEMPLATE_LOCATION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KV_POLICY_CACHE_PATH", str(tmp_path / "policies.json"))
    monkeypatch.setenv("KV_LOG_LOCATION", "none")
    original = Kyvvu.__init__

    def remember(self: Kyvvu, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        built.append(self)

    monkeypatch.setattr(Kyvvu, "__init__", remember)
    yield configure
    for kv in built:
        if kv._runner is not None:
            kv.runner.stop()


def test_one_line_registers_the_agent_once_and_fetches_its_policies(connect, delete_customer, deleted):
    with FakePlatform() as platform:
        connect(platform.url)
        ours = KyvvuMiddleware()
        assert ours.kv.agent_id == AGENT_ID
        assert platform.policy_fetches == 1
        [registration] = platform.registrations
        assert registration["agent_key"] == "connected-agent"
        assert registration["metadata"] == {"integration": "langchain"}

        agent = create_agent(deletes(), [delete_customer], middleware=[ours])
        agent.invoke(GO)
        create_agent(deletes(), [delete_customer], middleware=[KyvvuMiddleware()]).invoke(GO)
        assert len(platform.registrations) == 1
    assert deleted == ["c-1", "c-1"]


def test_an_api_key_in_dotenv_registers_the_agent(tmp_path, delete_customer):
    script = (
        "from kyvvu_langchain.middleware import KyvvuMiddleware\n"
        "ours = KyvvuMiddleware()\n"
        "print(ours.kv.agent_id, ours.kv.runner.policy_status().policy_count)\n"
        "ours.kv.runner.stop()\n"
    )
    with FakePlatform(NO_DELETE) as platform:
        (tmp_path / ".env").write_text(
            f"KV_API_KEY=KvKey-test\nKV_API_URL={platform.url}\nKV_AGENT_KEY=dotenv-agent\n", encoding="utf-8",
        )
        env = {"HOME": str(tmp_path), "PATH": "", "KV_LOG_LOCATION": "none"}
        done = subprocess.run(  # noqa: S603 - this interpreter, with a fixed script
            [sys.executable, "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
        )
        assert done.returncode == 0, done.stderr
        assert done.stdout.splitlines()[-1].split() == [AGENT_ID, "1"]
        assert [body["agent_key"] for body in platform.registrations] == ["dotenv-agent"]


def test_with_a_key_the_example_manifest_is_never_loaded(connect, delete_customer, deleted, caplog):
    with FakePlatform() as platform:
        connect(platform.url)
        with caplog.at_level(logging.WARNING):
            ours = KyvvuMiddleware()
            # The example manifest blocks this call; the platform returned no policies.
            create_agent(deletes(), [delete_customer], middleware=[ours]).invoke(GO)
        assert ours.kv.runner.settings.policy_file == ""
        assert ours.kv.policy_status().policy_count == 0
    assert deleted == ["c-1"]
    assert not [record for record in caplog.records if "example" in record.getMessage()]


def test_a_platform_policy_blocks_a_tool_before_its_body_runs(connect, delete_customer, deleted):
    with FakePlatform(NO_DELETE) as platform:
        connect(platform.url)
        agent = create_agent(deletes(), [delete_customer], middleware=[KyvvuMiddleware()])
        with pytest.raises(KyvvuBlockedError) as blocked:
            agent.invoke(GO)
    assert deleted == []
    assert [p.name for p in blocked.value.result.policies if p.violated] == ["No delete"]


def test_the_agents_own_tools_are_declared_with_a_key(connect, delete_customer, deleted):
    allowlist = {
        "name": "Allowlist", "rule_type": "step_name_in_allowlist", "severity": "critical",
        "enforcement_point": "step_execution",
        "params": {"agent_field": "declared_tools", "target_kinds": ["step.resource"]},
    }
    with FakePlatform(allowlist) as platform:
        connect(platform.url)
        ours = KyvvuMiddleware()
        create_agent(deletes(), [delete_customer], middleware=[ours]).invoke(GO)
        assert "declared_tools" not in platform.registrations[0]
    assert ours.kv.declared_tools == ["delete_customer"]
    assert deleted == ["c-1"]


def test_an_invalid_key_raises_in_the_constructor(connect):
    with FakePlatform(accepts_key=False) as platform:
        connect(platform.url)
        with pytest.raises(KyvvuKeyRevokedError, match="rejected"):
            KyvvuMiddleware()


@patch("time.sleep")
def test_an_unreachable_platform_raises_in_the_constructor(_sleep, connect):
    connect(UNREACHABLE)
    with pytest.raises(KyvvuAPIError, match="no cached registration"):
        KyvvuMiddleware()


@patch("time.sleep")
def test_a_cached_registration_survives_an_unreachable_platform(_sleep, connect, monkeypatch, delete_customer, deleted):
    with FakePlatform(NO_DELETE) as platform:
        connect(platform.url)
        KyvvuMiddleware()
        url = platform.url
    monkeypatch.setenv("KV_REGISTRATION_TTL", "0s")
    ours = KyvvuMiddleware()

    assert ours.kv.agent_id == AGENT_ID
    with pytest.raises(KyvvuBlockedError):
        create_agent(deletes(), [delete_customer], middleware=[ours]).invoke(GO)
    assert deleted == [] and url == ours.kv.runner.settings.api_url


def test_a_supplied_client_is_never_registered(connect):
    with FakePlatform() as platform:
        connect(platform.url)
        kv = Kyvvu(agent_id="mine", framework="langchain")
        KyvvuMiddleware(kv)
        assert platform.registrations == []
    assert kv.agent_id == "mine"
