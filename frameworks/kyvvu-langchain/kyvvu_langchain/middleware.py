# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""LangChain agent middleware for Kyvvu."""
from __future__ import annotations

import logging
from collections import Counter, OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.resources import files
from inspect import Parameter, signature
from itertools import takewhile
from threading import Lock
from typing import Annotated, Any, Awaitable, Callable, Dict, Iterator, Literal, NotRequired, Optional
from uuid import UUID, uuid4

from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError, default_template
from kyvvu_engine import KyvvuSettings
from langchain_core.callbacks import BaseCallbackHandler, BaseCallbackManager
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import LLMResult
from langchain_core.runnables.config import var_child_runnable_config
from langchain_core.tools import BaseTool, StructuredTool, Tool

from .langchain import KyvvuLangChainHandler, needs_only_approval

try:
    from langchain.agents.middleware import AgentMiddleware
    from langchain.agents.middleware.types import (
        AgentState, ModelRequest, PrivateStateAttr, ToolCallRequest,
    )
except ImportError as exc:
    raise ImportError(
        "langchain is required for KyvvuMiddleware. "
        "Install with: pip install 'kyvvu-langchain[middleware]'"
    ) from exc

logger: logging.Logger = logging.getLogger(__name__)

__all__ = ["KyvvuMiddleware"]

_BLOCKED_TASK_LIMIT = 1024
_RELEASE_THRESHOLD = 256


class KyvvuState(AgentState[Any]):
    kyvvu_task_id: NotRequired[Annotated[Optional[str], PrivateStateAttr]]


def _local_client() -> Kyvvu:
    settings = KyvvuSettings()
    if settings.api_key:
        # With a key the client silently drops local policies.
        raise KyvvuConfigError(
            "KyvvuMiddleware() runs locally, but an API key is configured. Create the client yourself, "
            "call kv.register_agent(...) and pass it: KyvvuMiddleware(kv)."
        )
    return Kyvvu(
        agent_id="langchain-agent", framework="langchain",
        policy_file=settings.policy_file or str(files("kyvvu_langchain") / "manifests" / "example.yaml"),
    )


