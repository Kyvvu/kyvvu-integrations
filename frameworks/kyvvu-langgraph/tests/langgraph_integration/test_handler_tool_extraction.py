"""Verify extract_tools=True populates declared_tools from graph ToolNode."""
from __future__ import annotations

from unittest.mock import MagicMock

from kyvvu_engine.schemas import Action, EvalResult


def test_extract_tools_from_tool_node() -> None:
    """extract_tools=True with a graph containing ToolNode populates declared_tools."""
    from kyvvu import Kyvvu
    from kyvvu_langgraph import KyvvuLangGraphHandler

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="lg-agent", agent_id="agent-tools-001",
        risk_classification="high",
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    # Mock graph with ToolNode containing tools
    tool_a = MagicMock()
    tool_a.name = "search_web"
    tool_b = MagicMock()
    tool_b.name = "calculator"

    tool_node = MagicMock()
    tool_node.tools = [tool_a, tool_b]

    graph = MagicMock()
    graph.nodes = {"tools": tool_node, "agent": MagicMock(spec=[])}

    KyvvuLangGraphHandler(kv, extract_tools=True, graph=graph)

    assert kv._declared_tools == ["calculator", "search_web"]


def test_extract_tools_from_tools_by_name() -> None:
    """Tools extracted from tools_by_name dict."""
    from kyvvu import Kyvvu
    from kyvvu_langgraph import KyvvuLangGraphHandler

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="lg-agent", agent_id="agent-tools-002",
        risk_classification="high",
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    tool_node = MagicMock(spec=[])
    tool_node.tools = None
    tool_node.tools_by_name = {"alpha": MagicMock(), "beta": MagicMock()}

    graph = MagicMock()
    graph.nodes = {"tools": tool_node}

    KyvvuLangGraphHandler(kv, extract_tools=True, graph=graph)

    assert kv._declared_tools == ["alpha", "beta"]


def test_no_extraction_without_flag() -> None:
    """extract_tools=False (default) does not populate declared_tools."""
    from kyvvu import Kyvvu
    from kyvvu_langgraph import KyvvuLangGraphHandler

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="lg-agent", agent_id="agent-tools-003",
        risk_classification="high",
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    graph = MagicMock()
    graph.nodes = {"tools": MagicMock()}

    KyvvuLangGraphHandler(kv, graph=graph)

    assert kv._declared_tools is None


def test_extraction_without_graph_is_noop() -> None:
    """extract_tools=True but no graph → no error, no tools."""
    from kyvvu import Kyvvu
    from kyvvu_langgraph import KyvvuLangGraphHandler

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="lg-agent", agent_id="agent-tools-004",
        risk_classification="high",
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    KyvvuLangGraphHandler(kv, extract_tools=True)

    assert kv._declared_tools is None
