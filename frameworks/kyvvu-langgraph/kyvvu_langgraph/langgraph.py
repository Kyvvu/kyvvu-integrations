# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""LangGraph callback integration for Kyvvu.

Extends :class:`KyvvuLangChainHandler` with LangGraph-specific enrichments:

- **Node metadata**: Extracts ``langgraph_node`` from callback metadata and
  includes it in step properties as ``properties.langgraph.node_name``.
- **interrupt() → step.gate**: Maps LangGraph's ``GraphInterrupt`` exception
  to a ``step.gate`` behavior for HITL policies.
- **Tool extraction**: Optionally inspects ``ToolNode`` for declared tools.
- **Thread identifiers**: A root run's ``task.start`` carries
  ``properties.langgraph.thread_id`` (and ``checkpoint_ns`` when LangGraph
  supplies one) from the checkpointer config.

Interrupts and resumption: ``interrupt()`` creates a pending ``step.gate``
without a decision. LangGraph then finishes the root run normally, and the task
stays open. A run resumed with ``Command(resume=...)`` on the same thread
continues that task, in the same process and until the task expires. The
unanswered intent is recorded as abandoned when the task closes. A retained
hard block closes the root task with ``task.error``. A pause from
``interrupt_before`` or ``interrupt_after`` is not visible to a callback: the
task closes there, and the run resumed with ``None`` is a new task.

All LangGraph-specific imports are guarded. The handler degrades gracefully
to pure LangChain behavior when ``langgraph`` is not installed.

Typical usage::

    from kyvvu import Kyvvu
    from kyvvu_langgraph import KyvvuLangGraphHandler

    kv = Kyvvu(api_url="http://...", api_key="KvKey-...", agent_key="bot")
    kv.register_agent(name="Research Agent")

    handler = KyvvuLangGraphHandler(kv)
    graph = build_graph()
    result = graph.invoke({"input": "..."}, config={"callbacks": [handler]})

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""
from __future__ import annotations

import logging
from typing import Any, ClassVar, Dict, List, Optional
from uuid import UUID

from kyvvu import Kyvvu, default_template

from kyvvu_langchain import KyvvuLangChainHandler

logger: logging.Logger = logging.getLogger(__name__)

# Guard LangGraph-specific imports
try:
    from langgraph.errors import GraphInterrupt
    _GRAPH_INTERRUPT_CLS: Optional[type] = GraphInterrupt
except ImportError:
    _GRAPH_INTERRUPT_CLS = None

__all__ = ["KyvvuLangGraphHandler"]


def _extract_langgraph_node(
    metadata: Optional[Dict[str, Any]],
    kwargs: Dict[str, Any],
) -> Optional[str]:
    """Extract the ``langgraph_node`` value from callback metadata.

    LangGraph injects ``langgraph_node`` into the metadata dict passed to
    callback methods. This function checks both the explicit ``metadata``
    kwarg and the top-level ``kwargs`` dict.

    Args:
        metadata: Explicit metadata dict from callback signature.
        kwargs: Additional keyword arguments from callback signature.

    Returns:
        Node name string, or ``None`` when not present.
    """
    if metadata and "langgraph_node" in metadata:
        return str(metadata["langgraph_node"])
    if "metadata" in kwargs and isinstance(kwargs["metadata"], dict):
        inner = kwargs["metadata"]
        if "langgraph_node" in inner:
            return str(inner["langgraph_node"])
    return None


def _is_own_question(error: BaseException) -> bool:
    """Whether every interrupt in *error* is a question that ``approval()`` asked."""
    interrupts = error.args[0] if error.args and isinstance(error.args[0], (list, tuple)) else ()
    return bool(interrupts) and all(
        isinstance(getattr(item, "value", None), dict) and item.value.get("kind") == "kyvvu.approval"
        for item in interrupts
    )


def _extract_thread(
    metadata: Optional[Dict[str, Any]],
    kwargs: Dict[str, Any],
) -> Dict[str, str]:
    """Extract the checkpointer's ``thread_id`` / ``checkpoint_ns``, if any.

    LangGraph copies them from ``config["configurable"]`` into the callback
    metadata. Recording them on ``task.start`` relates the task to its thread.

    Returns:
        ``{"thread_id": ..., "checkpoint_ns": ...}`` with only the keys that
        are present and non-empty; empty when there is no checkpointer thread.
    """
    source = metadata
    if source is None and isinstance(kwargs.get("metadata"), dict):
        source = kwargs["metadata"]
    found: Dict[str, str] = {}
    for key in ("thread_id", "checkpoint_ns"):
        value = (source or {}).get(key)
        if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value):
            found[key] = str(value)
    return found


