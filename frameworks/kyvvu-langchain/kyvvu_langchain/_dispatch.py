"""Check validated tool arguments at LangChain's conversion boundary."""
from contextvars import ContextVar
from functools import wraps
from typing import Any, Callable

from langchain_core.tools import BaseTool

# Callback state follows the host's copied execution context, including threads
# used by async tools. Keep nested calls and concurrent invocations separate.
_checks: ContextVar[tuple[tuple[Any, str], ...]] = ContextVar('kyvvu_langchain_dispatch', default=())


def watch(handler: Any, run_id: str) -> None:
    active = tuple((h, r) for h, r in _checks.get() if r == run_id and r in h.pending_steps)
    _checks.set((*active, (handler, run_id)))


def install() -> None:
    original: Callable[..., Any] = BaseTool._to_args_and_kwargs
    if getattr(original, '_kyvvu_dispatch', False):
        return

    @wraps(original)
    def convert(tool: BaseTool, *args: Any, **kwargs: Any) -> Any:
        checks = _checks.get()
        _checks.set(())
        positional, named = original(tool, *args, **kwargs)
        for handler, run_id in checks:
            if run_id in handler.pending_steps:
                final = str(named) if not positional else str(
                    positional[0] if len(positional) == 1 else positional
                )
                handler.authorize_final_input(run_id, {'input': final})
        return positional, named

    setattr(convert, '_kyvvu_dispatch', True)
    setattr(BaseTool, '_to_args_and_kwargs', convert)
