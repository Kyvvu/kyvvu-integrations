"""Test that the handler is a pure adapter — no register_agent, no HTTP."""
from __future__ import annotations

from unittest.mock import MagicMock, patch
from .conftest import run_id

from kyvvu_engine.schemas import Action, EvalResult


def test_no_register_agent_during_construction():
    """Handler construction does not call register_agent."""
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler

    with patch("urllib.request.urlopen") as mock_open:
        kv = Kyvvu(api_key="KvKey-test", agent_key="bot", agent_id="ag-1")
        mock_runner = MagicMock()
        mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
        kv._runner = mock_runner

        KyvvuLangChainHandler(kv)
        mock_open.assert_not_called()


def test_bring_your_own_identity():
    """Handler works with agent_id supplied at Kyvvu construction time."""
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler

    kv = Kyvvu(api_key="KvKey-test", agent_key="bot", agent_id="ag-byoi-123")
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    h = KyvvuLangChainHandler(kv)

    run = run_id()
    h.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=run, parent_run_id=None,
    )
    intended = h.kv.runner.evaluate.call_args[0][0]
    assert intended.agent_id == "ag-byoi-123"
