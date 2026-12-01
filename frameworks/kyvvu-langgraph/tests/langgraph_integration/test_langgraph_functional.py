"""Functional tainted-path enforcement through KyvvuLangGraphHandler (#285).

Same block/allow scenarios as the LangChain functional test, but driven through
the flagship LangGraph handler with a REAL ``KyvvuRunner`` (policies pre-loaded,
zero network I/O). Proves the LangGraph/``create_agent`` path enforces on
metadata-derived taint — the block flows through Phase 1's metadata forwarding,
and a natural ``langgraph_node`` rides along without changing the decision.

WHY the allow-contrast test matters
-----------------------------------
The block test alone could pass for the wrong reason. The contrast test is the
identical flow minus the ``kyvvu`` metadata; since the taint filter keys on
``data.classification == financial`` (only present when Phase 1 forwards the
tool's ``metadata['kyvvu']``), the send is ALLOWED. The block therefore
genuinely depends on the metadata forwarding, not on read→send ordering alone.
"""
from __future__ import annotations

import time
from uuid import uuid4

import pytest

from kyvvu.exceptions import KyvvuBlockedError


_TAINTED_PATH_POLICY = {
    "id": 1,
    "name": "Block external send after financial invoice read",
    "enforcement_point": "step_execution",
    "rule_type": "tainted_path_block",
    "params": {
        "taint_kind": "step.resource",
        "taint_verb": "GET",
        "taint_property_filter": {"data.classification": "financial"},
        "target_kinds": ["step.resource"],
        "target_verb": "POST",
    },
    "severity": "critical",
    "enabled": True,
    "agent_id": None,
    "risk_classification": None,
}


def _make_handler():  # type: ignore[no-untyped-def]
    """Build a LangGraph handler backed by a real, policy-loaded KyvvuRunner."""
    from kyvvu import Kyvvu
    from kyvvu_langgraph import KyvvuLangGraphHandler
    from kyvvu_engine import KyvvuRunner

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="governed-demo-agent", agent_id="agent-lg-001",
        risk_classification="high",
        read_only_tools=["get_invoice"],  # type: ignore[call-arg]
    )
    runner = KyvvuRunner(kv._settings)
    runner._engine.load_policies([_TAINTED_PATH_POLICY])
    runner._policies_loaded_at = time.monotonic()
    runner._last_fetch_succeeded = True
    kv._runner = runner
    return KyvvuLangGraphHandler(kv)


def test_langgraph_financial_read_blocks_external_send() -> None:
    """Financial read (via metadata) taints path → LangGraph blocks the send."""
    h = _make_handler()
    root = uuid4()
    h.on_chain_start(serialized={"name": "Graph"}, inputs={}, run_id=root, parent_run_id=None)

    invoice = uuid4()
    h.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="INV-42",
        run_id=invoice, parent_run_id=root,
        metadata={
            "kyvvu": {"data": {"classification": "financial"}},
            "langgraph_node": "tools",
        },
    )
    h.on_tool_end(output="INV-42 total 1000 EUR", run_id=invoice, parent_run_id=root)

    send = uuid4()
    with pytest.raises(KyvvuBlockedError):
        h.on_tool_start(
            serialized={"name": "send_email"}, input_str="to:external@x.com",
            run_id=send, parent_run_id=root,
            metadata={"langgraph_node": "tools"},
        )


def test_langgraph_benign_read_allows_external_send() -> None:
    """Identical LangGraph flow WITHOUT financial metadata → send allowed."""
    h = _make_handler()
    root = uuid4()
    h.on_chain_start(serialized={"name": "Graph"}, inputs={}, run_id=root, parent_run_id=None)

    invoice = uuid4()
    h.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="INV-42",
        run_id=invoice, parent_run_id=root,
        metadata={"langgraph_node": "tools"},
    )
    h.on_tool_end(output="INV-42 total 1000 EUR", run_id=invoice, parent_run_id=root)

    send = uuid4()
    h.on_tool_start(
        serialized={"name": "send_email"}, input_str="to:external@x.com",
        run_id=send, parent_run_id=root,
        metadata={"langgraph_node": "tools"},
    )
    h.on_tool_end(output="sent", run_id=send, parent_run_id=root)