def _extract_tools_from_graph(graph: Any) -> List[str]:
    """Extract tool names from a LangGraph graph's ToolNode (if present).

    Inspects the graph's node mapping for ``ToolNode`` instances and
    collects the names of their bound tools.

    Args:
        graph: A compiled LangGraph ``StateGraph``.

    Returns:
        Sorted list of tool name strings (may be empty).
    """
    tool_names: List[str] = []
    try:
        nodes = getattr(graph, "nodes", {})
        for node in nodes.values():
            tools = getattr(node, "tools", None) or getattr(
                node, "tools_by_name", {}
            )
            if isinstance(tools, dict):
                tool_names.extend(tools.keys())
            elif isinstance(tools, (list, tuple)):
                for t in tools:
                    name = getattr(t, "name", None) or str(t)
                    tool_names.append(name)
    except Exception as exc:
        logger.debug("KyvvuLangGraphHandler: tool extraction failed: %s", exc)
    return sorted(set(tool_names))


class KyvvuLangGraphHandler(KyvvuLangChainHandler):
    """LangGraph callback handler with graph-specific enrichments.

    Extends :class:`KyvvuLangChainHandler` to:

    1. Inject ``properties.langgraph.node_name`` from callback metadata.
    2. Map ``GraphInterrupt`` to ``step.gate`` (HITL breakpoints).
    3. Optionally auto-extract ``declared_tools`` from a ``ToolNode``.

    The behavioral trace remains flat — no node-transition pseudo-steps.

    Args:
        kyvvu: A configured :class:`~kyvvu.core.Kyvvu` instance.
        template: A :class:`BehaviorTemplate` (replaces the built-in and governs
            both steps and task boundaries), or the default
            :data:`kyvvu.default_template`. ``None`` is refused.
        extract_tools: When ``True`` and a ``graph`` is provided, inspect
            the graph's ``ToolNode`` for bound tools and pass them to
            ``register_agent(declared_tools=[...])``.
        graph: Optional compiled LangGraph graph used for tool extraction.

    Example::

        kv = Kyvvu(api_url="...", api_key="KvKey-...", agent_key="bot")
        kv.register_agent(name="Agent")
        handler = KyvvuLangGraphHandler(kv, extract_tools=True, graph=compiled)
    """

    template_name: str = "langgraph"
    #: LangChain's events plus ``on_interrupt``, the ``step.gate`` recorded
    #: for a ``GraphInterrupt``.
    emitted_events: ClassVar[frozenset[str]] = (
        KyvvuLangChainHandler.emitted_events | {"on_interrupt"}
    )
    template_package: str = "kyvvu_langgraph.templates"
    example_package: str = "kyvvu_langgraph"

    def __init__(
        self,
        kyvvu: "Kyvvu",
        template: object = default_template,
        extract_tools: bool = False,
        graph: Any = None,
        *,
        on_block: str = "error",
    ) -> None:
        """Bind graph callbacks and optionally extract the graph's declared tools.

        ``on_block="ask"`` asks a person before a tool call that is only missing a passed gate,
        as :class:`~kyvvu_langchain.KyvvuLangChainHandler` does.
        """
        super().__init__(kyvvu, template, on_block=on_block)
        self._node_for_run: Dict[str, str] = {}
        # Root run_id -> thread identifiers, held only while its task opens.
        self._thread_for_root: Dict[str, Dict[str, str]] = {}
        if extract_tools and graph is not None:
            tools = _extract_tools_from_graph(graph)
            if tools:
                self.kv.set_declared_tools(tools)
                logger.debug(
                    "KyvvuLangGraphHandler: extracted tools: %s", tools
                )

    # ------------------------------------------------------------------
    # Node metadata capture — store per run_id
    # ------------------------------------------------------------------

    def _capture_node(
        self,
        run_id: UUID,
        metadata: Optional[Dict[str, Any]],
        kwargs: Dict[str, Any],
    ) -> None:
        """Store the langgraph node name for a run_id.

        Args:
            run_id: Callback run identifier.
            metadata: Explicit metadata dict from callback.
            kwargs: Additional callback kwargs.
        """
        node = _extract_langgraph_node(metadata, kwargs)
        if node is not None:
            self._node_for_run[str(run_id)] = node

    # ------------------------------------------------------------------
    # Overridden callbacks — capture node metadata before delegating
    # ------------------------------------------------------------------

    def on_chain_start(
        self,
        serialized: Dict[str, Any],
        inputs: Dict[str, Any],
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> None:
        """Chain start; a root run records its checkpointer thread on ``task.start``.

        Raises:
            KyvvuBlockedError: If the task.start is blocked by policy.
        """
        root = str(run_id)
        if self.opens_task(parent_run_id):
            thread = _extract_thread(metadata, kwargs)
            if thread:
                self._thread_for_root[root] = thread
        try:
            super().on_chain_start(
                serialized, inputs,
                run_id=run_id, parent_run_id=parent_run_id,
                metadata=metadata, **kwargs,
            )
        finally:
            self._thread_for_root.pop(root, None)

    def emit_task_start(
        self,
        context: Dict[str, Any],
        task_id: Optional[str] = None,
        *,
        properties: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Open the task, adding ``properties.langgraph`` thread identifiers."""
        thread = self._thread_for_root.get(task_id or "")
        if thread:
            merged = dict(properties or {})
            langgraph = dict(merged.get("langgraph") or {})
            langgraph.update(thread)
            merged["langgraph"] = langgraph
            properties = merged
        return super().emit_task_start(context, task_id, properties=properties)

    def on_llm_start(
        self,
        serialized: Dict[str, Any],
        prompts: List[str],
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> None:
        """LLM start with node metadata capture.

        Raises:
            KyvvuBlockedError: If the policy engine blocks this LLM call.
        """
        self._capture_node(run_id, metadata, kwargs)
        super().on_llm_start(
            serialized, prompts,
            run_id=run_id, parent_run_id=parent_run_id,
            metadata=metadata, **kwargs,
        )

    def on_chat_model_start(
        self,
        serialized: Dict[str, Any],
        messages: List[List[Any]],
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> None:
        """Chat model start with node metadata capture.

        Raises:
            KyvvuBlockedError: If the policy engine blocks this model call.
        """
        self._capture_node(run_id, metadata, kwargs)
        super().on_chat_model_start(
            serialized, messages,
            run_id=run_id, parent_run_id=parent_run_id,
            metadata=metadata, **kwargs,
        )

    def on_tool_start(
        self,
        serialized: Dict[str, Any],
        input_str: str,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> None:
        """Tool start with node metadata capture.

        Raises:
            KyvvuBlockedError: If the policy engine blocks this tool call.
        """
        self._capture_node(run_id, metadata, kwargs)
        super().on_tool_start(
            serialized, input_str,
            run_id=run_id, parent_run_id=parent_run_id,
            metadata=metadata, **kwargs,
        )

    def on_retriever_start(
        self,
        serialized: Dict[str, Any],
        query: str,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> None:
        """Retriever start with node metadata capture.

        Raises:
            KyvvuBlockedError: If the policy engine blocks this retrieval.
        """
        self._capture_node(run_id, metadata, kwargs)
        super().on_retriever_start(
            serialized, query,
            run_id=run_id, parent_run_id=parent_run_id,
            metadata=metadata, **kwargs,
        )

    # ------------------------------------------------------------------
    # GraphInterrupt → step.gate
    # ------------------------------------------------------------------

    def on_chain_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Intercept ``GraphInterrupt`` and emit ``step.gate`` instead of ``task.error``.

        An interrupt that is Kyvvu's own question records no gate here: ``approval()`` has
        started the gate that waits for its answer. All other errors delegate to the parent.
        """
        if _GRAPH_INTERRUPT_CLS is not None and isinstance(error, _GRAPH_INTERRUPT_CLS):
            self._note_pause(error, run_id, parent_run_id)
            if _is_own_question(error):
                # Kyvvu's own question already has its waiting gate, from approval().
                self._chain_depth.pop(str(run_id), None)
                return
            root_task_id = self.resolve_root(
                str(run_id),
                str(parent_run_id) if parent_run_id else None,
            )
            gate_run_id = f"{run_id}__interrupt_gate"
            context: Dict[str, Any] = {
                "event": self._event("on_interrupt"),
                "name": "interrupt",
                "task_id": root_task_id,
            }
            self.emit_step(context, input_data={"interrupt": str(error)}, step_run_id=gate_run_id)
            # Keep the unanswered question outside evaluated task history.
            # Only a host answer can complete a human gate. The engine holds the
            # open intent, so this handler keeps nothing for the run.
            self.pending_steps.pop(gate_run_id, None)
            self.start_times.pop(gate_run_id, None)
            self._chain_depth.pop(str(run_id), None)
            return

        super().on_chain_error(error, run_id=run_id, parent_run_id=parent_run_id, **kwargs)

    # ------------------------------------------------------------------
    # Node metadata injection into emitted behaviors
    # ------------------------------------------------------------------

    def _inject_node_properties(
        self,
        properties: Dict[str, Any],
        step_run_id: str,
    ) -> Dict[str, Any]:
        """Inject ``langgraph.node_name`` into properties if available.

        Args:
            properties: Template-matched properties dict.
            step_run_id: Run identifier to look up node name.

        Returns:
            Properties dict (possibly enriched with langgraph metadata).
        """
        node = self._node_for_run.get(step_run_id)
        if node is None:
            base = step_run_id.split("__")[0]
            node = self._node_for_run.get(base)
        if node is not None:
            properties = dict(properties)
            properties["langgraph"] = {"node_name": node}
        return properties

    def build_properties(
        self,
        matched: Dict[str, Any],
        context: Dict[str, Any],
        step_run_id: str,
    ) -> Dict[str, Any]:
        """Inject ``langgraph.node_name`` into the step properties.

        Composes with the LangChain base hook (which forwards framework tags
        and a tool's ``metadata["kyvvu"]`` self-declaration) and then adds the
        LangGraph node name, so all enrichments are present *before* policy
        evaluation (and therefore visible to policy rules).
        """
        props = super().build_properties(matched, context, step_run_id)
        return self._inject_node_properties(props, step_run_id)
