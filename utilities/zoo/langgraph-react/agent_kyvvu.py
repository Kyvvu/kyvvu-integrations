"""LangGraph ReAct agent with Kyvvu instrumentation.

Adapted from the LangGraph v1.0 ReAct tutorial:
https://dev.to/agentsindex/langgraph-tutorial-build-a-working-react-agent-with-the-v10-api-3bc1

Builds a custom StateGraph (not using the prebuilt create_react_agent) to
demonstrate how Kyvvu traces a hand-built LangGraph workflow. Each node
in the graph is visible in the Kyvvu behavioral trace.

Usage:
    export KV_API_KEY=KvKey-...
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

from kyvvu import Kyvvu, RiskClassification
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler

# -- Kyvvu setup -------------------------------------------------------------
kv = Kyvvu(
    api_url=os.environ.get("KV_API_URL", "https://platform.kyvvu.com"),
    api_key=os.environ["KV_API_KEY"],
    agent_key="zoo-langgraph-react",
    risk_classification=RiskClassification.MINIMAL,
    read_only_tools=['search', 'calculate'],
)
kv.register_agent(
    name="Zoo: LangGraph ReAct",
    purpose="Test agent — hand-built LangGraph StateGraph with Kyvvu tracing.",
    declared_tools=["search", "calculate"],
)
handler = KyvvuLangChainHandler(kv)


# -- Tools --------------------------------------------------------------------
@tool
def search(query: str) -> str:
    """Search for information on a topic."""
    # Mocked — real agent would use Tavily, Google, etc.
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
        # Only allow safe arithmetic characters
        allowed = set("0123456789+-*/.() ")
        if not all(c in allowed for c in expression):
            return "Error: only arithmetic expressions are supported."
        result = eval(expression)  # noqa: S307 — safe: input is filtered
        return str(result)
    except Exception as exc:
        return f"Error: {exc}"


tools = [search, calculate]

# -- Graph --------------------------------------------------------------------

class State(TypedDict):
    messages: Annotated[list, add_messages]


model = ChatOpenAI(model="gpt-4o-mini", temperature=0).bind_tools(tools)


def chatbot(state: State) -> dict:
    """LLM node — decides whether to call a tool or respond."""
    return {"messages": [model.invoke(state["messages"])]}


def should_continue(state: State) -> str:
    """Route: if the last message has tool_calls, go to tools; else end."""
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
        # No manual kv.start_task()/end_task() — the KyvvuLangChainHandler
        # manages task lifecycle automatically via LangChain callbacks.
        try:
            result = app.invoke(
                {
                    "messages": [
                        SystemMessage(content="You are a helpful research assistant."),
                        HumanMessage(content=query),
                    ]
                },
                config={"callbacks": [handler]},
            )
            print(f"Answer: {result['messages'][-1].content}")
        except KyvvuBlockedError as e:
            print(f"BLOCKED by policy: {e}")
