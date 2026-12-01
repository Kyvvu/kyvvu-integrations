"""LangChain handler export valid AAG traces from real callbacks."""

from __future__ import annotations

import re
import subprocess
import sys
from copy import deepcopy
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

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


def test_langchain_callbacks_export_an_aag_conforming_model_step() -> None:
    from kyvvu_langchain import KyvvuLangChainHandler
    from langchain_core.language_models.fake import FakeListLLM
    from langchain_core.runnables import RunnableLambda

    client, sink = _client()
    handler = KyvvuLangChainHandler(client)
    assert type(handler).__module__.startswith("kyvvu_langchain")
    chain = RunnableLambda(lambda request: request["question"]) | FakeListLLM(responses=["four"])
    assert chain.invoke({"question": "two plus two"}, config={"callbacks": [handler]}) == "four"

    kinds = {step["kind"] for batch in sink.batches for step in batch["steps"]}
    assert {"task.start", "step.model", "task.end"} <= kinds
    check_batches(sink.batches)


def test_default_handler_templates_are_loaded_from_the_integration_package() -> None:
    from kyvvu_langchain import KyvvuLangChainHandler

    client, _ = _client()
    for handler_type in (KyvvuLangChainHandler,):
        handler = handler_type(client)
        assert handler.template_package.startswith("kyvvu_langchain")
        template = resources.files(handler.template_package) / f"{handler.template_name}.template.yaml"
        assert template.is_file()
        assert template.read_text(encoding="utf-8")


def test_missing_langchain_dependency_points_to_the_integration_package() -> None:
    probe = (
        "import sys\n"
        "sys.modules['langchain_core'] = None\n"
        "sys.modules['langchain'] = None\n"
        "try:\n"
        "    from kyvvu_langchain import KyvvuLangChainHandler\n"
        "except ImportError as exc:\n"
        "    print(exc)\n"
        "else:\n"
        "    raise AssertionError('handler imported without langchain-core')\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed interpreter and constant probe
        [sys.executable, "-c", probe], cwd=ROOT, capture_output=True, text=True, check=True,
    )
    assert re.search(r"pip install\s+['\"]?kyvvu-langchain\b", result.stdout)
    assert "kyvvu[langchain]" not in result.stdout
