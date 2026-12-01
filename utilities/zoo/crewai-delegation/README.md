# CrewAI Delegation

Two-agent crew where the Writer can delegate back to the Researcher. Tests delegation event path and multi-agent metadata.

## Files

- `agent.py` — Original example (no Kyvvu)
- `agent_kyvvu.py` — Same crew with Kyvvu instrumentation via `KyvvuCrewAIListener`

## What it does

A Researcher agent uses `search_web` to gather information about GDPR, then a Writer agent creates a structured summary. The Writer has `allow_delegation=True`, so it can ask the Researcher for additional information if needed.

## Run

```bash
pip install -r requirements.txt
source ../.env
python agent.py         # without Kyvvu
python agent_kyvvu.py   # with Kyvvu tracing
```
