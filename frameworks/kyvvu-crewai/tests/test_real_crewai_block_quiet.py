"""A blocked call ends a governed kickoff without CrewAI's ERROR noise (#815).

When a policy blocked a tool, ``listener.kickoff()`` raised the documented
``KyvvuBlockedError``, but CrewAI first logged
``crewai.flow.runtime ERROR Error executing listener call_llm_and_parse: ...``
and printed two ``[CrewAIEventsBus] Warning: Event pairing mismatch`` lines.
Both repeat a block the caller already has. These tests pin that a block is
quiet, and that a failure which is NOT a block keeps both, so the quieting
cannot hide an unrelated error.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import pytest
from crewai.events import event_context
from crewai.events.event_bus import crewai_event_bus
from crewai.hooks import HookAborted
from crewai.tools import tool
from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_engine import KyvvuSettings

from kyvvu_crewai.crewai import _CrewScope, _QuietUnwindConfig
from test_real_crewai_trace import ScriptedLLM, _crew

_CREWAI_ERROR = "Error executing listener"
_PAIRING = "Event pairing mismatch"

_BLOCK_RESOURCE_WRITES = {
    "name": "Block resource writes",
    "enforcement_point": "step_execution",
    "rule_type": "not",
    "params": {
        "condition": {
            "rule_type": "current_is",
            "params": {"kind": "step.resource", "verb": "POST"},
        }
    },
    "severity": "critical",
    "enabled": True,
}


def _tool_crew() -> tuple[Any, list[str]]:
    executed: list[str] = []

    @tool("delete_record")
    def delete_record(record: str) -> str:
        """Delete a record."""
        executed.append(record)
        return "deleted"

    llm = ScriptedLLM(
        model="scripted",
        responses=[
            "Thought: delete it\n"
            "Action: delete_record\n"
            'Action Input: {"record": "important"}',
            "Thought: finished\nFinal Answer: deleted",
        ],
    )
    return _crew(llm, [delete_record]), executed


def _kv(agent_id: str, policies: list[dict[str, Any]]) -> Kyvvu:
    return Kyvvu(
        agent_id=agent_id,
        settings=KyvvuSettings(
            policies=policies,
            log_location="none",
            incident_location="none",
            sweep_enabled=False,
        ),
    )


def _crewai_errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.name.startswith("crewai") and r.levelno >= logging.ERROR
    ]


def test_a_blocked_tool_raises_without_crewai_error_or_pairing_warnings(
    listener_factory: Callable[[Kyvvu], Any],
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    crew, executed = _tool_crew()
    listener = listener_factory(_kv("crew-quiet-block-agent", [_BLOCK_RESOURCE_WRITES]))

    with caplog.at_level(logging.INFO), pytest.raises(KyvvuBlockedError) as raised:
        listener.kickoff(crew, inputs={"record": "important"})
    assert crewai_event_bus.flush(timeout=10)

    assert executed == []
    assert "Block resource writes" in str(raised.value)
    assert _crewai_errors(caplog) == []
    captured = capsys.readouterr()
    assert _PAIRING not in captured.out + captured.err
    # The block itself is still reported, by the engine.
    assert any(
        "policy violation" in r.getMessage() and "action=block" in r.getMessage()
        for r in caplog.records
    )


def test_a_failure_that_is_not_a_block_keeps_crewai_error_and_warnings(
    listener_factory: Callable[[Kyvvu], Any],
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive control: the quieting is keyed to a block, not to the kickoff."""
    crew, executed = _tool_crew()
    listener = listener_factory(_kv("crew-loud-failure-agent", []))

    def broken_emit_step(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("recording failed")

    original = listener.emit_step

    def emit_step(context: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        if context.get("event") == "tool_usage_started":
            broken_emit_step()
        return original(context, *args, **kwargs)

    monkeypatch.setattr(listener, "emit_step", emit_step)

    with caplog.at_level(logging.INFO), pytest.raises(HookAborted, match="recording failed"):
        listener.kickoff(crew, inputs={"record": "important"})
    assert crewai_event_bus.flush(timeout=10)

    assert executed == []
    assert any("recording failed" in m and _CREWAI_ERROR in m for m in _crewai_errors(caplog))
    captured = capsys.readouterr()
    assert _PAIRING in captured.out + captured.err


@pytest.mark.parametrize("setting", list(event_context.MismatchBehavior))
def test_the_wrapped_config_changes_only_warn_and_only_after_a_block(
    setting: Any,
) -> None:
    """A caller's own ``RAISE`` or ``SILENT`` is never overridden."""
    base = event_context.EventContextConfig(
        max_stack_depth=7, mismatch_behavior=setting, empty_pop_behavior=setting
    )
    scope = _CrewScope()
    config = _QuietUnwindConfig(base, scope)

    assert config.max_stack_depth == 7
    assert config.mismatch_behavior == setting
    assert config.empty_pop_behavior == setting

    scope.blocked_exception = KyvvuBlockedError.__new__(KyvvuBlockedError)
    quiet = (
        event_context.MismatchBehavior.SILENT
        if setting == event_context.MismatchBehavior.WARN
        else setting
    )
    assert config.mismatch_behavior == quiet
    assert config.empty_pop_behavior == quiet


def test_kickoff_restores_the_callers_event_context_config(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    crew, _ = _tool_crew()
    listener = listener_factory(_kv("crew-config-restore-agent", [_BLOCK_RESOURCE_WRITES]))
    before = event_context._event_context_config.get()

    with pytest.raises(KyvvuBlockedError):
        listener.kickoff(crew, inputs={"record": "important"})
    assert crewai_event_bus.flush(timeout=10)

    assert event_context._event_context_config.get() is before
