# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""LangChain agent middleware for Kyvvu."""
from __future__ import annotations

import logging
from collections import Counter, OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import takewhile
from threading import Lock
from typing import Annotated, Any, Awaitable, Callable, Dict, Iterator, List, Literal, NotRequired, Optional
from uuid import UUID, uuid4

from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError, default_template
from kyvvu_engine import KyvvuSettings
from langchain_core.callbacks import BaseCallbackHandler, BaseCallbackManager
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables.config import var_child_runnable_config
from langchain_core.tools import BaseTool, StructuredTool, Tool

from ._tools import body_defaults, without_injected
from .langchain import KyvvuLangChainHandler, needs_only_approval

try:
    from langchain.agents.middleware import AgentMiddleware
    from langchain.agents.middleware.types import AgentState, ModelRequest, PrivateStateAttr, ToolCallRequest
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


def _client() -> Kyvvu:
    """Build the client of ``KyvvuMiddleware()``: registered with an API key, local without one."""
    if not KyvvuSettings().api_key:
        return Kyvvu(agent_id="langchain-agent", framework="langchain")
    # With a key the client uses the platform's policies; the agent key comes from the settings.
    kv = Kyvvu(framework="langchain")
    kv.register_agent()
    return kv


# The person's answer for the tool call of this context: None when nobody was asked.
_answer: ContextVar[Optional[bool]] = ContextVar("kyvvu_langchain_answer", default=None)


