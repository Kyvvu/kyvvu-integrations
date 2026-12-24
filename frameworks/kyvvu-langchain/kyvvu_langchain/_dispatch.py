"""Check validated tool arguments at LangChain's conversion boundary."""
import json
from contextvars import ContextVar
from functools import wraps
from hashlib import sha256
from typing import Any, Callable, Optional

from langchain_core.tools import BaseTool

# Callback state follows the host's copied execution context, including threads
# used by async tools. Keep nested calls and concurrent invocations separate.
# The list marks a finished check, which a tool called inside the body can still see.
_checks: ContextVar[tuple[tuple[Any, str, list[bool]], ...]] = ContextVar('kyvvu_langchain_dispatch', default=())


def watch(handler: Any, run_id: str) -> None:
    active = tuple((h, r, done) for h, r, done in _checks.get() if r == run_id and r in h.pending_steps)
    _checks.set((*active, (handler, run_id, [])))


def request_digest(tool: BaseTool, tool_input: Any) -> Optional[str]:
    """Identify a tool and the arguments it was sent; None if they are not JSON, as a model's always are."""
    sent, injected = tool_input, {}
    if isinstance(tool_input, dict):
        sent = tool._filter_injected_args(tool_input)
        injected = {name: value for name, value in tool_input.items() if name not in sent}
    try:
        # A model can fill an injected argument too, but the objects in one come from the framework.
        objects = json.dumps(injected, default=lambda _: None, skipkeys=True)
        text = json.dumps([tool.name, sent, objects], sort_keys=True)
    except (TypeError, ValueError):
        return None
    return sha256(text.encode()).hexdigest()


def install() -> None:
    original: Callable[..., Any] = BaseTool._to_args_and_kwargs
    if getattr(original, '_kyvvu_dispatch', False):
        return

    @wraps(original)
    def convert(tool: BaseTool, tool_input: Any, *args: Any, **kwargs: Any) -> Any:
        checks = _checks.get()
        _checks.set(())
        # Before validation, which can generate values and change the input.
        request = request_digest(tool, tool_input) if checks else None
        positional, named = original(tool, tool_input, *args, **kwargs)
        for handler, run_id, done in checks:
            if run_id in handler.pending_steps and not done:
                done.append(True)
                handler.authorize_final_input(run_id, handler.final_input(tool, positional, named), request)
        return positional, named

    setattr(convert, '_kyvvu_dispatch', True)
    setattr(BaseTool, '_to_args_and_kwargs', convert)
