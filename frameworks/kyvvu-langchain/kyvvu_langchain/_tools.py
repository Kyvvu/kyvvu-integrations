"""What a LangChain tool says about itself: its stated verb and kind, and the arguments its body receives."""
from __future__ import annotations

from inspect import Parameter, signature
from typing import Any, Dict, Mapping, Sequence

from kyvvu import KyvvuConfigError
from kyvvu_engine import VALID_COMBINATIONS, ActionKind, Verb
from langchain_core.tools import BaseTool, StructuredTool, Tool

#: The kinds a tool can state in its own ``metadata["kyvvu"]``.
_STATED_KINDS = ("step.resource", "step.message", "step.self", "step.credential", "step.exec")

#: Those kinds with the verbs that the engine accepts for each.
TOOL_KINDS: Mapping[str, Sequence[str]] = {
    kind: tuple(verb.value for verb in Verb if (ActionKind(kind), verb) in VALID_COMBINATIONS)
    for kind in _STATED_KINDS
}


#: Prefixes of the tags that LangChain and LangGraph add to a run themselves.
_INTERNAL_TAG_PREFIXES = (
    "seq:", "graph:", "langsmith:", "map:key:", "condition:", "branch:", "retry:attempt:",
)


def stated_by(tool: BaseTool) -> Dict[str, str]:
    """Return the verb and kind that *tool* states in its own ``metadata["kyvvu"]``.

    Raises:
        KyvvuConfigError: If a stated verb or kind is unknown, or if the two do not go together.
    """
    name = tool.name
    own = (tool.metadata or {}).get("kyvvu")
    stated = {key: own[key] for key in ("verb", "kind") if own.get(key) is not None} if isinstance(own, dict) else {}
    kind, verb = stated.get("kind"), stated.get("verb")
    if kind is not None and (not isinstance(kind, str) or kind not in TOOL_KINDS):
        raise KyvvuConfigError(
            f"Tool {name!r} states the unknown kind {kind!r} in metadata['kyvvu']. Allowed: {', '.join(TOOL_KINDS)}."
        )
    verbs = TOOL_KINDS[kind or "step.resource"]
    if verb is not None and (not isinstance(verb, str) or verb not in verbs):
        allowed = f"Allowed: {', '.join(verbs)}." if verbs else f"{kind} takes no verb."
        raise KyvvuConfigError(
            f"Tool {name!r} states the verb {verb!r} in metadata['kyvvu'], which "
            f"{kind or 'a tool call'} does not take. {allowed}"
        )
    return stated


def own_declaration(name: str, metadata: Any, tags: Any = None) -> Dict[str, str]:
    """Return what the tool that LangChain is starting states in its own ``metadata["kyvvu"]``.

    Args:
        name: The tool's name, as LangChain reports it.
        metadata: The metadata of the tool's run. It also holds metadata of the run config and
            of a trace header, which do not count.
        tags: The tags of the tool's run, which are mixed in the same way.

    Raises:
        KyvvuConfigError: As for :func:`stated_by`, or if the run has tags or its metadata states
            a verb, kind or tags, and the tool cannot be found to check whose they are.
    """
    from ._dispatch import running_tool

    tool = running_tool(name)
    if tool is not None:
        return stated_by(tool)
    merged = metadata.get("kyvvu") if isinstance(metadata, dict) else None
    stated = isinstance(merged, dict) and any(merged.get(key) is not None for key in ("verb", "kind", "tags"))
    if stated or any(not str(tag).startswith(_INTERNAL_TAG_PREFIXES) for tag in tags or ()):
        raise KyvvuConfigError(
            f"The run of tool {name!r} has tags, or a verb or kind in metadata['kyvvu'], and Kyvvu cannot tell "
            f"whether the tool states it. Only what the tool itself states counts: call the tool through "
            f"LangChain's own run(), so implement _run() or _arun(), or remove them from the tool and the run config."
        )
    return {}


def own_tags(name: str) -> Any:
    """Return the tags of the tool that LangChain is starting, without the tags of its run.

    Tags in the tool's own ``metadata["kyvvu"]`` replace its ``tags``. Returns ``None`` if the
    tool cannot be found.
    """
    from ._dispatch import running_tool

    tool = running_tool(name)
    if tool is None:
        return None
    own = (tool.metadata or {}).get("kyvvu")
    stated = own.get("tags") if isinstance(own, dict) else None
    return list(tool.tags or []) if stated is None else stated


def body_defaults(tool: BaseTool, positional: tuple[Any, ...], named: Mapping[str, Any]) -> Dict[str, Any]:
    """Return the default values of a tool's body for the arguments that the call leaves out.

    A default of ``_run`` or ``_arun`` that the ``args_schema`` does not have is not in the
    validated arguments, yet the body runs with it. ``None`` defaults are left out.

    Raises:
        KyvvuConfigError: If the tool's sync and async functions have different defaults.
    """
    bodies = [tool._run, tool._arun]
    if isinstance(tool, (StructuredTool, Tool)):
        bodies += [body for body in (tool.func, tool.coroutine) if body is not None]
    defaults: Dict[str, Any] = {}
    for body in bodies:
        by_position = (Parameter.POSITIONAL_ONLY, Parameter.POSITIONAL_OR_KEYWORD)
        parameters = list(signature(body).parameters.items())
        passed = [name for name, parameter in parameters if parameter.kind in by_position][:len(positional)]
        for name, parameter in parameters:
            default = parameter.default
            if name in named or name in passed or default is Parameter.empty:
                continue
            known = defaults.setdefault(name, default)
            if known is not default and known != default:
                raise KyvvuConfigError(
                    f"Tool {tool.name!r} has different defaults for {name!r} in its sync and async functions"
                )
    return {name: default for name, default in defaults.items() if default is not None}


def without_injected(tool: BaseTool, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Return *arguments* without the ones that LangChain injects."""
    visible: Dict[str, Any] = tool._filter_injected_args(arguments)
    # LangChain's filter also drops these two names when they are the tool's own arguments.
    visible.update((name, arguments[name]) for name in ("callbacks", "run_manager") if name in arguments)
    return visible
