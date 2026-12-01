# OpenAI Agents SDK Agent

Agent using OpenAI's official Agents SDK with `@function_tool` decorator for tool calling.

## Source

Adapted from the [OpenAI Agents SDK documentation](https://openai.github.io/openai-agents-python/) and [Tools reference](https://openai.github.io/openai-agents-python/tools/).

## Files

- `agent.py` — Original example (no Kyvvu)
- `agent_kyvvu.py` — Same agent with Kyvvu `@kv.step` decorators wrapping each tool

## What it does

A city information agent with weather and population lookup tools. The OpenAI Agents SDK handles the reasoning loop (tool selection, execution, response generation) automatically.

The Kyvvu version stacks `@kv.step` on top of `@function_tool` so every tool call is traced as a behavioral step with policy evaluation.

## Run

```bash
pip install -r requirements.txt
source ../.env
python agent.py         # without Kyvvu
python agent_kyvvu.py   # with Kyvvu tracing
```
