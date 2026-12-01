# LangChain ReAct Agent

Tool-calling agent using LangChain's `create_react_agent` with the ReAct (Reason + Act) pattern.

## Source

Adapted from [LangChain Agents documentation](https://docs.langchain.com/oss/python/langchain/agents).

## Files

- `agent.py` — Original example (no Kyvvu)
- `agent_kyvvu.py` — Same agent with Kyvvu instrumentation via `KyvvuLangChainHandler` callback

## What it does

The agent has three tools (multiply, add, get_weather) and uses GPT-4o-mini to decide which tools to call based on the user's query. The Kyvvu version traces every LLM call and tool invocation.

## Run

```bash
pip install -r requirements.txt
source ../.env
python agent.py         # without Kyvvu
python agent_kyvvu.py   # with Kyvvu tracing
```
