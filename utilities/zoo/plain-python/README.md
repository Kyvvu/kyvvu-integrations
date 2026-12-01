# Plain Python Agent

Rule-based customer support ticket router — no LLM, no framework, no API keys needed.

## Source

Original example — not based on any external tutorial.

## Files

- `agent.py` — Original example (no Kyvvu)
- `agent_kyvvu.py` — Same agent with Kyvvu `@kv.step` decorators on each function

## What it does

Classifies incoming support tickets by keyword matching, looks up the customer, routes to the appropriate team, and sends an auto-reply. Each function is a distinct step in the pipeline.

The Kyvvu version wraps each function with `@kv.step` so the full pipeline is traced as behavioral steps (model call for classification, resource calls for lookup/routing/reply).

## Run

```bash
pip install -r requirements.txt
source ../.env
python agent.py         # without Kyvvu
python agent_kyvvu.py   # with Kyvvu tracing
```
