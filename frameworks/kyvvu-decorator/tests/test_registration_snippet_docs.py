# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Published registration snippets survive the bundled baseline.

Every agent registered on the platform gets the bundled baseline, and its
allowlist policy fails closed: with ``declared_tools`` empty, every
``step.resource``, ``step.exec`` and ``step.credential`` is blocked with
"Tool calls must be in the declared allowlist". The decorator and
``add_step`` pages registered without the list, so a reader who copied them
had the first tool step blocked; the decorator's custom-template snippet also
never registered, so its ``start_task()`` raised ``no agent_id``.

These tests execute the snippets as published, offline: ``register_agent``
is answered with what it sent (as the platform does), and the runner enforces
``load_example_policies()`` instead of fetching. A second test reads every
``register_agent(...)`` call in the docs and the READMEs, including ones that
cannot be executed here (they need a LangChain agent or a crew), and requires
a tool allowlist and a purpose the baseline accepts. The CrewAI page is
executed in ``kyvvu-crewai/tests``, where CrewAI is installed.
"""

from __future__ import annotations

import ast
import dataclasses
import os
import re
from importlib.resources import files
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple
from unittest import mock

import pytest
from kyvvu_engine import AgentProfile, PlatformClient
from kyvvu_engine.io.platform import Registration
from kyvvu_engine.io.settings import KyvvuSettings

import kyvvu
from tests.example_policies import load_example_policies

_REPO_ROOT = Path(__file__).resolve().parents[3]

# Medium severity: a registration warning, not a block. The decorator and
# add_step pages do not pass ``owner_id`` (first-agent.md shows that incident
# on purpose); the LangChain and CrewAI platform snippets do.
_TOLERATED_REGISTRATION_WARNINGS = {"Agent must have a designated owner"}


def _baseline_param(name: str, key: str) -> Any:
    """Return ``params[key]`` of the baseline policy called *name*."""
    for policy in load_example_policies():
        if policy["name"] == name:
            return policy["params"][key]
    raise AssertionError(f"no baseline policy named {name!r}")


def _python_block_after(doc: Path, heading: str, index: int = 0) -> str:
    """Return the *index*-th ``python`` block after the line *heading*."""
    lines = doc.read_text(encoding="utf-8").splitlines()
    position = lines.index(heading)
    blocks: List[str] = []
    while len(blocks) <= index:
        start = lines.index("```python", position) + 1
        end = lines.index("```", start)
        blocks.append("\n".join(lines[start:end]) + "\n")
        position = end + 1
    return blocks[index]


class _OfflineKyvvu(kyvvu.Kyvvu):
    """``Kyvvu`` as the snippets build it, with the platform replaced."""

    def _policy_settings(self) -> KyvvuSettings:
        return dataclasses.replace(
            self._settings,
            api_url="",
            api_key=None,
            policies=load_example_policies(),
            log_location="none",
            incident_location="none",
            sweep_enabled=False,
        )

@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> Iterator[List[_OfflineKyvvu]]:
    """Make ``from kyvvu import Kyvvu`` in a snippet build an offline client."""
    monkeypatch.setenv("KV_API_KEY", "doc-test-credential")
    monkeypatch.setenv("KV_API_URL", "https://governance.example.com")
    monkeypatch.setenv("KV_AGENT_KEY", "connected-agent")
    monkeypatch.setenv("KV_ENVIRONMENT", "development")
    clients: List[_OfflineKyvvu] = []

    class Recording(_OfflineKyvvu):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            clients.append(self)

    monkeypatch.setattr(kyvvu, "Kyvvu", Recording)
    def answer(
        client: PlatformClient, profile: AgentProfile, *, risk_classification: str | None = None,
    ) -> Registration:
        response = {
            **profile.model_dump(), "agent_id": "doc-agent",
            "agent_key": client.settings.agent_key, "risk_classification": "minimal",
        }
        return PlatformClient._registration(
            response, client._caller_fields(profile, risk_classification), "platform",
        )

    monkeypatch.setattr(PlatformClient, "register_agent", answer)

    def no_network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a documentation snippet reached the network")

    monkeypatch.setattr("urllib.request.urlopen", no_network)
    yield clients
    for kv in clients:
        if kv._runner is not None:
            kv._runner.stop()


def _run(source: str, label: str, namespace: Dict[str, Any]) -> None:
    exec(compile(source, label, "exec"), namespace)  # noqa: S102 - our own docs


def _assert_registration_clean(kv: kyvvu.Kyvvu) -> None:
    assert kv._settings.api_key == "doc-test-credential"
    assert kv._settings.api_url == "https://governance.example.com"
    assert kv._settings.agent_key == "connected-agent"
    assert kv._settings.environment == "development"
    result = kv.registration_result
    assert result is not None
    violated = {p.name for p in result.policies if p.violated}
    assert violated <= _TOLERATED_REGISTRATION_WARNINGS, violated


def test_decorator_basic_usage_runs_its_tool_step(built: List[_OfflineKyvvu]) -> None:
    doc = _REPO_ROOT / "frameworks/kyvvu-decorator/docs/index.md"
    namespace: Dict[str, Any] = {
        "__name__": "__doc_snippet__",
        "llm": mock.Mock(complete=lambda prompt: "Hi there"),
        "db": mock.Mock(get_ticket=lambda ticket_id: {"id": ticket_id}),
    }
    _run(_python_block_after(doc, "## Basic usage"), "decorator.md#basic", namespace)
    _run(_python_block_after(doc, "## Basic usage", 1), "decorator.md#task", namespace)

    (kv,) = built
    _assert_registration_clean(kv)
    task_id = kv.start_task()
    try:
        assert namespace["read_ticket"]("T-1") == {"id": "T-1"}
        assert namespace["chat"]("Hello") == "Hi there"
    finally:
        kv.end_task(task_id)


def test_decorator_basic_usage_offline_enforces_declared_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """The marked sample needs no key and enforces the real example manifest."""
    for name in os.environ:
        if name.startswith("KV_"):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)  # No project .env can supply a credential.
    monkeypatch.setenv("KV_LOG_LOCATION", "none")
    monkeypatch.setenv("KV_INCIDENT_LOCATION", "none")

    def no_network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the offline documentation sample reached the network")

    monkeypatch.setattr("socket.socket.connect", no_network)
    monkeypatch.setattr("urllib.request.urlopen", no_network)
    db = mock.Mock(get_ticket=lambda ticket_id: {"id": ticket_id})
    namespace: Dict[str, Any] = {
        "__name__": "__doc_snippet__",
        "llm": mock.Mock(complete=lambda prompt: "Hi there"),
        "db": db,
    }
    doc = _REPO_ROOT / "frameworks/kyvvu-decorator/docs/index.md"
    _run(_python_block_after(doc, "<!-- sample: decorator/basic -->"), "decorator/basic", namespace)
    kv = namespace["kv"]
    try:
        assert kv.registration_result is None
        assert kv.declared_tools == ["read_ticket"]
        _run(_python_block_after(doc, "<!-- sample: decorator/task -->"), "decorator/task", namespace)

        @kv.step(kyvvu.ActionKind.step_resource, kyvvu.Verb.GET)
        def read_payroll() -> None:
            db.get_payroll()

        kv.start_task()
        assert namespace["read_ticket"]("T-1") == {"id": "T-1"}
        with pytest.raises(kyvvu.KyvvuBlockedError, match="Tool calls must be in the declared allowlist") as blocked:
            read_payroll()
        db.get_payroll.assert_not_called()
        kv.error_task(error=blocked.value)
    finally:
        kv.runner.stop()


def test_decorator_custom_template_snippet_can_start_a_task(
    built: List[_OfflineKyvvu],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Use the integration-owned template resource without installing the CLI."""
    template = files("kyvvu") / "templates" / "decorator.template.yaml"
    (tmp_path / "my_template.yaml").write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    doc = _REPO_ROOT / "frameworks/kyvvu-decorator/docs/index.md"
    namespace: Dict[str, Any] = {"__name__": "__doc_snippet__"}
    _run(
        _python_block_after(doc, "To use a custom template:"),
        "decorator.md#custom-template",
        namespace,
    )

    (kv,) = built
    _assert_registration_clean(kv)
    task_id = kv.start_task()
    kv.end_task(task_id)




