"""The CrewAI page's registration snippet survives the bundled baseline.

The page used to register with ``register_agent(name="Research Crew")`` and
nothing else. Every registered agent gets the bundled baseline, whose
allowlist policy fails closed on an empty ``declared_tools``, so the first
tool the crew called was blocked -- and the registration warned for the
missing purpose besides. This runs the published snippet, offline, against a
real scripted crew and the bundled baseline, and asserts neither happens.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from crewai import Agent, Crew, Task
from crewai.events.event_bus import crewai_event_bus
from crewai.tools import tool
from kyvvu import Kyvvu
from importlib.resources import files
from kyvvu_engine import load_manifest_policies
from kyvvu_engine import AgentProfile, KyvvuSettings, PlatformClient
from kyvvu_engine.io.platform import Registration

from test_real_crewai_trace import ScriptedLLM

_DOC = Path(__file__).resolve().parents[3] / "frameworks/kyvvu-crewai/docs/index.md"

# The page passes ``owner_id``, so no registration policy may warn,
# "Agent must have a designated owner" included.
_TOLERATED_REGISTRATION_WARNINGS: set[str] = set()


def _python_blocks(doc: Path) -> list[str]:
    """Return every fenced ``python`` block of *doc*, in order."""
    lines = doc.read_text(encoding="utf-8").splitlines()
    blocks: list[str] = []
    end = 0
    while "```python" in lines[end:]:
        start = lines.index("```python", end) + 1
        end = lines.index("```", start)
        blocks.append("\n".join(lines[start:end]) + "\n")
    return blocks


def _registration_block(doc: Path) -> str:
    """Return the first block that registers an agent: the platform snippet.

    The page defines ``crew`` in a block of its own before it, with a real
    model, which the test replaces with a scripted crew.
    """
    return next(block for block in _python_blocks(doc) if ".register_agent(" in block)


class _OfflineKyvvu(Kyvvu):
    """``Kyvvu`` as the snippet builds it, with the platform replaced.

    Registration answers with what it was sent, as the platform does, and the
    runner enforces the bundled baseline -- the set the platform applies to
    every registered agent -- without fetching anything.
    """

    def _policy_settings(self) -> KyvvuSettings:
        return dataclasses.replace(
            self._settings,
            api_url="",
            api_key=None,
            policies=load_manifest_policies(str(files("kyvvu_crewai") / "manifests" / "example.yaml")),
            log_location="none",
            incident_location="none",
            sweep_enabled=False,
        )

@pytest.fixture
def offline_kyvvu() -> Iterator[list[_OfflineKyvvu]]:
    """Make ``from kyvvu import Kyvvu`` in the snippet build an offline client."""
    built: list[_OfflineKyvvu] = []

    class Recording(_OfflineKyvvu):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            built.append(self)

    def answer(
        client: PlatformClient, profile: AgentProfile, *, risk_classification: str | None = None,
    ) -> Registration:
        sent = profile.model_dump()
        sent.update(agent_key=client.settings.agent_key, environment=client.settings.environment)
        built[-1].sent = sent
        response = {**sent, "agent_id": "doc-research-crew", "risk_classification": "minimal"}
        return PlatformClient._registration(
            response, client._caller_fields(profile, risk_classification), "platform",
        )

    with (
        patch("kyvvu.Kyvvu", Recording),
        patch.object(PlatformClient, "register_agent", answer),
        patch("urllib.request.urlopen", side_effect=AssertionError("network")),
    ):
        yield built
    for kv in built:
        if kv._runner is not None:
            kv._runner.stop()


@pytest.mark.parametrize("tool_name", ["search_web", "Search Web"])
def test_the_crewai_snippet_runs_its_tool_under_the_baseline(
    tool_name: str,
    offline_kyvvu: list[_OfflineKyvvu],
    listener_factory: Callable[[Kyvvu], Any],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The documented registration lets the crew's declared tool run.

    ``Search Web`` pins the page's claim that a tool is declared by its
    sanitized name.
    """
    monkeypatch.setenv("KV_API_KEY", "doc-test-credential")
    monkeypatch.setenv("KV_API_URL", "https://governance.example.com")
    monkeypatch.setenv("KV_AGENT_KEY", "connected-researcher")
    monkeypatch.setenv("KV_ENVIRONMENT", "development")
    searched: list[str] = []

    @tool(tool_name)
    def search_web(query: str) -> str:
        """Search the web."""
        searched.append(query)
        return "three sources found"

    llm = ScriptedLLM(
        model="scripted",
        responses=[
            "Thought: search\n"
            f"Action: {tool_name}\n"
            'Action Input: {"query": "AI governance"}',
            "Thought: finished\nFinal Answer: a briefing",
        ],
    )
    agent = Agent(
        role="Researcher",
        goal="Brief the reader",
        backstory="A scripted researcher",
        llm=llm,
        tools=[search_web],
        max_iter=3,
        verbose=False,
    )
    crew = Crew(
        agents=[agent],
        tasks=[
            Task(description="Research {topic}", expected_output="A briefing", agent=agent)
        ],
        verbose=False,
    )

    namespace: dict[str, Any] = {"__name__": "__doc_snippet__", "crew": crew}
    with patch("kyvvu_crewai.KyvvuCrewAIListener", listener_factory):
        exec(compile(_registration_block(_DOC), str(_DOC), "exec"), namespace)  # noqa: S102
    assert crewai_event_bus.flush(timeout=10)

    assert "Policy blocked" not in capsys.readouterr().out
    assert searched == ["AI governance"]
    (kv,) = offline_kyvvu
    result = kv.registration_result
    assert result is not None
    violated = {p.name for p in result.policies if p.violated}
    assert violated <= _TOLERATED_REGISTRATION_WARNINGS, violated
    assert kv._settings.api_key == "doc-test-credential"
    assert kv._settings.api_url == "https://governance.example.com"
    assert kv.sent["agent_key"] == "connected-researcher"
    assert kv.sent["environment"] == "development"
    assert kv.sent["owner_id"]


