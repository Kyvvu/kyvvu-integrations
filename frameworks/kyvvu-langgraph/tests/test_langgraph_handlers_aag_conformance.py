"""LangGraph handler export valid AAG traces from real callbacks."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, TypedDict

from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings

from conformance.aag import check_batches

ROOT = Path(__file__).resolve().parents[3]


@dataclass
class BatchSink:
    runs_inline: bool = True
    batches: list[dict[str, Any]] = field(default_factory=list)

    def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
        self.batches.append({"agent_id": agent_id, "task_id": task_id, "steps": deepcopy(steps)})
        return True


def _client() -> tuple[Kyvvu, BatchSink]:
    client = Kyvvu(
        agent_id="langchain-conformance-agent",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
    )
    sink = BatchSink()
    client.runner._exporters.append(sink)
    return client, sink


class QuestionState(TypedDict):
    question: str
    answer: str


def test_langgraph_callbacks_export_an_aag_conforming_node_step() -> None:
    from kyvvu_langchain import KyvvuLangChainHandler
    from kyvvu_langgraph import KyvvuLangGraphHandler
    from langchain_core.language_models.fake import FakeListLLM
    from langchain_core.runnables import RunnableConfig
    from langgraph.graph import END, START, StateGraph

    assert issubclass(KyvvuLangGraphHandler, KyvvuLangChainHandler)
    client, sink = _client()
    handler = KyvvuLangGraphHandler(client)
    assert type(handler).__module__.startswith("kyvvu_langgraph")
    model = FakeListLLM(responses=["four"])

    def answer(state: QuestionState, config: RunnableConfig) -> dict[str, str]:
        return {"answer": model.invoke(state["question"], config=config)}

    graph = StateGraph(QuestionState)
    graph.add_node("answer", answer)
    graph.add_edge(START, "answer")
    graph.add_edge("answer", END)
    result = graph.compile().invoke({"question": "two plus two"}, config={"callbacks": [handler]})
    assert result["answer"] == "four"

    steps = [step for batch in sink.batches for step in batch["steps"]]
    assert {"task.start", "step.model", "task.end"} <= {step["kind"] for step in steps}
    assert any(
        step.get("properties", {}).get("langgraph", {}).get("node_name") == "answer"
        for step in steps if step["kind"] == "step.model"
    )
    check_batches(sink.batches)


def test_default_handler_templates_are_loaded_from_the_integration_package() -> None:
    from kyvvu_langgraph import KyvvuLangGraphHandler

    client, _ = _client()
    for handler_type in (KyvvuLangGraphHandler,):
        handler = handler_type(client)
        assert handler.template_package.startswith("kyvvu_langgraph")
        template = resources.files(handler.template_package) / f"{handler.template_name}.template.yaml"
        assert template.is_file()
        assert template.read_text(encoding="utf-8")
