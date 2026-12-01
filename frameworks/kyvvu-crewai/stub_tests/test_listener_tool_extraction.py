"""Verify extract_tools=True populates declared_tools from crew agents."""
from __future__ import annotations

from unittest.mock import MagicMock

from kyvvu_engine.schemas import Action, EvalResult


def test_extract_tools_from_crew_agents() -> None:
    """extract_tools=True with crew containing agents populates declared_tools."""
    from kyvvu import Kyvvu
    from kyvvu_crewai import KyvvuCrewAIListener

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="crewai-agent", agent_id="agent-tools-001",
        risk_classification="high",
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    tool_a = MagicMock()
    tool_a.name = "search_web"
    tool_b = MagicMock()
    tool_b.name = "summarize_text"

    agent1 = MagicMock()
    agent1.tools = [tool_a]
    agent2 = MagicMock()
    agent2.tools = [tool_b]

    crew = MagicMock()
    crew.agents = [agent1, agent2]

    KyvvuCrewAIListener(kv, extract_tools=True, crew=crew)

    assert kv._declared_tools == ["search_web", "summarize_text"]


def test_no_extraction_without_flag() -> None:
    """extract_tools=False (default) does not populate declared_tools."""
    from kyvvu import Kyvvu
    from kyvvu_crewai import KyvvuCrewAIListener

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="crewai-agent", agent_id="agent-tools-002",
        risk_classification="high",
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    crew = MagicMock()
    crew.agents = [MagicMock()]

    KyvvuCrewAIListener(kv, crew=crew)

    assert kv._declared_tools is None


def test_extraction_without_crew_is_noop() -> None:
    """extract_tools=True but no crew -> no error, no tools."""
    from kyvvu import Kyvvu
    from kyvvu_crewai import KyvvuCrewAIListener

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="crewai-agent", agent_id="agent-tools-003",
        risk_classification="high",
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    KyvvuCrewAIListener(kv, extract_tools=True)

    assert kv._declared_tools is None


def test_deduplicates_tools() -> None:
    """Duplicate tool names across agents are deduplicated."""
    from kyvvu import Kyvvu
    from kyvvu_crewai import KyvvuCrewAIListener

    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test",
        agent_key="crewai-agent", agent_id="agent-tools-004",
        risk_classification="high",
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    tool = MagicMock()
    tool.name = "search_web"

    agent1 = MagicMock()
    agent1.tools = [tool]
    agent2 = MagicMock()
    agent2.tools = [tool]

    crew = MagicMock()
    crew.agents = [agent1, agent2]

    KyvvuCrewAIListener(kv, extract_tools=True, crew=crew)

    assert kv._declared_tools == ["search_web"]
