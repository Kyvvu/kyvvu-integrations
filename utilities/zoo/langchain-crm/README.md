# LangChain CRM Agent

Customer service agent demonstrating an end-to-end Kyvvu behavioral trace.

## Source

Original example — designed to exercise six behavior types in a single trace.

## Files

- `agent.py` — Original CRM agent (no Kyvvu)
- `agent_kyvvu.py` — CRM trace with task boundaries, messages, model calls, resources, and a gate

## What it demonstrates

This agent combines the LangChain callback handler's automatic task, message,
model, and resource tracing with an explicit `@kv.step` approval gate:

```
task.start      — LangChain handler (on_chain_start)
step.message GET     — LangChain handler: user input received
step.model POST      — LangChain handler: LLM decides what tools to call
step.resource GET    — LangChain handler: get_customer tool
step.resource GET    — LangChain handler: get_product tool
step.model POST      — LangChain handler: LLM composes final response
step.gate            — explicit: policy check before responding
step.message POST    — LangChain handler: response sent to user
task.end        — LangChain handler (on_chain_end)
```

The handler traces the task lifecycle, user-facing I/O, and LLM/tool internals;
the explicit step records the approval gate.

## Run

```bash
pip install -r requirements.txt
source ../.env
python agent.py         # without Kyvvu
python agent_kyvvu.py   # with Kyvvu behavioral tracing
```
