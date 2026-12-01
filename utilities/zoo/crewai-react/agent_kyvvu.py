"""CrewAI ReAct-style agent with Kyvvu instrumentation.

Single agent with search and calculate tools, sequential process.
Comparable to zoo/langgraph-react.

Usage:
    export KV_API_KEY=KvKey-...
    export OPENAI_API_KEY=sk-...
    python agent_kyvvu.py
"""
from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from crewai import Agent, Crew, Process, Task
from crewai.tools import tool
from kyvvu import Kyvvu, RiskClassification
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_crewai import KyvvuCrewAIListener

# -- Tools --------------------------------------------------------------------


@tool
def search(query: str) -> str:
    """Search for information on a topic."""
    responses = {
        "capital of france": "The capital of France is Paris.",
        "population of paris": "The population of Paris is approximately 2.1 million.",
        "gdpr": "GDPR is the General Data Protection Regulation of the EU.",
    }
    for key, val in responses.items():
        if key in query.lower():
            return val
    return f"No results found for: {query}"


@tool
def calculate(expression: str) -> str:
    """Evaluate a mathematical expression. Only supports simple arithmetic."""
    try:
        allowed = set("0123456789+-*/.() ")
        if not all(c in allowed for c in expression):
            return "Error: only arithmetic expressions are supported."
        result = eval(expression)  # noqa: S307
        return str(result)
    except Exception as exc:
        return f"Error: {exc}"


# -- Agent --------------------------------------------------------------------

assistant = Agent(
    role="Assistant",
    goal="Answer questions accurately using the available tools",
    backstory="You are a helpful research assistant with access to search and calculation tools.",
    tools=[search, calculate],
    verbose=True,
)

# -- Kyvvu setup --------------------------------------------------------------

kv = Kyvvu(
    api_url=os.environ.get("KV_API_URL", "http://localhost:8000"),
    api_key=os.environ["KV_API_KEY"],
    agent_key="zoo-crewai-react",
    risk_classification=RiskClassification.MINIMAL,
    read_only_tools=['search', 'calculate'],
)
kv.register_agent(
    name="Zoo: CrewAI ReAct",
    purpose="Test agent — single CrewAI agent with search and calculate tools.",
    declared_tools=["search", "calculate"],
)

# -- Crew + Listener (created once) -------------------------------------------

crew = Crew(
    agents=[assistant],
    tasks=[],  # populated per query below
    process=Process.sequential,
    verbose=True,
)
# Listener auto-registers with CrewAI event bus on construction.
# No manual kv.start_task()/end_task() needed.
listener = KyvvuCrewAIListener(kv, extract_tools=True, crew=crew)

# -- Run ----------------------------------------------------------------------

if __name__ == "__main__":
    queries = [
        "What is the capital of France and what is its population?",
        "What is 1234 * 5678?",
    ]
    for query in queries:
        print(f"\n{'='*60}")
        print(f"Query: {query}")
        print("=" * 60)

        task = Task(
            description=query,
            expected_output="A clear, factual answer to the question.",
            agent=assistant,
        )
        crew.tasks = [task]
        try:
            result = crew.kickoff()
            if listener.is_blocked:
                print(f"BLOCKED by policy: {listener.blocked_reason}")
            else:
                print(f"Answer: {result.raw}")
        except KyvvuBlockedError as e:
            print(f"BLOCKED by policy: {e}")
