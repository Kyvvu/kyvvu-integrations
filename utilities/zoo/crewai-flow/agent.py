"""CrewAI Flow — original example (no Kyvvu).

Stateful multi-crew orchestration with a review gate between
a research crew and a writing crew.

Usage:
    export OPENAI_API_KEY=sk-...
    python agent.py
"""
from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from crewai import Agent, Crew, Process, Task
from crewai.flow.flow import Flow, listen, start
from crewai.tools import tool
from pydantic import BaseModel


@tool
def search_web(query: str) -> str:
    """Search the web for information."""
    responses = {
        "eu ai act": (
            "The EU AI Act is the world's first comprehensive AI regulation, "
            "adopted in 2024. It classifies AI systems by risk level: unacceptable "
            "(banned), high-risk (strict requirements), limited risk (transparency "
            "obligations), and minimal risk (no restrictions). High-risk systems "
            "must meet requirements for data quality, documentation, transparency, "
            "human oversight, and robustness."
        ),
        "ai regulation": (
            "AI regulation is evolving globally. The EU AI Act leads with a "
            "risk-based framework. The US takes a sector-specific approach. "
            "China requires algorithm registration. The UK favors principles-based "
            "regulation through existing regulators."
        ),
    }
    for key, val in responses.items():
        if key in query.lower():
            return val
    return f"No results found for: {query}"


# -- Agents -------------------------------------------------------------------

researcher = Agent(
    role="Researcher",
    goal="Find comprehensive information about the requested topic",
    backstory="You are an expert researcher specializing in technology policy.",
    tools=[search_web],
    verbose=True,
)

writer = Agent(
    role="Writer",
    goal="Write clear, structured summaries from research findings",
    backstory="You are a technical writer who creates concise executive summaries.",
    verbose=True,
)


# -- Flow State ---------------------------------------------------------------

class ResearchFlowState(BaseModel):
    topic: str = "What is the EU AI Act?"
    research_output: str = ""
    review_approved: bool = False
    final_summary: str = ""


# -- Flow ---------------------------------------------------------------------

class ResearchFlow(Flow[ResearchFlowState]):
    """Multi-crew flow: research → review → write."""

    @start()
    def research_step(self) -> str:
        """Crew 1: Research the topic."""
        print(f"\n--- Research Step: {self.state.topic} ---")
        research_task = Task(
            description=f"Research the topic: {self.state.topic}",
            expected_output="Comprehensive research findings.",
            agent=researcher,
        )
        crew = Crew(
            agents=[researcher],
            tasks=[research_task],
            process=Process.sequential,
            verbose=True,
        )
        result = crew.kickoff()
        self.state.research_output = result.raw
        return result.raw

    @listen(research_step)
    def review_step(self, research_output: str) -> str:
        """Simulated human review — auto-approves for demo."""
        print("\n--- Review Step ---")
        print(f"Research output (first 200 chars): {research_output[:200]}...")
        # In production, this would pause for human input.
        # For demo, we auto-approve.
        self.state.review_approved = True
        print("Review: APPROVED (auto-approved for demo)")
        return research_output

    @listen(review_step)
    def write_step(self, reviewed_output: str) -> str:
        """Crew 2: Write summary from approved research."""
        if not self.state.review_approved:
            print("Review not approved — skipping write step.")
            return ""

        print("\n--- Write Step ---")
        write_task = Task(
            description=(
                f"Write a 3-point executive summary based on this research:\n\n"
                f"{self.state.research_output}"
            ),
            expected_output="A concise 3-point executive summary.",
            agent=writer,
        )
        crew = Crew(
            agents=[writer],
            tasks=[write_task],
            process=Process.sequential,
            verbose=True,
        )
        result = crew.kickoff()
        self.state.final_summary = result.raw
        return result.raw


if __name__ == "__main__":
    print("=" * 60)
    print("CrewAI Flow Example")
    print("=" * 60)
    flow = ResearchFlow()
    result = flow.kickoff()
    print(f"\nFinal Summary:\n{flow.state.final_summary}")