# ---------------------------------------------------------------------------
# Every published register_agent() call, read rather than run
# ---------------------------------------------------------------------------


def _published_pages() -> List[Path]:
    pages = sorted(_REPO_ROOT.glob("frameworks/*/docs/*.md"))
    pages += sorted(_REPO_ROOT.glob("harnesses/*/docs/*.md"))
    pages += sorted(_REPO_ROOT.glob("*/*/README.md"))
    return pages


_FENCE_RE = re.compile(r"^```python\n(.*?)^```", re.MULTILINE | re.DOTALL)


def _register_calls() -> List[Tuple[str, ast.Call]]:
    """Return ``(page:line, call)`` for every ``.register_agent(...)`` shown."""
    calls: List[Tuple[str, ast.Call]] = []
    for page in _published_pages():
        text = page.read_text(encoding="utf-8")
        for match in _FENCE_RE.finditer(text):
            first_line = text.count("\n", 0, match.start(1))
            try:
                tree = ast.parse(match.group(1))
            except SyntaxError:
                continue  # an elided fragment ("...") is not a call to check
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "register_agent"
                ):
                    where = f"{page.relative_to(_REPO_ROOT)}:{first_line + node.lineno}"
                    calls.append((where, node))
    return calls


def _keyword(call: ast.Call, name: str) -> Optional[ast.expr]:
    return next((k.value for k in call.keywords if k.arg == name), None)


