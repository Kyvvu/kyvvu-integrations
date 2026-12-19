"""Captured framework values come from the engine's public API."""

from __future__ import annotations

import ast
import datetime as dt
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from kyvvu import Action, ActionKind, EvalResult, FrameworkAdapter, Kyvvu
from kyvvu_langchain import KyvvuLangChainHandler


ROOT = Path(__file__).resolve().parents[3]
SDK_PACKAGE = ROOT / "frameworks/kyvvu-decorator/kyvvu"
CONSUMER_PACKAGES = (
    SDK_PACKAGE,
    ROOT / "frameworks/kyvvu-langchain/kyvvu_langchain",
    ROOT / "frameworks/kyvvu-crewai/kyvvu_crewai",
)
RETIRED_MODULES = {"_capture", "_limits"}
RETIRED_IMPORTS = {f"kyvvu.{name}" for name in RETIRED_MODULES}


@pytest.mark.parametrize("module_name", ["_capture.py", "_limits.py"])
def test_sdk_has_no_retired_capture_module(module_name: str) -> None:
    assert not (SDK_PACKAGE / module_name).exists()


def _imports_retired_sdk_capture(node: ast.AST, *, within_sdk: bool) -> bool:
    if isinstance(node, ast.Import):
        return any(alias.name in RETIRED_IMPORTS for alias in node.names)
    if not isinstance(node, ast.ImportFrom):
        return False
    if node.level == 0:
        return node.module in RETIRED_IMPORTS or (
            node.module == "kyvvu" and any(alias.name in RETIRED_MODULES for alias in node.names)
        )
    return within_sdk and (
        node.module in RETIRED_MODULES or (
            node.module is None and any(alias.name in RETIRED_MODULES for alias in node.names)
        )
    )


def test_capture_consumers_do_not_import_retired_sdk_modules() -> None:
    old_imports: list[str] = []
    for package in CONSUMER_PACKAGES:
        for source in package.rglob("*.py"):
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                if _imports_retired_sdk_capture(node, within_sdk=source.is_relative_to(SDK_PACKAGE)):
                    old_imports.append(f"{source.relative_to(ROOT)}:{node.lineno}")
    assert old_imports == [], "retired capture imports: " + ", ".join(old_imports)


def _client(agent_id: str) -> tuple[Kyvvu, MagicMock]:
    client = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="agent", agent_id=agent_id)
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    client._runner = runner
    return client, runner


def test_client_and_framework_callbacks_preserve_captured_values_after_migration() -> None:
    client, runner = _client("agent-1")
    when = dt.date(2026, 1, 2)
    assert client.capture_value({"when": when, "score": float("nan")}) == {
        "when": "2026-01-02", "score": "NaN",
    }
    assert client.capture_payload({"when": when}) == {"when": "2026-01-02"}
    assert client.capture_step_name("line\n") == "line�"
    assert client.compliant_task_id("thread/42") == "x-23d1fa5d5e41d7c3bde5c5429d11e314"
    assert client.compliant_action_id("toolu 1") == "x-d0898d083bb2783fda58ce282ccb434c"

    adapter = FrameworkAdapter(client)
    task_id = adapter.emit_task_start({"event": "on_chain_start", "name": "graph"}, task_id="thread/42")
    assert task_id == "x-23d1fa5d5e41d7c3bde5c5429d11e314"
    client.add_step(ActionKind.step_model, "direct", input={"when": when})
    assert runner.record.call_args_list[-1].args[0].input == {"when": "2026-01-02"}

    adapter.emit_step(
        {"event": "on_llm_start", "kind": "step.model", "name": "model\n", "task_id": task_id},
        input_data={"when": when}, step_run_id="toolu 1",
    )
    evaluated = runner.evaluate.call_args_list[-1].args[0]
    assert evaluated.input == {"when": "2026-01-02"}
    assert evaluated.action_id == "x-d0898d083bb2783fda58ce282ccb434c"
    assert "\n" not in evaluated.step_name
    client.end_task(task_id)

    langchain_client, langchain_runner = _client("agent-2")
    handler = KyvvuLangChainHandler(langchain_client)
    handler.on_chain_start({"name": "Agent\n"}, {"when": when}, run_id=uuid4())
    started = [
        call.args[0] for call in langchain_runner.evaluate.call_args_list
        if call.args[0].kind is ActionKind.task_start
    ]
    assert started and "\n" not in started[0].step_name
    messages = [
        call.args[0] for call in langchain_runner.evaluate.call_args_list
        if call.args[0].kind is ActionKind.step_message
    ]
    assert any(message.input == {"inputs": {"when": "2026-01-02"}} for message in messages)

    # A matching copy in the decorator integration could produce these outputs too. The package
    # boundary is part of the guarantee, alongside the import check above.
    assert not (SDK_PACKAGE / "_capture.py").exists()
