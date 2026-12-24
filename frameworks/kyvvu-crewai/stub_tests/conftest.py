"""Shared fixtures for CrewAI listener tests."""
from __future__ import annotations

import hashlib
import re
import sys
import unicodedata
from importlib import import_module
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Callable, Dict, Iterator, List, Optional
from unittest.mock import MagicMock

import pytest

from kyvvu._task_context import _current_task_id


class HookAborted(Exception):
    """CrewAI's hook abort, which the framework lets escape a model call."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)


_before_tool_hooks: List[Callable[..., Any]] = []
_after_tool_hooks: List[Callable[..., Any]] = []
_before_llm_hooks: List[Callable[..., Any]] = []
_after_llm_hooks: List[Callable[..., Any]] = []


@pytest.fixture(autouse=True)
def _clear_task_context() -> None:
    """Reset the task context var before and after every test."""
    _current_task_id.set(None)
    yield  # type: ignore[misc]  # pytest fixture yield
    _current_task_id.set(None)


# ---------------------------------------------------------------------------
# CrewAI event bus stub
# ---------------------------------------------------------------------------

class _StubEventBus:
    """Minimal stub of crewai_event_bus with .on() decorator and .emit()."""

    def __init__(self) -> None:
        self._handlers: Dict[type, List[Callable[..., Any]]] = {}

    def on(self, event_cls: type) -> Callable[..., Any]:
        """Decorator to register an event handler for the given event class."""
        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            self._handlers.setdefault(event_cls, []).append(fn)
            return fn
        return decorator

    def emit(
        self,
        event: object,
        source: Optional[object] = None,
    ) -> None:
        """Emit an event and simulate CrewAI's synchronous call hooks."""
        for event_cls, handlers in self._handlers.items():
            if isinstance(event, event_cls):
                for handler in handlers:
                    handler(source, event)

        if isinstance(event, ToolUsageStartedEvent):
            call = SimpleNamespace(
                tool_name=event.tool_name, tool_input=getattr(event, "tool_args", None),
                agent=getattr(event, "from_agent", None), task=getattr(event, "from_task", None),
                crew=None,
            )
            try:
                for hook in _before_tool_hooks:
                    hook(call)
            except HookAborted:
                for hook in _after_tool_hooks:
                    hook(call)
                raise
        elif isinstance(event, (ToolUsageFinishedEvent, ToolUsageErrorEvent)):
            call = SimpleNamespace(
                tool_result=getattr(event, "output", None), error=getattr(event, "error", None),
            )
            for hook in _after_tool_hooks:
                hook(call)
        elif isinstance(event, LLMCallStartedEvent):
            call = SimpleNamespace(
                llm=SimpleNamespace(model=getattr(event, "model", None) or "llm"),
                messages=getattr(event, "messages", None), agent=getattr(event, "from_agent", None),
                task=getattr(event, "from_task", None), crew=None,
            )
            for hook in _before_llm_hooks:
                hook(call)
        elif isinstance(event, LLMCallCompletedEvent):
            call = SimpleNamespace(
                response=getattr(event, "response", None), error=getattr(event, "error", None),
            )
            for hook in _after_llm_hooks:
                hook(call)

    def clear(self) -> None:
        """Remove all registered handlers."""
        self._handlers.clear()


_stub_event_bus = _StubEventBus()


# ---------------------------------------------------------------------------
# Stub event classes
# ---------------------------------------------------------------------------

