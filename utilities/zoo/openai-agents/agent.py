"""OpenAI Agents SDK agent — original example (no Kyvvu).

Adapted from the OpenAI Agents SDK documentation:
https://openai.github.io/openai-agents-python/
https://openai.github.io/openai-agents-python/tools/

Usage:
    export OPENAI_API_KEY=sk-...
    python agent.py
"""
from __future__ import annotations

import asyncio
import os

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from agents import Agent, Runner, function_tool


@function_tool
def get_weather(location: str) -> str:
    """Get the current weather for a location."""
    weather = {
        "amsterdam": "Cloudy, 18°C, chance of rain",
        "san francisco": "Foggy, 15°C",
        "tokyo": "Clear, 28°C",
    }
    return weather.get(location.lower(), f"No weather data for {location}")


@function_tool
def get_population(city: str) -> str:
    """Get the population of a city."""
    pops = {
        "amsterdam": "~900,000 (city), ~2.5 million (metro)",
        "san francisco": "~870,000 (city), ~4.7 million (metro)",
        "tokyo": "~14 million (city), ~37 million (metro)",
    }
    return pops.get(city.lower(), f"No population data for {city}")


agent = Agent(
    name="City Info Agent",
    instructions=(
        "You are a helpful assistant that provides city information. "
        "Use the available tools to look up weather and population data."
    ),
    tools=[get_weather, get_population],
)


async def main() -> None:
    queries = [
        "What's the weather like in Amsterdam?",
        "Tell me about Tokyo — weather and population.",
    ]
    for query in queries:
        print(f"\n{'='*60}")
        print(f"Query: {query}")
        print("=" * 60)
        result = await Runner.run(agent, query)
        print(f"Answer: {result.final_output}")


if __name__ == "__main__":
    asyncio.run(main())
