"""Tests for KyvvuLangChainHandler (Phase 5 rewrite).

LangChain callbacks run locally; HTTP calls are mocked.

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""
from __future__ import annotations

from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest


from langchain_core.agents import AgentFinish  # noqa: E402
from langchain_core.outputs import LLMResult, Generation  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def handler():
    """Return a KyvvuLangChainHandler wired to a mock runner."""
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler
    from kyvvu_engine.schemas import Action, EvalResult

    kv = Kyvvu(
        api_key="KvKey-test",
        api_url="http://test",
        agent_key="lc-agent",
        agent_id="agent-001",
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    h = KyvvuLangChainHandler(kv)
    return h


def _run_id() -> UUID:
    return uuid4()


# ---------------------------------------------------------------------------
# Instantiation
# ---------------------------------------------------------------------------


def test_handler_instantiates():
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler

    kv = Kyvvu(api_key="KvKey-x", agent_key="bot", agent_id="ag-1")
    h = KyvvuLangChainHandler(kv)
    assert h.kv is kv
    assert h.template.name == "langchain"


def test_raise_error_is_true():
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler

    kv = Kyvvu(api_key="KvKey-x", agent_key="bot", agent_id="ag-1")
    h = KyvvuLangChainHandler(kv)
    assert h.raise_error is True


# ---------------------------------------------------------------------------
# Chain callbacks — task lifecycle
# ---------------------------------------------------------------------------


def test_on_chain_start_top_level_opens_task(handler):
    run = _run_id()
    handler.on_chain_start(
        serialized={"name": "AgentExecutor"},
        inputs={"input": "hello"},
        run_id=run,
        parent_run_id=None,
    )
    handler.kv.runner.evaluate.assert_called()
    handler.kv.runner.record.assert_called()


def test_on_chain_start_sub_chain_does_not_open_task(handler):
    parent = _run_id()
    child = _run_id()
    # Top-level first
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=parent, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # Sub-chain should be silent
    handler.on_chain_start(
        serialized={"name": "Inner"}, inputs={},
        run_id=child, parent_run_id=parent,
    )
    # No additional evaluate for task.start from the sub-chain
    handler.kv.runner.evaluate.assert_not_called()


def test_on_chain_end_closes_task(handler):
    run = _run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=run, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_chain_end(outputs={"output": "done"}, run_id=run, parent_run_id=None)
    handler.kv.runner.end_task.assert_called_once()


def test_on_chain_error_closes_task(handler):
    run = _run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=run, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_chain_error(error=RuntimeError("boom"), run_id=run, parent_run_id=None)
    handler.kv.runner.end_task.assert_called_once()


# ---------------------------------------------------------------------------
# LLM callbacks — step.model
# ---------------------------------------------------------------------------


def test_on_llm_start_evaluates_step(handler):
    parent = _run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=parent, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    llm_run = _run_id()
    handler.on_llm_start(
        serialized={"name": "gpt-4o"},
        prompts=["Hello"],
        run_id=llm_run,
        parent_run_id=parent,
    )
    handler.kv.runner.evaluate.assert_called_once()


def test_on_llm_end_records_step(handler):
    parent = _run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=parent, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    llm_run = _run_id()
    handler.on_llm_start(
        serialized={"name": "gpt-4o"}, prompts=["Hi"],
        run_id=llm_run, parent_run_id=parent,
    )
    handler.kv.runner.reset_mock()

    result = LLMResult(generations=[[Generation(text="Hello!")]])
    handler.on_llm_end(response=result, run_id=llm_run, parent_run_id=parent)
    handler.kv.runner.record.assert_called_once()


def test_on_llm_error_records_failure(handler):
    parent = _run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=parent, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    llm_run = _run_id()
    handler.on_llm_start(
        serialized={"name": "gpt-4o"}, prompts=["Hi"],
        run_id=llm_run, parent_run_id=parent,
    )
    handler.kv.runner.reset_mock()

    handler.on_llm_error(error=RuntimeError("model down"), run_id=llm_run, parent_run_id=parent)
    handler.kv.runner.record.assert_called_once()
    recorded = handler.kv.runner.record.call_args[0][0]
    assert recorded.output["status"] == "failed"


def test_on_chat_model_start_delegates_to_llm_start(handler):
    parent = _run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=parent, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    chat_run = _run_id()
    handler.on_chat_model_start(
        serialized={"name": "ChatOpenAI"},
        messages=[["Hello"]],
        run_id=chat_run,
        parent_run_id=parent,
    )
    handler.kv.runner.evaluate.assert_called_once()


# ---------------------------------------------------------------------------
# Tool callbacks
# ---------------------------------------------------------------------------


def test_on_tool_start_evaluates_step(handler):
    parent = _run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=parent, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    tool_run = _run_id()
    handler.on_tool_start(
        serialized={"name": "search_web"},
        input_str="query",
        run_id=tool_run,
        parent_run_id=parent,
    )
    handler.kv.runner.evaluate.assert_called_once()


def test_on_tool_end_records_step(handler):
    parent = _run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=parent, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    tool_run = _run_id()
    handler.on_tool_start(
        serialized={"name": "search_web"}, input_str="q",
        run_id=tool_run, parent_run_id=parent,
    )
    handler.kv.runner.reset_mock()

    handler.on_tool_end(output="result", run_id=tool_run, parent_run_id=parent)
    handler.kv.runner.record.assert_called_once()


# ---------------------------------------------------------------------------
# Agent callbacks
# ---------------------------------------------------------------------------


def test_on_agent_finish_waits_for_root_chain_end(handler):
    parent = _run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=parent, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    finish = AgentFinish(return_values={"output": "42"}, log="")
    handler.on_agent_finish(finish=finish, run_id=parent, parent_run_id=None)
    handler.kv.runner.end_task.assert_not_called()
    handler.on_chain_end(outputs={"output": "42"}, run_id=parent, parent_run_id=None)
    handler.kv.runner.end_task.assert_called_once()


# ---------------------------------------------------------------------------
# Double-flush guard
# ---------------------------------------------------------------------------


def test_double_flush_guarded(handler):
    """Both on_agent_finish and on_chain_end fire; end_task called once."""
    run = _run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=run, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    finish = AgentFinish(return_values={"output": "42"}, log="")
    handler.on_agent_finish(finish=finish, run_id=run, parent_run_id=None)
    handler.on_chain_end(outputs={"output": "42"}, run_id=run, parent_run_id=None)
    # end_task should only be called once, by the root chain end.
    assert handler.kv.runner.end_task.call_count == 1


# ---------------------------------------------------------------------------
# Template miss
# ---------------------------------------------------------------------------


def test_unknown_event_is_silent(handler):
    """An unmatched event in _match does not raise."""
    parent = _run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=parent, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    from kyvvu_engine.schemas import Action, EvalResult
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # Retriever with no matching template rule — should not crash
    result = handler.match({"event": "on_some_unknown_thing"})
    assert result is None
