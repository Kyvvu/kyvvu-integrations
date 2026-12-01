"""OpenAI Agents SDK agent with Kyvvu instrumentation.

Adapted from the OpenAI Agents SDK documentation:
https://openai.github.io/openai-agents-python/

Uses the OpenAI Agents SDK (@function_tool decorator) with Kyvvu's
@kv.step decorator wrapping each tool to provide behavioral tracing
and policy enforcement.

Usage:
    export KV_API_KEY=KvKey-...
    export OPENAI_API_KEY=sk-...
    python agent.py
"""
from __future__ import annotations

import asyncio
import os
import sys

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from agents import Agent, Runner, function_tool
from kyvvu import ActionKind, Kyvvu, RiskClassification, Verb
from kyvvu.exceptions import KyvvuBlockedError, KyvvuConfigError

# -- Kyvvu setup -------------------------------------------------------------
kv = Kyvvu(
    api_url=os.environ.get("KV_API_URL", "https://platform.kyvvu.com"),
    api_key=os.environ["KV_API_KEY"],
    agent_key="zoo-openai-agents",
    risk_classification=RiskClassification.MINIMAL,
)
kv.register_agent(
    name="Zoo: OpenAI Agents SDK",
    purpose="Test agent — OpenAI Agents SDK with Kyvvu @kv.step tracing.",
    declared_tools=["get_weather", "get_population", "run_agent"],
)


# -- Tools (from OpenAI Agents SDK docs) --------------------------------------
@function_tool
@kv.step(ActionKind.step_resource, Verb.GET)
def get_weather(location: str) -> str:
    """Get the current weather for a location."""
    # Mocked — real agent would call a weather API
    weather = {
        "amsterdam": "Cloudy, 18°C, chance of rain",
        "san francisco": "Foggy, 15°C",
        "tokyo": "Clear, 28°C",
    }
    return weather.get(location.lower(), f"No weather data for {location}")


@function_tool
@kv.step(ActionKind.step_resource, Verb.GET)
def get_population(city: str) -> str:
    """Get the population of a city."""
    # Mocked
    pops = {
        "amsterdam": "~900,000 (city), ~2.5 million (metro)",
        "san francisco": "~870,000 (city), ~4.7 million (metro)",
        "tokyo": "~14 million (city), ~37 million (metro)",
    }
    return pops.get(city.lower(), f"No population data for {city}")


# -- Agent --------------------------------------------------------------------
agent = Agent(
    name="City Info Agent",
    instructions=(
        "You are a helpful assistant that provides city information. "
        "Use the available tools to look up weather and population data."
    ),
    tools=[get_weather, get_population],
)


@kv.step(ActionKind.step_model)
async def run_agent(query: str) -> str:
    """Run the OpenAI agent — traced as a model step."""
    result = await Runner.run(agent, query)
    return result.final_output


# -- Run ----------------------------------------------------------------------
async def main() -> None:
    queries = [
        "What's the weather like in Amsterdam?",
        "Tell me about Tokyo — weather and population.",
    ]
    for query in queries:
        print(f"\n{'='*60}")
        print(f"Query: {query}")
        print("=" * 60)
        try:
            kv.start_task()
            result = await run_agent(query)
            print(f"Answer: {result}")
            kv.end_task()
        except KyvvuBlockedError as e:
            print(f"BLOCKED by policy: {e}")
            # A block never ends the task; this demo gives up, so it closes it.
            try:
                kv.error_task(error=e)
            except KyvvuConfigError:
                pass  # the block was on task.start, so no task was ever opened
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            try:
                kv.error_task(error=exc)
            except KyvvuConfigError:
                pass  # no task to close


if __name__ == "__main__":
    asyncio.run(main())