class _ToolCallHandler(KyvvuLangChainHandler):
    """Records a tool's arguments by name instead of as one string."""

    def __init__(self, kyvvu: Kyvvu, template: object, *, can_continue: bool) -> None:
        super().__init__(kyvvu, template)
        self.can_continue = can_continue

    def on_block(self, task_id: str, exc: KyvvuBlockedError) -> None:
        if self.can_continue:
            super().on_block(task_id, exc)
        else:
            self._retain_block(task_id, exc)

    def tool_input(self, input_str: str, inputs: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if inputs is None:
            raise KyvvuConfigError("KyvvuMiddleware needs a tool's arguments by name, not as a plain string")
        return inputs

    def final_input(
        self, tool: BaseTool, positional: tuple[Any, ...], named: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Return the arguments the tool body receives, without injected ones."""
        bodies = [tool._run, tool._arun]
        if isinstance(tool, (StructuredTool, Tool)):
            bodies += [body for body in (tool.func, tool.coroutine) if body is not None]
        defaults: Dict[str, Any] = {}
        for body in bodies:
            for name, parameter in signature(body).parameters.items():
                default = parameter.default
                if name in named or default is Parameter.empty:
                    continue
                known = defaults.setdefault(name, default)
                if known is not default and known != default:
                    raise KyvvuConfigError(
                        f"Tool {tool.name!r} has different defaults for {name!r} in its sync and async functions"
                    )
        arguments = {name: default for name, default in defaults.items() if default is not None} | named
        visible: Dict[str, Any] = tool._filter_injected_args(arguments)
        # LangChain's filter also drops these two names when they are the tool's own arguments.
        visible.update((name, arguments[name]) for name in ("callbacks", "run_manager") if name in arguments)
        return visible


@dataclass(frozen=True)
class _TaskCallback(BaseCallbackHandler):
    """Sends tool and model runs to a fixed task; tracing can hide the run that opened it."""

    handler: _ToolCallHandler
    task_id: str
    raise_error = True
    run_inline = True

    def on_tool_start(
        self, serialized: Dict[str, Any], input_str: str, *, run_id: UUID,
        parent_run_id: Optional[UUID] = None, **kwargs: Any,
    ) -> None:
        block = self.handler._blocks.get(self.task_id)
        if block is not None:
            raise KyvvuBlockedError(block.result, step_name=block.step_name)
        self.handler.on_tool_start(serialized, input_str, run_id=run_id, parent_run_id=UUID(self.task_id), **kwargs)

    def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self.handler.on_tool_end(output, run_id=run_id)

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self.handler.on_tool_error(error, run_id=run_id)

    def on_chat_model_start(
        self, serialized: Dict[str, Any], messages: list[list[Any]], *, run_id: UUID,
        parent_run_id: Optional[UUID] = None, **kwargs: Any,
    ) -> None:
        self.handler.on_chat_model_start(
            serialized, messages, run_id=run_id, parent_run_id=UUID(self.task_id), **kwargs,
        )

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        self.handler.on_llm_end(response, run_id=run_id)

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self.handler.on_llm_error(error, run_id=run_id)


def _refuse_unobservable(tool: Optional[BaseTool]) -> None:
    for name in ("invoke", "ainvoke", "run", "arun", "_to_args_and_kwargs"):
        owner = next((cls for cls in type(tool).__mro__ if name in vars(cls)), None)
        if owner not in (BaseTool, StructuredTool, Tool, None):
            raise KyvvuConfigError(
                f"{type(tool).__name__} overrides {name}(), so its calls can bypass the checks of "
                f"KyvvuMiddleware. Implement _run() or _arun() instead."
            )


class KyvvuMiddleware(AgentMiddleware[KyvvuState, Any, Any]):
    """Check every model and tool call of a ``create_agent`` agent before it runs.

    A blocked call raises :class:`KyvvuBlockedError` and ends the run, unless
    *on_block* says otherwise. List this middleware first, and use one instance per agent.

    Args:
        kyvvu: A configured :class:`~kyvvu.core.Kyvvu` instance. ``None`` runs
            locally with ``KV_POLICY_FILE`` or the packaged example manifest, and
            declares the agent's own tools unless ``KV_DECLARED_TOOLS`` is set.
        template: As for :class:`KyvvuLangChainHandler`.
        on_block: ``"error"`` ends the run on every block. ``"continue"`` returns a
            blocked tool call to the model as an error message if it only needs an
            approval, so the agent can pass the gate and make a new call.

    Raises:
        KyvvuConfigError: If *on_block* is unknown, or *kyvvu* is ``None`` and an
            API key is configured.
    """

    state_schema = KyvvuState

    def __init__(
        self, kyvvu: Optional[Kyvvu] = None, template: object = default_template,
        *, on_block: Literal["error", "continue"] = "error",
    ) -> None:
        super().__init__()
        if on_block not in ("error", "continue"):
            raise KyvvuConfigError(f'KyvvuMiddleware on_block must be "error" or "continue", not {on_block!r}')
        self.kv: Kyvvu = kyvvu if kyvvu is not None else _local_client()
        self._declares_tools = kyvvu is None and self.kv.declared_tools is None
        self._handler = _ToolCallHandler(self.kv, template, can_continue=on_block == "continue")
        self._lock = Lock()
        self._running: Counter[str] = Counter()
        self._release_at = _RELEASE_THRESHOLD
        self._blocked: OrderedDict[str, KyvvuBlockedError] = OrderedDict()

    def before_agent(self, state: KyvvuState, runtime: Any) -> dict[str, Any]:
        """Open a task and record the new user input."""
        self._release_evicted()
        task_id = uuid4()
        new = list(takewhile(lambda message: not isinstance(message, AIMessage), reversed(state["messages"])))
        self._handler.on_chain_start({}, {"messages": new[::-1]}, run_id=task_id)
        return {"kyvvu_task_id": str(task_id)}

    async def abefore_agent(self, state: KyvvuState, runtime: Any) -> dict[str, Any]:
        return self.before_agent(state, runtime)

    def after_agent(self, state: KyvvuState, runtime: Any) -> Optional[dict[str, Any]]:
        """Record the final answer and close the task, or raise a block that was swallowed."""
        task_id = state.get("kyvvu_task_id")
        if task_id is None:
            return None
        self._raise_if_blocked(task_id)
        self.kv.require_open_task(task_id)
        self._handler.on_chain_end({"messages": state["messages"][-1:]}, run_id=UUID(task_id))
        return {"kyvvu_task_id": None}

    async def aafter_agent(self, state: KyvvuState, runtime: Any) -> Optional[dict[str, Any]]:
        return self.after_agent(state, runtime)

    def wrap_model_call(self, request: ModelRequest[Any], handler: Callable[[ModelRequest[Any]], Any]) -> Any:
        """Call the model only if policy allows it."""
        with self._governed_model(request):
            return handler(request)

    async def awrap_model_call(
        self, request: ModelRequest[Any], handler: Callable[[ModelRequest[Any]], Awaitable[Any]],
    ) -> Any:
        with self._governed_model(request):
            return await handler(request)

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Any]) -> Any:
        """Run the tool only if policy allows the call."""
        try:
            with self._governed(request):
                return handler(request)
        except KyvvuBlockedError as exc:
            return self._blocked_message(request, exc)

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Awaitable[Any]],
    ) -> Any:
        try:
            with self._governed(request):
                return await handler(request)
        except KyvvuBlockedError as exc:
            return self._blocked_message(request, exc)

    def _blocked_message(self, request: ToolCallRequest, exc: KyvvuBlockedError) -> ToolMessage:
        """Tell the model that its call needs an approval, or raise the block."""
        if not (self._handler.can_continue and needs_only_approval(exc)):
            raise exc
        name = request.tool_call["name"]
        return ToolMessage(
            f"{name} was blocked because it needs an approval first. After the approval, make a new tool call.",
            tool_call_id=request.tool_call["id"], name=name, status="error",
        )

    @contextmanager
    def _open_task(self, state: Any) -> Iterator[str]:
        """Give the run's task to one call, and close a blocked task after its last call."""
        task_id = state.get("kyvvu_task_id")
        if task_id is None:
            raise KyvvuConfigError("KyvvuMiddleware has no open task for this call")
        with self._lock:
            self._running[task_id] += 1
        try:
            self._raise_if_blocked(task_id)
            self.kv.require_open_task(task_id)
            yield task_id
        finally:
            self._leave(task_id)

    @contextmanager
    def _governed_model(self, request: ModelRequest[Any]) -> Iterator[None]:
        with self._open_task(request.state) as task_id:
            self._attach(var_child_runnable_config.get(), task_id, inherit=True)
            try:
                yield
            except KyvvuBlockedError as exc:
                # A blocked model call always ends the run: no model is left to ask for an approval.
                self._handler._retain_block(task_id, exc)
                raise

    @contextmanager
    def _governed(self, request: ToolCallRequest) -> Iterator[None]:
        with self._open_task(request.state) as task_id:
            _refuse_unobservable(request.tool)
            self._declare_tools(request)
            # The second config covers a tool that another middleware invokes itself.
            for config in (request.runtime.config, var_child_runnable_config.get()):
                self._attach(config, task_id)
            token = self.kv.push_task_context(task_id)
            try:
                yield
            except KyvvuBlockedError as exc:
                # A decorated step inside the tool body does not report its block.
                self._handler.on_block(task_id, exc)
                raise
            finally:
                self.kv.pop_task_context(token)

    def _attach(self, config: Any, task_id: str, *, inherit: bool = False) -> None:
        if config is None:
            return
        manager = config.get("callbacks")
        if not isinstance(manager, BaseCallbackManager):
            raise KyvvuConfigError("KyvvuMiddleware needs the callback manager of a LangGraph node")
        manager.add_handler(_TaskCallback(self._handler, task_id), inherit=inherit)

    def _declare_tools(self, request: ToolCallRequest) -> None:
        if not self._declares_tools:
            return
        tools = getattr(request.runtime, "tools", None) or [request.tool]
        names = {tool.name for tool in tools if tool is not None}
        with self._lock:
            declared = self.kv.declared_tools or []
            added = sorted(names.difference(declared))
            if not added:
                return
            self.kv.set_declared_tools([*declared, *added])
        logger.warning(
            "kyvvu: KyvvuMiddleware declared the agent's own tools: %s. "
            "Set KV_DECLARED_TOOLS or pass your own client to choose the list.",
            ", ".join(added),
        )

    def _leave(self, task_id: str) -> None:
        """Close a blocked task after its last running call."""
        with self._lock:
            self._running[task_id] -= 1
            if self._running[task_id]:
                return
            del self._running[task_id]
            block = self._handler._blocks.get(task_id)
            if block is None:
                return
            # Copied without its traceback, which would keep the run's state in memory.
            self._blocked[task_id] = KyvvuBlockedError(block.result, step_name=block.step_name)
            if len(self._blocked) > _BLOCKED_TASK_LIMIT:
                self._blocked.popitem(last=False)
        self._handler.on_chain_error(block, run_id=UUID(task_id))

    def _release_evicted(self) -> None:
        """Forget tasks the engine evicted; LangChain does not report a crashed run."""
        handler = self._handler
        with self._lock:
            if len(handler.owned_tasks) + len(handler.ended_tasks) < self._release_at:
                return
            handler.ended_tasks.clear()
            for task_id in list(handler.owned_tasks):
                if not self.kv.runner.is_task_open(task_id):
                    handler.owned_tasks.discard(task_id)
                    handler._chain_depth.pop(task_id, None)
                    handler.forget_root(task_id)
                    self.kv._release_task(task_id)
            self._release_at = max(_RELEASE_THRESHOLD, 2 * len(handler.owned_tasks))

    def _raise_if_blocked(self, task_id: str) -> None:
        block = self._blocked.get(task_id)
        if block is not None:
            raise KyvvuBlockedError(block.result, step_name=block.step_name)
