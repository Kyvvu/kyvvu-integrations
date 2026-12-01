"""CrewAI Guardrails — original example (no Kyvvu).

Single agent with a task-level guardrail that validates output format.
CrewAI retries the task if validation fails.

Usage:
    export OPENAI_API_KEY=sk-...
    python agent.py
"""
from __future__ import annotations

import os
import re

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from crewai import Agent, Crew, Process, Task
from crewai.tasks.task_output import TaskOutput
from crewai.tools import tool


@tool
def search_data(query: str) -> str:
    """Search for data and analysis on a topic."""
    responses = {
        "ai governance": (
            "AI governance benefits include: reduced algorithmic bias through "
            "systematic auditing, improved transparency via documentation requirements, "
            "enhanced public trust through accountability frameworks, regulatory "
            "compliance cost reduction, better risk management for AI deployments, "
            "and standardized ethical guidelines across organizations."
        ),
        "benefits": (
            "Key benefits of AI governance frameworks: 1) Legal compliance with "
            "emerging regulations like the EU AI Act, 2) Risk mitigation through "
            "systematic assessment, 3) Stakeholder trust via transparent practices, "
            "4) Operational efficiency from standardized processes, 5) Competitive "
            "advantage through responsible AI leadership."
        ),
    }
    for key, val in responses.items():
        if key in query.lower():
            return val
    return f"No specific data found for: {query}"


def validate_numbered_points(output: TaskOutput):  # type: ignore[no-untyped-def]
    """Ensure output has at least 3 numbered points."""
    text = output.raw
    points = re.findall(r"^\d+\.", text, re.MULTILINE)
    if len(points) >= 3:
        return (True, output)
    return (
        False,
        "Output must have at least 3 numbered points (e.g. '1. ...', '2. ...', '3. ...'). Please retry with numbered points.",
    )


analyst = Agent(
    role="Analyst",
    goal="Provide structured analysis with clearly numbered points",
    backstory=(
        "You are a senior analyst who always presents findings as numbered lists. "
        "Every response MUST contain at least 3 numbered points (1., 2., 3., etc.)."
    ),
    tools=[search_data],
    verbose=True,
)

analysis_task = Task(
    description="Analyze the top benefits of AI governance. Use the search_data tool to gather information, then present your findings.",
    expected_output="A structured analysis with at least 3 numbered points.",
    agent=analyst,
    guardrail=validate_numbered_points,
    max_retries=2,
)

crew = Crew(
    agents=[analyst],
    tasks=[analysis_task],
    process=Process.sequential,
    verbose=True,
)

if __name__ == "__main__":
    print("=" * 60)
    print("CrewAI Guardrails Example")
    print("=" * 60)
    result = crew.kickoff()
    print(f"\nFinal Output:\n{result.raw}")
