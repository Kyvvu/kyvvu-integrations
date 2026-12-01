# LangGraph ReAct Agent

Hand-built LangGraph `StateGraph` implementing the ReAct pattern with custom nodes and conditional edges.

## Source

Adapted from [LangGraph Tutorial: Build a Working ReAct Agent with the v1.0 API](https://dev.to/agentsindex/langgraph-tutorial-build-a-working-react-agent-with-the-v10-api-3bc1).

## Files

- `agent.py` — Original example (no Kyvvu)
- `agent_kyvvu.py` — Same agent with Kyvvu instrumentation via `KyvvuLangChainHandler` callback

## What it does

Builds a graph with a `chatbot` node (LLM reasoning) and a `tools` node (tool execution), connected by conditional edges. The graph loops until the LLM responds without tool calls. Uses search and calculate tools.

Unlike the LangChain ReAct example, this builds the graph manually instead of using the prebuilt `create_react_agent`, showing how Kyvvu traces each node execution in a custom LangGraph workflow.

## Run

```bash
pip install -r requirements.txt
source ../.env
python agent.py         # without Kyvvu
python agent_kyvvu.py   # with Kyvvu tracing
```
