"""LangChain ReAct agent with Kyvvu instrumentation.

Adapted from the LangChain Agents documentation:
https://docs.langchain.com/oss/python/langchain/agents

A simple tool-calling agent that uses the ReAct pattern (Reason + Act)
to answer questions by calling tools. Kyvvu traces every LLM call and
tool invocation via the KyvvuLangChainHandler callback.

Usage:
    export KV_API_KEY=KvKey-...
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

from kyvvu import Kyvvu, RiskClassification
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler

# -- Kyvvu setup -------------------------------------------------------------
kv = Kyvvu(
    api_url=os.environ.get("KV_API_URL", "https://platform.kyvvu.com"),
    api_key=os.environ["KV_API_KEY"],
    agent_key="zoo-langchain-react",
    risk_classification=RiskClassification.MINIMAL,
    read_only_tools=['multiply', 'add', 'get_weather'],
)
kv.register_agent(
    name="Zoo: LangChain ReAct",
    purpose="Test agent — LangChain ReAct tool-calling pattern with Kyvvu tracing.",
    declared_tools=["multiply", "add", "get_weather"],
)
handler = KyvvuLangChainHandler(kv)


# -- Tools (from LangChain docs) ---------------------------------------------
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
    # Mocked — real agent would call a weather API
    return f"The weather in {location} is sunny, 22°C."


# -- Agent --------------------------------------------------------------------
model = ChatOpenAI(model="gpt-4o-mini", temperature=0)
agent = create_react_agent(model, [multiply, add, get_weather])

# -- Run ----------------------------------------------------------------------
if __name__ == "__main__":
    queries = [
        "What is 47 multiplied by 83?",
        "What's the weather in Amsterdam, and what is 20 + 5?",
    ]
    for query in queries:
        print(f"\n{'='*60}")
        print(f"Query: {query}")
        print("=" * 60)
        # No manual kv.start_task()/end_task() — the KyvvuLangChainHandler
        # manages task lifecycle automatically via LangChain callbacks.
        try:
            result = agent.invoke(
                {"messages": [{"role": "user", "content": query}]},
                config={"callbacks": [handler]},
            )
            print(f"Answer: {result['messages'][-1].content}")
        except KyvvuBlockedError as e:
            print(f"BLOCKED by policy: {e}")
