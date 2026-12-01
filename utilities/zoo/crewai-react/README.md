# CrewAI ReAct-style Agent

Single CrewAI agent with search and calculate tools. Comparable to `zoo/langgraph-react`.

## Files

- `agent.py` — Original example (no Kyvvu)
- `agent_kyvvu.py` — Same agent with Kyvvu instrumentation via `KyvvuCrewAIListener`

## What it does

One agent answers questions by deciding which tools to call (search for facts, calculate for math). Uses `Process.sequential` with a single task per query.

## Run

```bash
pip install -r requirements.txt
source ../.env
python agent.py         # without Kyvvu
python agent_kyvvu.py   # with Kyvvu tracing
```