def test_the_offline_example_prints_what_the_page_shows(
    listener_factory: Callable[[Kyvvu], Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The page's offline script runs as written and its output block is true."""
    import warnings

    (script,) = [b for b in _python_blocks(_DOC) if b.startswith('"""Offline:')]
    page = _DOC.read_text(encoding="utf-8")

    namespace: dict[str, Any] = {"__name__": "__main__"}
    with (
        patch("kyvvu_crewai.KyvvuCrewAIListener", listener_factory),
        patch("urllib.request.urlopen", side_effect=AssertionError("network")),
        warnings.catch_warnings(record=True) as caught,
    ):
        warnings.simplefilter("always")
        exec(compile(script, "crew.py", "exec"), namespace)  # noqa: S102
    assert crewai_event_bus.flush(timeout=10)
    namespace["kv"].runner.stop()

    printed = capsys.readouterr().out
    assert printed == "Article 50 sets transparency obligations.\n"
    assert printed.strip() in page
    [warning] = [w for w in caught if "crew_output" in str(w.message)]
    assert warning.filename == "crew.py"
    assert f"UserWarning: {warning.message}" in page


def test_the_gate_example_prints_what_the_page_shows(
    listener_factory: Callable[[Kyvvu], Any],
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    """The page's gate script clears the Art. 50 warning, as its output block says."""
    import logging
    import re
    import warnings

    (script,) = [b for b in _python_blocks(_DOC) if b.startswith('"""Offline, with a disclosure gate')]
    page = _DOC.read_text(encoding="utf-8")

    # CrewAI reads a guardrail's source, so the script needs a real file.
    path = tmp_path / "crew_gate.py"
    path.write_text(script, encoding="utf-8")
    namespace: dict[str, Any] = {"__name__": "crew_gate"}
    with (
        patch("kyvvu_crewai.KyvvuCrewAIListener", listener_factory),
        patch("urllib.request.urlopen", side_effect=AssertionError("network")),
        warnings.catch_warnings(record=True) as caught,
        caplog.at_level(logging.INFO, logger="kyvvu_engine"),
    ):
        warnings.simplefilter("always")
        exec(compile(script, str(path), "exec"), namespace)  # noqa: S102
    assert crewai_event_bus.flush(timeout=10)
    namespace["kv"].runner.stop()

    printed = capsys.readouterr().out
    assert printed == (
        "Article 50 sets transparency obligations.\n\n"
        "(This answer was generated by an AI system.)\n"
    )
    assert printed.strip() in page
    assert not [w for w in caught if "Policy warning" in str(w.message)]
    logged = [r.getMessage() for r in caplog.records]
    assert not [m for m in logged if "policy violation" in m]
    [ended] = [m for m in logged if " ended — " in m]
    shown = re.sub(r"task \S+ ended", "task <task-id> ended", ended)
    assert f"kyvvu_engine.io.runner INFO {shown}" in page


def test_the_blocked_variant_prints_what_the_page_shows(
    listener_factory: Callable[[Kyvvu], Any],
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """"When a policy blocks a call" shows the offline script with no tools declared.

    The page says the block is reported once, without CrewAI's ERROR line and
    pairing warnings, so neither may appear in what the run prints or logs.
    """
    import logging
    import re

    (script,) = [b for b in _python_blocks(_DOC) if b.startswith('"""Offline:')]
    declared = '    declared_tools=["search_web"],\n'
    assert script.count(declared) == 1
    script = script.replace(declared, "    declared_tools=[],\n")
    page = _DOC.read_text(encoding="utf-8")

    namespace: dict[str, Any] = {"__name__": "__main__"}
    with (
        patch("kyvvu_crewai.KyvvuCrewAIListener", listener_factory),
        patch("urllib.request.urlopen", side_effect=AssertionError("network")),
        caplog.at_level(logging.INFO),
    ):
        exec(compile(script, "crew.py", "exec"), namespace)  # noqa: S102
    assert crewai_event_bus.flush(timeout=10)
    namespace["kv"].runner.stop()

    captured = capsys.readouterr()
    assert captured.out.startswith("Policy blocked: Step 'search_web' blocked")
    assert captured.out.strip() in page
    assert "Event pairing mismatch" not in captured.out + captured.err
    assert not [r for r in caplog.records if r.name.startswith("crewai") and r.levelno >= logging.ERROR]
    engine = [r.getMessage() for r in caplog.records if r.name == "kyvvu_engine.io.runner"]
    assert len(engine) == 3
    for message in engine:
        shown = re.sub(r"task[= ]\S{12}", lambda m: m.group(0)[:5] + "<task-id>", message)
        assert f"kyvvu_engine.io.runner INFO {shown}" in page
