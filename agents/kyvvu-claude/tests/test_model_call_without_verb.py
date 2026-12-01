"""Claude transcript model calls keep their model details without a verb."""

from kyvvu_engine.schemas import ActionKind

from kyvvu_claude.mapper import make_llm_call_behavior


def test_transcript_model_call_emits_no_verb() -> None:
    behavior = make_llm_call_behavior(
        {"model": "claude-sonnet-4-6", "input_tokens": 12, "output_tokens": 8},
        "task", 2, agent_id="agent",
    )
    assert behavior.kind == ActionKind.step_model
    assert behavior.verb is None
    assert behavior.properties["model"] == "claude-sonnet-4-6"
