"""The policy sees validated arguments of the real tool."""
from contextlib import suppress
from contextvars import Context
from typing import Annotated, Any
from uuid import uuid4

import pytest
from kyvvu import KyvvuBlockedError
from kyvvu_integration_tests.enforcement import check_validator
from kyvvu_integration_tests.recovery import setup
from kyvvu_langchain import _dispatch
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.tools import InjectedToolArg, tool
from pydantic import BeforeValidator


@pytest.mark.parametrize('async_call', [False, True])
def test_validator_cannot_replace_authorized_arguments(async_call):
    check_validator(False, async_call)


@pytest.mark.parametrize('model_ids', [False, True])
def test_parallel_children_have_distinct_call_ids(model_ids):
    from kyvvu_integration_tests.enforcement import check_parallel_call_ids
    check_parallel_call_ids(False, model_ids)


@pytest.mark.parametrize('async_call', [False, True])
def test_oversized_final_arguments(async_call):
    check_validator(False, async_call, oversized=True)


def test_validated_approval_window():
    from kyvvu_integration_tests.enforcement import check_validated_approval_window
    check_validated_approval_window(False)


def nested(value: str) -> Any:
    return value if len(value) > 70 else [nested(value + "x")]


OBJECT = object()


@pytest.mark.parametrize(("first", "second", "same"), [
    ({"to": {"name": "alice", "iban": 1}, "note": ""}, {"note": "", "to": {"iban": 1, "name": "alice"}}, True),
    ({"to": "alice", "account": object()}, {"to": "alice", "account": object()}, True),
    ({"to": "alice", "account": {(1, 2): ""}}, {"to": "alice", "account": {(1, 2): ""}}, True),
    ({"to": "alice", "account": "1"}, {"to": "alice", "account": "2"}, False),
    ({"to": "alice", "callbacks": "1"}, {"to": "alice", "callbacks": "2"}, False),
    ({"to": "alice\ud800"}, {"to": "alice\ufffd"}, False),
    ({"to": 2 ** 53 + 1}, {"to": str(2 ** 53 + 1)}, False),
    ({"to": 1}, {"to": True}, False),
    ({"to": nested("a")}, {"to": nested("b")}, False),
    ("{'to': 'alice'}", {"to": "alice"}, False),
    ({"to": OBJECT}, {"to": OBJECT}, False),
])
def test_a_retry_sends_the_same_arguments(first, second, same):
    kv, handler, _ = setup(False, approval=True, approval_window=None)
    paid = []

    @tool
    def pay(
        to: Any, note: str = "", callbacks: Any = None, account: Annotated[Any, InjectedToolArg] = None,
    ) -> None:
        """Pay someone."""
        paid.append(to)

    def agent(_: None, config: RunnableConfig) -> None:
        kv.add_step("step.gate", "gate", output={"decision": "pass"}, properties={
            "kind": "human", "approves": "call-1",
        })
        for request in (first, second):
            with suppress(KyvvuBlockedError):
                pay.run(request, tool_call_id="call-1", callbacks=config["callbacks"])

    try:
        RunnableLambda(agent).invoke(None, {"callbacks": [handler]})
        assert len(paid) == 1 + same
    finally:
        kv.runner.stop()


def test_a_retry_may_get_other_generated_values():
    def add_id(to: list[str]) -> list[str]:
        to.append(str(uuid4()))
        return to

    kv, handler, _ = setup(False, approval=True, approval_window=None)
    paid = []

    @tool
    def pay(to: Annotated[list[str], BeforeValidator(add_id)]) -> None:
        """Pay someone."""
        paid.append(to[0])

    def agent(_: None, config: RunnableConfig) -> None:
        kv.add_step("step.gate", "gate", output={"decision": "pass"}, properties={
            "kind": "human", "approves": "call-1",
        })
        for _ in range(2):
            pay.run({"to": ["alice"]}, tool_call_id="call-1", callbacks=config["callbacks"])

    try:
        RunnableLambda(agent).invoke(None, {"callbacks": [handler]})
        assert paid == ["alice", "alice"]
    finally:
        kv.runner.stop()


def test_the_request_digest_names_the_tool_and_needs_json(monkeypatch):
    alice, cycle = {"to": "alice"}, {}
    cycle["to"] = cycle
    pay, refund = (tool(name, description="Move money.")(lambda to: to) for name in ("pay", "refund"))
    assert _dispatch.request_digest(pay, alice) != _dispatch.request_digest(refund, alice)
    assert _dispatch.request_digest(pay, cycle) is None
    monkeypatch.delattr(_dispatch, "request_digest")
    assert Context().run(pay.invoke, alice) == "alice", "a call without a handler needs no digest"
