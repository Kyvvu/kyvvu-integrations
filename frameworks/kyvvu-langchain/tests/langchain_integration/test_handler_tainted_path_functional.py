"""Functional tainted-path enforcement through the real engine.

These tests wire a REAL ``KyvvuRunner`` (zero-I/O, policies pre-loaded — no
network) as the decorator integration runner and drive the LangChain handler exactly as it runs
in production. No mock runner: the actual ``PolicyEngine`` evaluates each step
against the ``tainted_path_block`` policy, and the runner raises
``KyvvuBlockedError`` on ``Action.block``, which the handler propagates.

Policy shape (rule params) is sourced from:
  * kyvvu-engine/tests/rules/test_path_rules.py (the load_policies dict schema),
  * experiments/video-demo/policies/governed-demo.yaml (the real demo policy:
    financial read → block external send).

WHY the allow-contrast test matters
-----------------------------------
A passing "block" test *alone* proves nothing about Phase 1: a send could be
blocked for the wrong reason (e.g. any read tainting any write). The contrast
test runs the identical flow but WITHOUT the ``kyvvu`` metadata on the read.
Because the taint filter keys on ``data.classification == financial`` — a value
that only exists in properties if Phase 1 forwarded the tool's
``metadata['kyvvu']`` — the send is ALLOWED. The delta between the two tests is
exactly the metadata forwarding, so the block genuinely depends on Phase 1.
"""
from __future__ import annotations

import time
from uuid import uuid4

import pytest

from kyvvu.exceptions import KyvvuBlockedError


# Mirrors experiments/video-demo/policies/governed-demo.yaml, expressed as the
# load_policies() dict from kyvvu-engine/tests/rules/test_path_rules.py.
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
    """Build a LangChain handler backed by a real, policy-loaded KyvvuRunner."""
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler
    from kyvvu_engine import KyvvuRunner

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="governed-demo-agent", agent_id="agent-001",
        risk_classification="high",
        read_only_tools=["get_invoice"],  # type: ignore[call-arg]
    )
    runner = KyvvuRunner(kv._settings)
    # Load policies directly into the engine and mark the cache fresh so the
    # runner never attempts a network fetch (_ensure_policies() honours TTL).
    runner._engine.load_policies([_TAINTED_PATH_POLICY])
    runner._policies_loaded_at = time.monotonic()
    runner._last_fetch_succeeded = True
    kv._runner = runner
    return KyvvuLangChainHandler(kv)


def test_financial_read_blocks_external_send() -> None:
    """Financial invoice read (via metadata) taints the path → send is blocked."""
    h = _make_handler()
    root = uuid4()
    h.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root, parent_run_id=None)

    invoice = uuid4()
    # The financial classification comes from the forwarded metadata, NOT the
    # built-in template (which only sets target.resource_type).
    h.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="INV-42",
        run_id=invoice, parent_run_id=root,
        metadata={"kyvvu": {"data": {"classification": "financial"}}},
    )
    # on_tool_end RECORDS the taint into the engine's task history.
    h.on_tool_end(output="INV-42 total 1000 EUR", run_id=invoice, parent_run_id=root)

    send = uuid4()
    with pytest.raises(KyvvuBlockedError):
        h.on_tool_start(
            serialized={"name": "send_email"}, input_str="to:external@x.com",
            run_id=send, parent_run_id=root,
        )


def test_benign_read_allows_external_send() -> None:
    """Identical flow WITHOUT financial metadata → send is allowed (contrast)."""
    h = _make_handler()
    root = uuid4()
    h.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root, parent_run_id=None)

    invoice = uuid4()
    # No kyvvu metadata → no data.classification → path is NOT tainted.
    h.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="INV-42",
        run_id=invoice, parent_run_id=root,
    )
    h.on_tool_end(output="INV-42 total 1000 EUR", run_id=invoice, parent_run_id=root)

    send = uuid4()
    # Must NOT raise — the only difference from the block test is the metadata.
    h.on_tool_start(
        serialized={"name": "send_email"}, input_str="to:external@x.com",
        run_id=send, parent_run_id=root,
    )
    h.on_tool_end(output="sent", run_id=send, parent_run_id=root)
