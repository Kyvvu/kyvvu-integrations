"""Check the final structured-tool arguments after the native hook queue."""
from contextvars import ContextVar
from functools import wraps
from typing import Any, Callable

_checks: ContextVar[tuple[tuple[Any, str, Any], ...]] = ContextVar('kyvvu_crewai_dispatch', default=())


def watch(listener: Any, run_id: str, call: Any) -> None:
    active = tuple((h, r, c) for h, r, c in _checks.get() if c is call and r in h.pending_steps)
    _checks.set((*active, (listener, run_id, call)))


def install() -> None:
    from crewai.tools.structured_tool import CrewStructuredTool

    original: Callable[..., Any] = CrewStructuredTool._parse_args
    if getattr(original, '_kyvvu_dispatch', False):
        return

    @wraps(original)
    def parse(tool: Any, *args: Any, **kwargs: Any) -> Any:
        checks = _checks.get()
        _checks.set(())
        final = original(tool, *args, **kwargs)
        for listener, run_id, _ in checks:
            if run_id not in listener.pending_steps:
                continue
            intended = listener.pending_steps[run_id]
            try:
                listener.authorize_final_input(run_id, {'tool_args': final} if final else {})
            except Exception as exc:
                listener._abort_call(intended.task_id, exc)
                raise listener._abort(exc) from exc
        return final

    setattr(parse, '_kyvvu_dispatch', True)
    setattr(CrewStructuredTool, '_parse_args', parse)