class _ToolCallHandler(KyvvuLangChainHandler):
    """Records a tool's arguments by name instead of as one string."""

    def __init__(self, kyvvu: Kyvvu, template: object, *, on_block: str) -> None:
        super().__init__(kyvvu, template)
        self.on_block_mode = on_block

    def returns_to_model(self, exc: KyvvuBlockedError) -> bool:
        """Whether the model gets this block as an error message, so that the run goes on."""
        if not needs_only_approval(exc):
            return False
        return self.on_block_mode == "continue" or (self.on_block_mode == "ask" and _answer.get() is False)

    def on_block(self, task_id: str, exc: KyvvuBlockedError) -> None:
        if not self.returns_to_model(exc):
            self._retain_block(task_id, exc)

    def tool_input(self, input_str: str, inputs: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if inputs is None:
            raise KyvvuConfigError("KyvvuMiddleware needs a tool's arguments by name, not as a plain string")
        return inputs

    def final_input(
        self, tool: BaseTool, positional: tuple[Any, ...], named: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Return the arguments the tool body receives, without injected ones."""
        return without_injected(tool, body_defaults(tool, positional, named) | named)


@dataclass(frozen=True)
class _TaskCallback(BaseCallbackHandler):
    """Sends the tool and model runs of a node to a fixed task; tracing can hide the run that opened it."""

    handler: _ToolCallHandler
    task_id: str
    raise_error = True
    run_inline = True

    def _refuse_after_block(self) -> None:
        block = self.handler._blocks.get(self.task_id)
        if block is not None:
            raise KyvvuBlockedError(block.result, step_name=block.step_name)

    def on_tool_start(
        self, serialized: Dict[str, Any], input_str: str, *, run_id: UUID,
        parent_run_id: Optional[UUID] = None, **kwargs: Any,
    ) -> None:
        self._refuse_after_block()
        self.handler.on_tool_start(serialized, input_str, run_id=run_id, parent_run_id=UUID(self.task_id), **kwargs)

    def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self.handler.on_tool_end(output, run_id=run_id)

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self.handler.on_tool_error(error, run_id=run_id)

    def _model_start(self, start: Callable[..., None], *args: Any, run_id: UUID, **kwargs: Any) -> None:
        self._refuse_after_block()
        try:
            start(*args, run_id=run_id, parent_run_id=UUID(self.task_id), **kwargs)
        except KyvvuBlockedError as exc:
            # No model call continues after a block, also when a passed gate is all it needs.
            self.handler._retain_block(self.task_id, exc)
            raise

    def on_chat_model_start(
        self, serialized: Dict[str, Any], messages: List[List[Any]], *, run_id: UUID,
        parent_run_id: Optional[UUID] = None, **kwargs: Any,
    ) -> None:
        self._model_start(self.handler.on_chat_model_start, serialized, messages, run_id=run_id, **kwargs)

    def on_llm_start(
        self, serialized: Dict[str, Any], prompts: List[str], *, run_id: UUID,
        parent_run_id: Optional[UUID] = None, **kwargs: Any,
    ) -> None:
        self._model_start(self.handler.on_llm_start, serialized, prompts, run_id=run_id, **kwargs)

    def on_llm_end(self, response: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self.handler.on_llm_end(response, run_id=run_id)

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self.handler.on_llm_error(error, run_id=run_id)


def _can_pause(request: ToolCallRequest) -> bool:
    """Whether the run of this tool call has a checkpointer, which a pause needs."""
    from langgraph.constants import CONFIG_KEY_CHECKPOINTER

    return bool(request.runtime.config.get("configurable", {}).get(CONFIG_KEY_CHECKPOINTER))


def _refuse_unobservable(tool: Optional[BaseTool]) -> None:
    for name in ("invoke", "ainvoke", "run", "arun", "_to_args_and_kwargs"):
        owner = next((cls for cls in type(tool).__mro__ if name in vars(cls)), None)
        if owner not in (BaseTool, StructuredTool, Tool, None):
            raise KyvvuConfigError(
                f"{type(tool).__name__} overrides {name}(), so its calls can bypass the checks of "
                f"KyvvuMiddleware. Implement _run() or _arun() instead."
            )


class KyvvuMiddleware(AgentMiddleware[KyvvuState, Any, Any]):
    """Check every tool call and model call of a ``create_agent`` agent before it runs.

    A blocked call raises :class:`KyvvuBlockedError` and ends the run, unless
    *on_block* says otherwise for a tool call. List this middleware first, and use
    one instance per agent.

    Args:
        kyvvu: A configured :class:`~kyvvu.core.Kyvvu` instance, which the middleware
            never registers. ``None`` builds one. With an API key (``KV_API_KEY``, as
            ``kyvvu connect`` writes it) the agent is registered here and uses the policies
            of the platform. Without a key it runs locally with ``KV_POLICY_FILE`` or the
            example manifest of this package. In both cases the agent's own tools are
            declared unless ``KV_DECLARED_TOOLS`` is set.
        template: As for :class:`KyvvuLangChainHandler`.
        on_block: ``"error"`` ends the run on every block. ``"continue"`` returns a
            blocked tool call to the model as an error message if it only needs an
            approval, so the agent can pass the gate and make a new call. ``"ask"``
            pauses such a call with LangGraph's ``interrupt()`` before it is recorded
            as blocked, and records the person's answer as the gate of this call. Resume
            with ``Command(resume=approval_answer(item.value, approved))``. This needs a
            checkpointer. Every other block ends the run.

    Raises:
        KyvvuConfigError: If *on_block* is unknown.
        KyvvuAPIError: If *kyvvu* is ``None``, an API key is configured, and the platform
            refuses the key or cannot be reached without a cached registration.
        KyvvuBlockedError: If a registration policy of the platform blocks the agent.
    """

    state_schema = KyvvuState

    def __init__(
        self, kyvvu: Optional[Kyvvu] = None, template: object = default_template,
        *, on_block: Literal["error", "continue", "ask"] = "error",
    ) -> None:
        super().__init__()
        if on_block not in ("error", "continue", "ask"):
            raise KyvvuConfigError(
                f'KyvvuMiddleware on_block must be "error", "continue" or "ask", not {on_block!r}'
            )
        self.kv: Kyvvu = kyvvu if kyvvu is not None else _client()
        self._declares_tools = kyvvu is None and self.kv.declared_tools is None
        self._handler = _ToolCallHandler(self.kv, template, on_block=on_block)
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

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Any]) -> Any:
        """Run the tool only if policy allows the call."""
        try:
            with self._governed(request) as task_id:
                self._ask_first(request, task_id)
                return handler(request)
        except KyvvuBlockedError as exc:
            return self._blocked_message(request, exc)

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Awaitable[Any]],
    ) -> Any:
        try:
            with self._governed(request) as task_id:
                self._ask_first(request, task_id)
                return await handler(request)
        except KyvvuBlockedError as exc:
            return self._blocked_message(request, exc)

    def wrap_model_call(self, request: ModelRequest[Any], handler: Callable[[ModelRequest[Any]], Any]) -> Any:
        """Check each call that reaches the model before it runs, and record it as ``step.model``.

        The check is a callback on the model's run, so a call that another middleware
        repeats, or makes with another model, is a step of its own. A blocked call ends the run.
        """
        with self._model_calls(request):
            return handler(request)

    async def awrap_model_call(
        self, request: ModelRequest[Any], handler: Callable[[ModelRequest[Any]], Awaitable[Any]],
    ) -> Any:
        with self._model_calls(request):
            return await handler(request)

    @contextmanager
    def _model_calls(self, request: ModelRequest[Any]) -> Iterator[None]:
        # The model runs with the config of its node, which is the current one.
        with self._in_task(request.state, var_child_runnable_config.get()) as task_id:
            try:
                yield
            except KyvvuBlockedError as exc:
                self._handler._retain_block(task_id, exc)
                raise

    def _ask_first(self, request: ToolCallRequest, task_id: str) -> None:
        """Pause for a person's answer when a passed gate is all that the call is missing."""
        _answer.set(None)
        tool = request.tool
        if self._handler.on_block_mode != "ask" or tool is None:
            return
        call = request.tool_call
        intended = self._handler.intended_tool_call(
            tool, call["args"], task_id=task_id, call_id=str(call["id"]),
            metadata=request.runtime.config.get("metadata"),
        )
        # The answer permits nothing by itself: the call is checked again when the tool starts.
        if not needs_only_approval(self.kv.peek_step(intended, self.kv.make_eval_context(intended.agent_id, task_id))):
            return
        if not _can_pause(request):
            return
        _answer.set(self._handler.approval(
            f"Approve the call {tool.name}({call['args']})?",
            name=tool.name, requested_call={"name": tool.name, "args": call["args"]},
        ))

    def _blocked_message(self, request: ToolCallRequest, exc: KyvvuBlockedError) -> ToolMessage:
        """Tell the model why its call did not run, or raise the block."""
        name = request.tool_call["name"]
        if not self._handler.returns_to_model(exc):
            if self._handler.on_block_mode == "ask" and needs_only_approval(exc) and not _can_pause(request):
                exc.args = (f"{exc}. KyvvuMiddleware(on_block=\"ask\") needs a checkpointer to ask a person: "
                            f"pass one to create_agent(), and a thread_id when you invoke the agent.",)
            raise exc
        if _answer.get() is False:
            content = f"{name} was not approved by a person, so it did not run."
        else:
            content = (
                f"{name} was blocked because it needs an approval first. After the approval, make a new tool call."
            )
        return ToolMessage(content, tool_call_id=request.tool_call["id"], name=name, status="error")

    @contextmanager
    def _governed(self, request: ToolCallRequest) -> Iterator[str]:
        """Check the tool calls that LangChain starts while the caller runs this request."""
        with self._in_task(request.state, request.runtime.config, var_child_runnable_config.get()) as task_id:
            _refuse_unobservable(request.tool)
            self._declare_tools(request)
            try:
                yield task_id
            except KyvvuBlockedError as exc:
                # A decorated step inside the tool body does not report its block.
                self._handler.on_block(task_id, exc)
                raise

    @contextmanager
    def _in_task(self, state: Any, *configs: Any) -> Iterator[str]:
        """Send the tool and model runs of the given node configs to the task of this run."""
        task_id = state.get("kyvvu_task_id")
        if task_id is None:
            raise KyvvuConfigError("KyvvuMiddleware has no open task for this call")
        with self._lock:
            self._running[task_id] += 1
        try:
            self._raise_if_blocked(task_id)
            self.kv.require_open_task(task_id)
            self._attach(task_id, *configs)
            token = self.kv.push_task_context(task_id)
            try:
                yield task_id
            finally:
                self.kv.pop_task_context(token)
        finally:
            self._leave(task_id)

    def _attach(self, task_id: str, *configs: Any) -> None:
        callback = _TaskCallback(self._handler, task_id)
        managers = [config.get("callbacks") for config in configs if config is not None]
        if not managers or not all(isinstance(manager, BaseCallbackManager) for manager in managers):
            raise KyvvuConfigError("KyvvuMiddleware needs the callback manager of a LangGraph node")
        for manager in managers:
            # Not inherited: a tool or model that a tool calls in its own body is not a step.
            manager.add_handler(callback, inherit=False)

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
            self._release_at = max(_RELEASE_THRESHOLD, 2 * len(handler.owned_tasks))

    def _raise_if_blocked(self, task_id: str) -> None:
        block = self._blocked.get(task_id)
        if block is not None:
            raise KyvvuBlockedError(block.result, step_name=block.step_name)