class _BaseEvent:
    """Base stub for CrewAI events."""
    def __init__(self, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            setattr(self, key, value)
        self.timestamp = 0.0
        self.type = type(self).__name__


class CrewKickoffStartedEvent(_BaseEvent):
    crew_name: str = "test-crew"

class CrewKickoffCompletedEvent(_BaseEvent):
    crew_name: str = "test-crew"
    output: Optional[str] = None

class CrewKickoffFailedEvent(_BaseEvent):
    crew_name: str = "test-crew"
    error: Optional[object] = None

class AgentExecutionStartedEvent(_BaseEvent):
    agent: Optional[object] = None

class AgentExecutionCompletedEvent(_BaseEvent):
    agent: Optional[object] = None
    output: Optional[str] = None

class AgentExecutionErrorEvent(_BaseEvent):
    agent: Optional[object] = None

class TaskStartedEvent(_BaseEvent):
    task: Optional[object] = None

class TaskCompletedEvent(_BaseEvent):
    task: Optional[object] = None
    output: Optional[str] = None

class TaskFailedEvent(_BaseEvent):
    task: Optional[object] = None

class ToolUsageStartedEvent(_BaseEvent):
    tool_name: Optional[str] = None

class ToolUsageFinishedEvent(_BaseEvent):
    tool_name: Optional[str] = None

class ToolUsageErrorEvent(_BaseEvent):
    tool_name: Optional[str] = None
    error: Optional[str] = None

class LLMCallStartedEvent(_BaseEvent):
    pass

class LLMCallCompletedEvent(_BaseEvent):
    pass

class FlowStartedEvent(_BaseEvent):
    pass

class LLMCallFailedEvent(_BaseEvent):
    error: Optional[str] = None


# ---------------------------------------------------------------------------
# Stub BaseEventListener
# ---------------------------------------------------------------------------

class BaseEventListener:
    """Stub for crewai.events.BaseEventListener."""
    def __init__(self) -> None:
        self.setup_listeners(_stub_event_bus)

    def setup_listeners(self, crewai_event_bus: Any) -> None:
        pass


# ---------------------------------------------------------------------------
# Inject stubs into sys.modules BEFORE importing the handler
# ---------------------------------------------------------------------------

def _ensure_crewai_stubs() -> None:
    """Inject CrewAI module stubs into sys.modules."""
    crewai_mod = ModuleType("crewai")
    crewai_mod.__path__ = []  # type: ignore[attr-defined]
    crewai_events = ModuleType("crewai.events")
    crewai_hooks = ModuleType("crewai.hooks")
    crewai_utilities = ModuleType("crewai.utilities")
    crewai_string_utils = ModuleType("crewai.utilities.string_utils")

    def sanitize_tool_name(name: str, max_length: int = 64) -> str:
        """Match CrewAI's normalization, camel-case splitting and hash suffix."""
        normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
        normalized = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", normalized)
        normalized = re.sub(r"([a-z])([A-Z])", r"\1_\2", normalized)
        normalized = re.sub(r"['\"]+", "", normalized).lower()
        normalized = re.sub(r"[^a-zA-Z0-9]+", "_", normalized)
        sanitized = re.sub(r"_+", "_", normalized).strip("_")
        if len(sanitized) > max_length:
            suffix = "_" + hashlib.sha256(sanitized.encode()).hexdigest()[:8]
            sanitized = sanitized[: max_length - len(suffix)].rstrip("_") + suffix
        return sanitized

    crewai_string_utils.sanitize_tool_name = sanitize_tool_name  # type: ignore[attr-defined]
    crewai_utilities.string_utils = crewai_string_utils  # type: ignore[attr-defined]
    crewai_hooks.HookAborted = HookAborted  # type: ignore[attr-defined]
    crewai_hooks.register_before_tool_call_hook = _before_tool_hooks.append  # type: ignore[attr-defined]
    crewai_hooks.register_after_tool_call_hook = _after_tool_hooks.append  # type: ignore[attr-defined]
    crewai_hooks.register_before_llm_call_hook = _before_llm_hooks.append  # type: ignore[attr-defined]
    crewai_hooks.register_after_llm_call_hook = _after_llm_hooks.append  # type: ignore[attr-defined]

    crewai_events.BaseEventListener = BaseEventListener  # type: ignore[attr-defined]  # stub injection
    crewai_events.crewai_event_bus = _stub_event_bus  # type: ignore[attr-defined]  # stub injection
    crewai_events.CrewKickoffStartedEvent = CrewKickoffStartedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.CrewKickoffCompletedEvent = CrewKickoffCompletedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.CrewKickoffFailedEvent = CrewKickoffFailedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.AgentExecutionStartedEvent = AgentExecutionStartedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.AgentExecutionCompletedEvent = AgentExecutionCompletedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.AgentExecutionErrorEvent = AgentExecutionErrorEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.TaskStartedEvent = TaskStartedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.TaskCompletedEvent = TaskCompletedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.TaskFailedEvent = TaskFailedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.ToolUsageStartedEvent = ToolUsageStartedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.ToolUsageFinishedEvent = ToolUsageFinishedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.ToolUsageErrorEvent = ToolUsageErrorEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.LLMCallStartedEvent = LLMCallStartedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.LLMCallCompletedEvent = LLMCallCompletedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.LLMCallFailedEvent = LLMCallFailedEvent  # type: ignore[attr-defined]  # stub injection
    crewai_events.FlowStartedEvent = FlowStartedEvent  # type: ignore[attr-defined]  # stub injection

    # Adapter-only tests still import the structured dispatch surface. Native
    # argument enforcement is tested separately against the real host package.
    class StructuredTool:
        def _parse_args(self, raw_args: Any) -> Any:
            return raw_args

    class BaseTool:
        def _validate_kwargs(self, kwargs: Any) -> Any:
            return kwargs

    crewai_tools = ModuleType("crewai.tools")
    crewai_base_tool = ModuleType("crewai.tools.base_tool")
    crewai_base_tool.BaseTool = BaseTool  # type: ignore[attr-defined]
    crewai_structured = ModuleType("crewai.tools.structured_tool")
    crewai_structured.CrewStructuredTool = StructuredTool  # type: ignore[attr-defined]
    sys.modules["crewai.tools"] = crewai_tools
    sys.modules["crewai.tools.base_tool"] = crewai_base_tool
    sys.modules["crewai.tools.structured_tool"] = crewai_structured

    crewai_mod.events = crewai_events  # type: ignore[attr-defined]  # stub injection
    crewai_mod.hooks = crewai_hooks  # type: ignore[attr-defined]
    crewai_mod.utilities = crewai_utilities  # type: ignore[attr-defined]

    sys.modules["crewai"] = crewai_mod
    sys.modules["crewai.events"] = crewai_events
    sys.modules["crewai.hooks"] = crewai_hooks
    sys.modules["crewai.utilities"] = crewai_utilities
    sys.modules["crewai.utilities.string_utils"] = crewai_string_utils


def _is_crewai_module(name: str) -> bool:
    return name in {"crewai", "kyvvu_crewai"} or name.startswith(("crewai.", "kyvvu_crewai."))


def _loaded_crewai_modules() -> Dict[str, ModuleType]:
    return {name: module for name, module in sys.modules.items() if _is_crewai_module(name)}


def _install_modules(modules: Dict[str, ModuleType]) -> None:
    for name in list(sys.modules):
        if _is_crewai_module(name):
            del sys.modules[name]
    sys.modules.update(modules)


# Pytest loads this conftest before collecting tests/ as well as stub_tests/.
# Keep the real and stub adapters separate so the real CrewAI tests can run in
# the same pytest invocation without inheriting our synthetic event classes.
import_module("kyvvu_crewai")
_module_sets = {"real": _loaded_crewai_modules()}
_ensure_crewai_stubs()
for name in list(sys.modules):
    if name == "kyvvu_crewai" or name.startswith("kyvvu_crewai."):
        del sys.modules[name]
import_module("kyvvu_crewai")
_stub_names = {
    "crewai", "crewai.events", "crewai.hooks", "crewai.utilities",
    "crewai.utilities.string_utils", "crewai.tools", "crewai.tools.base_tool", "crewai.tools.structured_tool",
}
_module_sets["stub"] = {
    name: module for name, module in _loaded_crewai_modules().items()
    if name in _stub_names or name == "kyvvu_crewai" or name.startswith("kyvvu_crewai.")
}
_install_modules(_module_sets["real"])
_active_modules = "real"


def _activate_modules(target: str) -> None:
    global _active_modules
    if _active_modules != target:
        _module_sets[_active_modules] = _loaded_crewai_modules()
        _install_modules(_module_sets[target])
        _active_modules = target


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector: pytest.Collector) -> Iterator[None]:
    if not isinstance(collector, pytest.Module) or not collector.path.is_relative_to(Path(__file__).parent):
        yield
        return
    _activate_modules("stub")
    try:
        yield
    finally:
        _activate_modules("real")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Iterator[None]:
    if not item.path.is_relative_to(Path(__file__).parent):
        yield
        return
    _activate_modules("stub")
    try:
        yield
    finally:
        _activate_modules("real")


@pytest.fixture(autouse=True)
def _clear_event_bus() -> None:  # type: ignore[misc]
    """Clear event bus handlers before each test to prevent cross-contamination."""
    _stub_event_bus.clear()
    _before_tool_hooks.clear()
    _after_tool_hooks.clear()
    _before_llm_hooks.clear()
    _after_llm_hooks.clear()
    yield  # type: ignore[misc]  # pytest fixture yield


@pytest.fixture
def listener() -> object:
    """Return a KyvvuCrewAIListener wired to a mock runner.

    Each call creates a fresh listener with a fresh event bus registration.
    """
    from kyvvu import Kyvvu
    from kyvvu_crewai import KyvvuCrewAIListener
    from kyvvu_engine.schemas import Action, EvalResult

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="crewai-agent", agent_id="agent-crewai-001",
        risk_classification="high",
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    return KyvvuCrewAIListener(kv)


@pytest.fixture
def event_bus() -> _StubEventBus:
    """Return the stub event bus for emitting events in tests."""
    return _stub_event_bus
