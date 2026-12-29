"""The pinned engine policy cases, replayed through ``KyvvuMiddleware`` around real tool and model calls."""
from pathlib import Path

import pytest
from kyvvu_integration_tests.conformance import check_case
from kyvvu_integration_tests.engine_source import engine_source
from kyvvu_integration_tests.host_conformance import callbacks, middleware
from kyvvu_integration_tests.verification import conformance_results
from kyvvu_langchain.middleware import KyvvuMiddleware

ROOT = Path(__file__).resolve().parents[3]


def case(name: str) -> Path:
    return engine_source(ROOT) / "conformance/policies" / name


def test_every_pinned_case_passes_or_says_why_it_does_not_apply():
    results = conformance_results(ROOT, middleware)
    assert not {name: result for name, result in results.items() if result.startswith("failed:")}
    passed = [name for name, result in results.items() if result.startswith("passed")]
    by_handler = conformance_results(ROOT, callbacks)
    # The middleware replays every case that the callback handler replays, except a recorded task boundary.
    skipped = {
        name for name, result in by_handler.items()
        if result.startswith("passed") and not results[name].startswith("passed")
    }
    assert all("task boundary" in results[name] for name in skipped), skipped
    assert len(passed) >= 35, results


def test_a_block_stops_the_tool_body_and_raises_the_block():
    evidence = middleware(case("current_is/decisions.yaml"))
    check_case(case("current_is/decisions.yaml"), evidence)
    decisions = [(item.decision, item.body_executed) for item in evidence.observations]
    assert decisions == [("allow", True), ("block", False)]
    assert evidence.observations[-1].native_exception.endswith("KyvvuBlockedError")
    assert [(step["kind"], step["output"]["status"]) for step in evidence.exported] == [
        ("step.model", "success"), ("step.exec", "blocked"),
    ]


@pytest.mark.parametrize("hook", ["wrap_tool_call", "wrap_model_call"])
def test_a_case_crosses_the_hooks_of_the_middleware(monkeypatch, hook):
    def unavailable(*args, **kwargs):
        raise RuntimeError("middleware hook unavailable")

    monkeypatch.setattr(KyvvuMiddleware, hook, unavailable)
    with pytest.raises(RuntimeError, match="middleware hook unavailable"):
        middleware(case("current_is/decisions.yaml"))


def test_pending_and_gated_cases_reach_the_tool_through_the_middleware():
    for name in ("execution_max_steps/parallel-pair.yaml", "step_requires_gate/bound-action.yaml",
                 "step_requires_gate/bound-parallel.yaml"):
        evidence = middleware(case(name))
        assert evidence.not_applicable is None
        check_case(case(name), evidence)
        assert any(item.body_executed for item in evidence.observations)
