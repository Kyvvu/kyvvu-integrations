"""What the shipped example does with decorated functions."""
from __future__ import annotations

from typing import Any

import pytest

from kyvvu import GateDenied, Kyvvu, KyvvuBlockedError


@pytest.fixture
def kv(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.delenv("KV_API_KEY", raising=False)
    monkeypatch.delenv("KV_POLICY_FILE", raising=False)
    client = Kyvvu(api_key="", agent_id="manifests", log_location="none")
    client.start_task()
    yield client
    client.runner.stop()


def call(kv: Any, kind: str, verb: str | None = None, **properties: Any) -> str:
    """Run one decorated function. Return the policy that blocked it, or "" when its body ran."""
    ran = []

    @kv.step(kind=kind, properties=properties, **({"verb": verb} if verb else {}))
    def tool(value: str) -> None:
        ran.append(value)

    try:
        tool("x")
    except KyvvuBlockedError as error:
        assert ran == []
        return next(policy.name for policy in error.result.policies if policy.violated)
    assert ran == ["x"]
    return ""


def approve(kv: Any, answer: bool) -> None:
    @kv.step(kind="step.gate")
    def ask() -> None:
        if not answer:
            raise GateDenied("not approved")

    ask()


@pytest.mark.parametrize(("kind", "verb", "policy"), [
    ("step.resource", "GET", ""), ("step.resource", "POST", ""), ("step.resource", "PATCH", ""),
    ("step.model", None, ""), ("step.message", "POST", ""),
    ("step.resource", "DELETE", "Deleting needs an approval"),
    ("step.exec", None, "Running code needs an approval"),
])
def test_the_example(kv: Any, kind: str, verb: str | None, policy: str) -> None:
    assert call(kv, kind, verb) == policy


def test_an_approval_that_was_denied_does_not_count(kv: Any) -> None:
    with pytest.raises(GateDenied):
        approve(kv, False)
    assert call(kv, "step.exec") == "Running code needs an approval"
    approve(kv, True)
    assert call(kv, "step.exec") == ""
    assert call(kv, "step.resource", "DELETE") == ""


def test_no_sending_after_a_tool_that_is_labelled_as_personal_data(kv: Any) -> None:
    assert call(kv, "step.resource", "GET", data={"classification": "public"}) == ""
    assert call(kv, "step.resource", "POST") == ""
    assert call(kv, "step.resource", "GET", data={"classification": "pii"}) == ""
    assert call(kv, "step.resource", "GET") == ""
    assert call(kv, "step.resource", "POST") == "No sending or creating after reading personal data"


@pytest.mark.parametrize(("kind", "verb"), [("step.resource", "GET"), ("step.model", None)])
def test_a_warning_after_25_calls(kv: Any, kind: str, verb: str | None, recwarn: pytest.WarningsRecorder) -> None:
    for _ in range(25):
        call(kv, kind, verb)
    assert not recwarn.list
    assert call(kv, kind, verb) == ""
    assert "Policy warning" in str(recwarn.pop(UserWarning).message)


def test_a_warning_on_a_step_that_kyvvu_does_not_recognise(kv: Any) -> None:
    with pytest.warns(UserWarning, match="Policy warning"):
        assert call(kv, "step.unknown") == ""
