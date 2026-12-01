"""LangChain ReAct agent — original example (no Kyvvu).

Adapted from the LangChain Agents documentation:
https://docs.langchain.com/oss/python/langchain/agents

Usage:
    export OPENAI_API_KEY=sk-...
    python agent.py
"""
from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langchain.agents import create_agent as create_react_agent


@tool
def multiply(a: float, b: float) -> float:
    """Multiply two numbers together."""
    return a * b


@tool
def add(a: float, b: float) -> float:
    """Add two numbers together."""
    return a + b


@tool
def get_weather(location: str) -> str:
    """Get the current weather for a location."""
    return f"The weather in {location} is sunny, 22°C."


model = ChatOpenAI(model="gpt-4o-mini", temperature=0)
agent = create_react_agent(model, [multiply, add, get_weather])

if __name__ == "__main__":
    queries = [
        "What is 47 multiplied by 83?",
        "What's the weather in Amsterdam, and what is 20 + 5?",
    ]
    for query in queries:
        print(f"\n{'='*60}")
        print(f"Query: {query}")
        print("=" * 60)
        result = agent.invoke(
            {"messages": [{"role": "user", "content": query}]},
        )
        print(f"Answer: {result['messages'][-1].content}")
