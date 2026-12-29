"""Check the final tool arguments after the native hook queue."""
from contextlib import suppress
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
from typing import Any, Callable

from crewai.hooks import HookAborted
from crewai.tools.base_tool import BaseTool
from crewai.tools.structured_tool import CrewStructuredTool
from crewai.utilities.string_utils import sanitize_tool_name

_checks: ContextVar[tuple[tuple[Any, str, Any], ...]] = ContextVar('kyvvu_crewai_dispatch', default=())
_checked: ContextVar[tuple[Any, Any, Any]] = ContextVar('kyvvu_crewai_checked', default=(None, None, None))


def watch(listener: Any, run_id: str, call: Any) -> None:
    _checked.set((None, None, None))
    active = tuple((h, r, c) for h, r, c in _checks.get() if c is call and r in h.pending_steps)
    _checks.set((*active, (listener, run_id, call)))


def release(run_id: str) -> None:
    _checked.set((None, None, None))
    _checks.set(tuple(check for check in _checks.get() if check[1] != run_id))


def _is_called(tool: Any, call: Any) -> bool:
    name = call.tool.name if call.tool else call.tool_name
    return sanitize_tool_name(name) == sanitize_tool_name(tool.name)


def _check(checks: tuple[tuple[Any, str, Any], ...], final: Any) -> None:
    for listener, run_id, call in checks:
        intended = listener.pending_steps.get(run_id)
        try:
            with listener._tool_check():
                listener.authorize_final_input(run_id, {'tool_args': final} if final else {}, final)
        except Exception as exc:
            raise listener._refuse_tool(intended.task_id, call.tool_name, exc) from exc
        if run_id not in listener.pending_steps:
            raise listener._abort(RuntimeError('the tool call was recorded before its arguments were checked'))


def _guard(original: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(original)
    def prepare(tool: Any, *args: Any, **kwargs: Any) -> Any:
        checked, allowed, refused = _checked.get()
        if checked is tool:  # CrewAI tries the same call again
            if refused is not None:
                raise HookAborted(refused)
            return deepcopy(allowed)
        final = original(tool, *args, **kwargs)
        checks = _checks.get()
        if checks and _is_called(tool, checks[0][2]):
            text_path = isinstance(tool, CrewStructuredTool)
            allowed = final
            if text_path:
                with suppress(Exception):  # without a copy, a second try fails and the body does not run
                    allowed = deepcopy(final)
            _checks.set(())
            try:
                _check(checks, final)
            except Exception as exc:
                if text_path:
                    _checked.set((tool, None, str(exc)))
                raise
            if text_path:
                _checked.set((tool, allowed, None))
        return final

    setattr(prepare, '_kyvvu_dispatch', True)
    return prepare


def install() -> None:
    # _parse_args is the text path, _validate_kwargs is native function calling
    for owner, name in ((CrewStructuredTool, '_parse_args'), (BaseTool, '_validate_kwargs')):
        original = getattr(owner, name)
        if not getattr(original, '_kyvvu_dispatch', False):
            setattr(owner, name, _guard(original))
