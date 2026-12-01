"""LangGraph callback model calls carry no HTTP verb."""

from langchain_core.outputs import Generation, LLMResult

from .conftest import run_id


def test_langgraph_model_call_emits_no_verb(handler) -> None:
    root = run_id()
    model = run_id()
    handler.on_chain_start(serialized={"name": "Graph"}, inputs={}, run_id=root, parent_run_id=None)
    handler.kv.runner.reset_mock()

    handler.on_llm_start(
        serialized={"name": "gpt-4o"}, prompts=["hello"], run_id=model,
        parent_run_id=root, metadata={"langgraph_node": "writer"},
    )
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="reply")]]),
        run_id=model, parent_run_id=root,
    )

    intended = handler.kv.runner.evaluate.call_args.args[0]
    completed = handler.kv.runner.record.call_args.args[0]
    assert intended.kind.value == "step.model"
    assert intended.verb is None
    assert completed.verb is None
