# LangGraph Multi-Model Agent

Configurable LangGraph agent that switches between OpenAI and Anthropic models at runtime using the `config_schema` pattern.

## Source

Adapted from [langchain-ai/langgraph-example](https://github.com/langchain-ai/langgraph-example).

## Files

- `agent.py` — Original example (no Kyvvu)
- `agent_kyvvu.py` — Same agent with Kyvvu instrumentation via `KyvvuLangChainHandler` callback

## What it does

Builds a ReAct graph with a `chatbot` node and a `tools` node. The key difference from `langgraph-react` is the `GraphConfig` schema — you can switch between OpenAI and Anthropic at invocation time without rebuilding the graph.

Tools: `search` (mocked lookup) and `calculate` (arithmetic eval).

## Kyvvu integration

The only additions needed for Kyvvu tracing:

1. Import and instantiate `Kyvvu` + `KyvvuLangChainHandler`
2. Pass `handler` in the `config={"callbacks": [handler]}` dict to `app.invoke()`

That's it. The handler automatically manages task lifecycle and logs each graph node as a step.

## Run

```bash
pip install -r requirements.txt
source ../.env
python agent.py              # without Kyvvu
python agent_kyvvu.py        # with Kyvvu tracing

# Use Anthropic instead of OpenAI:
MODEL_NAME=anthropic python agent_kyvvu.py
```
