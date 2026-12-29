"""Keep CrewAI tests offline and expose the repository's shared AAG checker."""

import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import pytest
from kyvvu import Kyvvu


@pytest.fixture(autouse=True)
def isolate_kickoff_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep simultaneous CrewAI runs from updating the same task-output database."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))


@pytest.fixture
def listener_factory(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Callable[..., Any]]:
    """Remove only the handlers and hooks installed by this test's listener."""
    from crewai.events.event_bus import crewai_event_bus
    from crewai.hooks import (
        get_after_llm_call_hooks,
        get_after_tool_call_hooks,
        get_before_llm_call_hooks,
        get_before_tool_call_hooks,
        unregister_after_llm_call_hook,
        unregister_after_tool_call_hook,
        unregister_before_llm_call_hook,
        unregister_before_tool_call_hook,
    )
    from kyvvu_crewai import KyvvuCrewAIListener

    registrations: list[tuple[type, Callable[..., Any]]] = []
    original_on = crewai_event_bus.on
    hooks = [
        (get_before_tool_call_hooks, unregister_before_tool_call_hook),
        (get_after_tool_call_hooks, unregister_after_tool_call_hook),
        (get_before_llm_call_hooks, unregister_before_llm_call_hook),
        (get_after_llm_call_hooks, unregister_after_llm_call_hook),
    ]
    original_hooks = [set(get_hooks()) for get_hooks, _ in hooks]

    def tracking_on(event_type: type, *args: Any, **kwargs: Any) -> Callable[..., Any]:
        decorate = original_on(event_type, *args, **kwargs)

        def register(handler: Callable[..., Any]) -> Callable[..., Any]:
            registrations.append((event_type, handler))
            return decorate(handler)

        return register

    def make_listener(kv: Kyvvu, **kwargs: Any) -> Any:
        with monkeypatch.context() as scoped:
            scoped.setattr(crewai_event_bus, "on", tracking_on)
            listener = KyvvuCrewAIListener(kv, **kwargs)
        assert type(listener).__module__.startswith("kyvvu_crewai")
        return listener

    yield make_listener

    assert crewai_event_bus.flush(timeout=10)
    for event_type, handler in registrations:
        crewai_event_bus.off(event_type, handler)
    for (get_hooks, unregister), original in zip(hooks, original_hooks, strict=True):
        for hook in get_hooks():
            if hook not in original:
                unregister(hook)