def test_the_published_register_calls_are_found() -> None:
    """The scan below is not vacuous: it sees the documented integration pages."""
    pages = {where.rsplit(":", 1)[0] for where, _ in _register_calls()}
    assert {
        "frameworks/kyvvu-decorator/docs/index.md",
        "frameworks/kyvvu-crewai/docs/index.md",
        "frameworks/kyvvu-langchain/docs/index.md",
    } <= pages


@pytest.mark.parametrize(
    "where,call",
    _register_calls(),
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_every_published_registration_declares_tools_and_a_purpose(
    where: str, call: ast.Call
) -> None:
    """No published registration the baseline would warn on or block tools of.

    ``docs/`` and the package READMEs (the PyPI pages). The ``examples/``
    READMEs mirror their agents' code and are not scanned.
    """
    tools = _keyword(call, "declared_tools")
    assert isinstance(tools, ast.List) and tools.elts, (
        f"{where}: register_agent() without a non-empty declared_tools; "
        "the bundled baseline blocks every tool call not on that list"
    )
    purpose = _keyword(call, "purpose")
    minimum = _baseline_param("Agent must declare a substantive purpose", "pattern")
    assert isinstance(purpose, ast.Constant) and isinstance(purpose.value, str), (
        f"{where}: register_agent() without a literal purpose"
    )
    assert re.match(minimum, purpose.value), (
        f"{where}: purpose {purpose.value!r} fails the baseline's {minimum!r}"
    )


_FRAMEWORK_PAGES = ("frameworks/kyvvu-langchain/docs/index.md", "frameworks/kyvvu-crewai/docs/index.md")


@pytest.mark.parametrize("page", _FRAMEWORK_PAGES)
def test_the_framework_platform_snippets_name_an_owner(page: str) -> None:
    """The LangChain and CrewAI platform snippets pass ``owner_id``.

    Without it every first run warned "Agent must have a designated owner" and
    opened an incident, which those pages never mentioned. Neither snippet
    can run in the decorator integration's environment (they need LangChain or CrewAI), so the
    call is read; ``kyvvu-crewai/tests`` also runs the CrewAI one.
    """
    calls = [call for where, call in _register_calls() if where.startswith(page + ":")]
    assert calls, f"{page}: no register_agent() call found"
    for call in calls:
        owner = _keyword(call, "owner_id")
        assert isinstance(owner, ast.Constant) and isinstance(owner.value, str), (
            f"{page}: register_agent() without a literal owner_id"
        )
        assert owner.value.strip()
    prose = " ".join((_REPO_ROOT / page).read_text(encoding="utf-8").split())
    assert "Agent must have a designated owner" in prose
