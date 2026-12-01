"""LangChain model callbacks preserve the invoked model and known provider."""

from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4


from kyvvu_engine.schemas import Action, EvalResult

from kyvvu import Kyvvu
from kyvvu_langgraph import KyvvuLangGraphHandler


def _evaluate_model(
    handler, *, metadata=None, callback: str = "on_llm_start",
    model_kwargs: dict[str, object] | None = None,
):  # type: ignore[no-untyped-def]
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    options = {
        "serialized": {
            "name": "ChatOpenAI",
            "kwargs": {"model_name": "gpt-4o", **(model_kwargs or {})},
        },
        "run_id": uuid4(),
        "parent_run_id": root,
        "metadata": metadata,
    }
    if callback == "on_chat_model_start":
        handler.on_chat_model_start(messages=[["hello"]], **options)
    else:
        handler.on_llm_start(prompts=["hello"], **options)
    return handler.kv.runner.evaluate.call_args.args[0]


def test_langgraph_model_callback_keeps_provider_and_node_metadata() -> None:
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="graph-agent", agent_id="agent-graph",
    )
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    handler = KyvvuLangGraphHandler(kv)

    step = _evaluate_model(handler, metadata={
        "ls_provider": "openai", "langgraph_node": "planner",
    })
    assert step.properties["model"] == "gpt-4o"
    assert step.properties["provider"] == "openai"
    assert step.properties["langgraph"]["node_name"] == "planner"
