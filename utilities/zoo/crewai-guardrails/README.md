# CrewAI Guardrails

Task-level validation that forces retries. Tests how Kyvvu traces look when CrewAI itself rejects and retries a task output.

## Files

- `agent.py` — Original example (no Kyvvu)
- `agent_kyvvu.py` — Same agent with Kyvvu instrumentation via `KyvvuCrewAIListener`

## What it does

An Analyst agent uses `search_data` to gather information about AI governance benefits, then presents findings as numbered points. A guardrail function validates that the output contains at least 3 numbered points — if not, CrewAI retries the task (up to 2 retries).

The Kyvvu trace shows the retry loop: multiple LLM calls for the same task when the guardrail rejects output.

## Run

```bash
pip install -r requirements.txt
source ../.env
python agent.py         # without Kyvvu
python agent_kyvvu.py   # with Kyvvu tracing
```
