"""LangGraph multi-model agent with Kyvvu instrumentation.

Adapted from https://github.com/langchain-ai/langgraph-example
Same agent as agent.py but with Kyvvu tracing via KyvvuLangChainHandler.

Usage:
    export KV_API_KEY=KvKey-...
    export OPENAI_API_KEY=sk-...
    python agent_kyvvu.py
"""
from __future__ import annotations

import os
from typing import Annotated, Literal

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from functools import lru_cache

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from typing_extensions import TypedDict

from kyvvu import Kyvvu, RiskClassification
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler

# -- Kyvvu setup --------------------------------------------------------------
kv = Kyvvu(
    api_url=os.environ.get("KV_API_URL", "https://platform.kyvvu.com"),
    api_key=os.environ["KV_API_KEY"],
    agent_key="zoo-langgraph-multi-model",
    risk_classification=RiskClassification.MINIMAL,
    read_only_tools=['search', 'calculate'],
)
kv.register_agent(
    name="Zoo: LangGraph Multi-Model",
    purpose="Test agent — configurable model provider with Kyvvu tracing.",
    declared_tools=["search", "calculate"],
)
handler = KyvvuLangChainHandler(kv)


# -- Tools --------------------------------------------------------------------

@tool
def search(query: str) -> str:
    """Search for information on a topic."""
    responses = {
        "capital of france": "The capital of France is Paris.",
        "population of paris": "The population of Paris is approximately 2.1 million.",
        "weather in berlin": "Current weather in Berlin: 18C, partly cloudy.",
        "largest ocean": "The Pacific Ocean is the largest ocean on Earth.",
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
        result = eval(expression)  # noqa: S307 — safe: input is filtered
        return str(result)
    except Exception as exc:
        return f"Error: {exc}"


tools = [search, calculate]


# -- Graph state --------------------------------------------------------------

class State(TypedDict):
    messages: Annotated[list, add_messages]


class GraphConfig(TypedDict):
    model_name: Literal["openai", "anthropic"]


# -- Model selection ----------------------------------------------------------

@lru_cache(maxsize=4)
def _get_model(model_name: str):
    if model_name == "openai":
        model = ChatOpenAI(model="gpt-4o-mini", temperature=0)
    elif model_name == "anthropic":
        from langchain_anthropic import ChatAnthropic
        model = ChatAnthropic(model="claude-sonnet-4-20250514", temperature=0)
    else:
        raise ValueError(f"Unsupported model: {model_name}")
    return model.bind_tools(tools)


# -- Nodes --------------------------------------------------------------------

SYSTEM_PROMPT = "You are a helpful research assistant. Use tools when needed."


def chatbot(state: State, config: RunnableConfig) -> dict:
    """LLM node — decides whether to call a tool or respond."""
    model_name = config.get("configurable", {}).get("model_name", "openai")
    model = _get_model(model_name)
    messages = [SystemMessage(content=SYSTEM_PROMPT)] + state["messages"]
    return {"messages": [model.invoke(messages)]}


def should_continue(state: State) -> str:
    """Route: if the last message has tool_calls, go to tools; else end."""
    last = state["messages"][-1]
    if hasattr(last, "tool_calls") and last.tool_calls:
        return "tools"
    return END


# -- Build graph --------------------------------------------------------------

graph = StateGraph(State)
graph.add_node("chatbot", chatbot)
graph.add_node("tools", ToolNode(tools))
graph.add_edge(START, "chatbot")
graph.add_conditional_edges("chatbot", should_continue, {"tools": "tools", END: END})
graph.add_edge("tools", "chatbot")

app = graph.compile()


# -- Run ----------------------------------------------------------------------

if __name__ == "__main__":
    queries = [
        "What is the capital of France and what is its population?",
        "What is 1234 * 5678?",
        "What is the weather in Berlin?",
    ]
    model_choice = os.environ.get("MODEL_NAME", "openai")

    for query in queries:
        print(f"\n{'='*60}")
        print(f"Query: {query} (model: {model_choice})")
        print("=" * 60)
        # The KyvvuLangChainHandler manages task lifecycle automatically:
        # - Starts a new task on first LLM call
        # - Logs each node execution (chatbot, tools) as steps
        # - Ends the task when the graph completes
        try:
            result = app.invoke(
                {"messages": [HumanMessage(content=query)]},
                config={
                    "configurable": {"model_name": model_choice},
                    "callbacks": [handler],
                },
            )
            print(f"Answer: {result['messages'][-1].content}")
        except KyvvuBlockedError as e:
            print(f"BLOCKED by policy: {e}")
