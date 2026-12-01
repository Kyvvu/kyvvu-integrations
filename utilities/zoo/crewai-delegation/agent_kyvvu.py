"""CrewAI Delegation with Kyvvu instrumentation.

Two-agent crew where the Writer can delegate back to the Researcher.
Tests delegation event path and multi-agent metadata in Kyvvu traces.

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
def search_web(query: str) -> str:
    """Search the web for information."""
    responses = {
        "gdpr": (
            "GDPR (General Data Protection Regulation) is a comprehensive data "
            "privacy law enacted by the EU in 2018. It gives individuals control "
            "over their personal data and imposes strict rules on organizations "
            "that collect and process personal information. Key principles include "
            "data minimization, purpose limitation, and the right to erasure."
        ),
        "data protection": (
            "Data protection refers to practices and regulations that safeguard "
            "personal information from misuse. The EU's GDPR is the gold standard, "
            "requiring explicit consent, data breach notification within 72 hours, "
            "and appointing Data Protection Officers for large-scale processing."
        ),
        "privacy regulation": (
            "Privacy regulations worldwide include GDPR (EU), CCPA (California), "
            "LGPD (Brazil), and PIPA (South Korea). GDPR is the most influential, "
            "with fines up to 4% of global annual revenue for violations."
        ),
    }
    for key, val in responses.items():
        if key in query.lower():
            return val
    return f"No results found for: {query}"


# -- Agents -------------------------------------------------------------------

researcher = Agent(
    role="Researcher",
    goal="Find accurate and comprehensive information on requested topics",
    backstory="You are an expert researcher who finds reliable information using web search tools.",
    tools=[search_web],
    allow_delegation=False,
    verbose=True,
)

writer = Agent(
    role="Writer",
    goal="Write clear, concise summaries based on research findings",
    backstory=(
        "You are a skilled technical writer who creates structured summaries. "
        "If you need more information, you can delegate research tasks back to the Researcher."
    ),
    allow_delegation=True,
    verbose=True,
)

# -- Tasks --------------------------------------------------------------------

research_task = Task(
    description="Research the topic: What is GDPR? Find key facts about its purpose, scope, and enforcement.",
    expected_output="A comprehensive collection of facts about GDPR.",
    agent=researcher,
)

write_task = Task(
    description="Write a 3-point summary of GDPR based on the research findings.",
    expected_output="A clear 3-point summary with numbered points.",
    agent=writer,
    context=[research_task],
)

crew = Crew(
    agents=[researcher, writer],
    tasks=[research_task, write_task],
    process=Process.sequential,
    verbose=True,
)

# -- Kyvvu setup --------------------------------------------------------------

kv = Kyvvu(
    api_url=os.environ.get("KV_API_URL", "http://localhost:8000"),
    api_key=os.environ["KV_API_KEY"],
    agent_key="zoo-crewai-delegation",
    risk_classification=RiskClassification.MINIMAL,
    read_only_tools=['search_web'],
)
kv.register_agent(
    name="Zoo: CrewAI Delegation",
    purpose="Test agent — two-agent crew with delegation (Researcher + Writer).",
    declared_tools=["search_web"],
)
listener = KyvvuCrewAIListener(kv, extract_tools=True, crew=crew)

# -- Run ----------------------------------------------------------------------

if __name__ == "__main__":
    print("=" * 60)
    print("CrewAI Delegation Example (with Kyvvu)")
    print("=" * 60)
    try:
        result = crew.kickoff()
        if listener.is_blocked:
            print(f"BLOCKED by policy: {listener.blocked_reason}")
        else:
            print(f"\nFinal Output:\n{result.raw}")
    except KyvvuBlockedError as e:
        print(f"BLOCKED by policy: {e}")
