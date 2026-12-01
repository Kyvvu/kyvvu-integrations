"""LangChain hands payloads to the engine, which owns trace privacy."""
from uuid import uuid4

import pytest
from conformance.trace_privacy import AGENT_ID, MARKER, TracePlatform
from kyvvu import Kyvvu
from kyvvu_langchain import KyvvuLangChainHandler


@pytest.mark.parametrize('full', [False, True])
def test_langchain_trace_privacy(monkeypatch, tmp_path, full):
    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, full)
        kv = Kyvvu(agent_id=AGENT_ID)
        handler = KyvvuLangChainHandler(kv)
        try:
            root = uuid4()
            handler.on_chain_start(serialized={'name': 'AgentExecutor'}, inputs={'input': MARKER}, run_id=root)
            handler.on_chain_end(outputs={'output': MARKER}, run_id=root)
            assert kv.runner.flush()
            platform.assert_trace(full=full, kinds=['task.start', 'step.message', 'step.message', 'task.end'])
        finally:
            kv.runner.stop()


@pytest.mark.parametrize("handler_type", [KyvvuLangChainHandler])
def test_tool_identity_survives_but_custom_input_name_does_not(monkeypatch, tmp_path, handler_type):
    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, False)
        kv = Kyvvu(agent_id=AGENT_ID)
        handler = handler_type(kv)
        try:
            root, tool = uuid4(), uuid4()
            handler.on_chain_start(serialized={"name": "AgentExecutor"}, inputs={}, run_id=root)
            handler.on_tool_start(serialized={"name": "read_faq"}, input_str=MARKER,
                                  run_id=tool, parent_run_id=root)
            handler.on_tool_end(output=MARKER, run_id=tool)
            handler.on_custom_event(MARKER, {}, run_id=root)
            handler.on_chain_end(outputs={}, run_id=root)
            assert kv.runner.flush()
            names = [step["step_name"] for batch in platform.batches for step in batch["steps"]]
            assert "read_faq" in names
            assert MARKER not in names
        finally:
            kv.runner.stop()
