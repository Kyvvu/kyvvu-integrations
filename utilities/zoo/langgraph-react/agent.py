"""LangGraph ReAct agent — original example (no Kyvvu).

Adapted from the LangGraph v1.0 ReAct tutorial:
https://dev.to/agentsindex/langgraph-tutorial-build-a-working-react-agent-with-the-v10-api-3bc1

Usage:
    export OPENAI_API_KEY=sk-...
    python agent.py
"""
from __future__ import annotations

import os
from typing import Annotated

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from typing_extensions import TypedDict


@tool
def search(query: str) -> str:
    """Search for information on a topic."""
    responses = {
        "capital of france": "The capital of France is Paris.",
        "population of paris": "The population of Paris is approximately 2.1 million.",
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


tools = [search, calculate]


class State(TypedDict):
    messages: Annotated[list, add_messages]


model = ChatOpenAI(model="gpt-4o-mini", temperature=0).bind_tools(tools)


def chatbot(state: State) -> dict:
    return {"messages": [model.invoke(state["messages"])]}


def should_continue(state: State) -> str:
    last = state["messages"][-1]
    if hasattr(last, "tool_calls") and last.tool_calls:
        return "tools"
    return END


graph = StateGraph(State)
graph.add_node("chatbot", chatbot)
graph.add_node("tools", ToolNode(tools))
graph.add_edge(START, "chatbot")
graph.add_conditional_edges("chatbot", should_continue, {"tools": "tools", END: END})
graph.add_edge("tools", "chatbot")

app = graph.compile()

if __name__ == "__main__":
    queries = [
        "What is the capital of France and what is its population?",
        "What is 1234 * 5678?",
    ]
    for query in queries:
        print(f"\n{'='*60}")
        print(f"Query: {query}")
        print("=" * 60)
        result = app.invoke(
            {
                "messages": [
                    SystemMessage(content="You are a helpful research assistant."),
                    HumanMessage(content=query),
                ]
            },
        )
        print(f"Answer: {result['messages'][-1].content}")
