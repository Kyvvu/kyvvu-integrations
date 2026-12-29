"""Check validated tool arguments at LangChain's conversion boundary."""
from contextvars import ContextVar
from functools import wraps
from typing import Any, Callable

from langchain_core.tools import BaseTool

# Callback state follows the host's copied execution context, including threads
# used by async tools. Keep nested calls and concurrent invocations separate.
# The list marks a finished check, which a tool called inside the body can still see.
_checks: ContextVar[tuple[tuple[Any, str, list[bool]], ...]] = ContextVar('kyvvu_langchain_dispatch', default=())


# The tool whose run() is starting. A callback gets only the merged metadata and tags of a
# run, and the tool's own are what state its verb, kind and tags.
_running: ContextVar[BaseTool | None] = ContextVar('kyvvu_langchain_tool', default=None)


def running_tool(name: str) -> BaseTool | None:
    """Return the tool that LangChain is starting under *name*, if its ``run()`` is LangChain's own."""
    tool = _running.get()
    return tool if tool is not None and tool.name == name else None


def watch(handler: Any, run_id: str) -> None:
    active = tuple((h, r, done) for h, r, done in _checks.get() if r == run_id and r in h.pending_steps)
    _checks.set((*active, (handler, run_id, [])))


def install() -> None:
    original: Callable[..., Any] = BaseTool._to_args_and_kwargs
    if getattr(original, '_kyvvu_dispatch', False):
        return

    @wraps(original)
    def convert(tool: BaseTool, *args: Any, **kwargs: Any) -> Any:
        checks = _checks.get()
        _checks.set(())
        positional, named = original(tool, *args, **kwargs)
        for handler, run_id, done in checks:
            if run_id in handler.pending_steps and not done:
                done.append(True)
                handler.authorize_final_input(
                    run_id, handler.final_input(tool, positional, named),
                    handler.final_arguments(tool, positional, named),
                )
        return positional, named

    setattr(convert, '_kyvvu_dispatch', True)
    setattr(BaseTool, '_to_args_and_kwargs', convert)
    run: Callable[..., Any] = BaseTool.run
    arun: Callable[..., Any] = BaseTool.arun

    @wraps(run)
    def tracked_run(tool: BaseTool, *args: Any, **kwargs: Any) -> Any:
        outer = _running.get()
        _running.set(tool)
        try:
            return run(tool, *args, **kwargs)
        finally:
            _running.set(outer)

    @wraps(arun)
    async def tracked_arun(tool: BaseTool, *args: Any, **kwargs: Any) -> Any:
        outer = _running.get()
        _running.set(tool)
        try:
            return await arun(tool, *args, **kwargs)
        finally:
            _running.set(outer)

    setattr(BaseTool, 'run', tracked_run)
    setattr(BaseTool, 'arun', tracked_arun)
