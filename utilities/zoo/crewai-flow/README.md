# CrewAI Flow

Stateful multi-crew orchestration with a review gate. Tests how Kyvvu traces multi-crew workflows.

## Files

- `agent.py` — Original example (no Kyvvu)
- `agent_kyvvu.py` — Same flow with Kyvvu instrumentation via `KyvvuCrewAIListener`

## What it does

A `Flow` with three steps:

1. **Research step**: Crew 1 (Researcher agent) researches "What is the EU AI Act?" using `search_web`
2. **Review step**: Simulated human review gate (auto-approves for demo)
3. **Write step**: Crew 2 (Writer agent) creates an executive summary from the research

State flows between steps via Pydantic `FlowState`. Each `crew.kickoff()` produces a separate Kyvvu task trace.

## Limitations

The `KyvvuCrewAIListener` hooks into the global CrewAI event bus, so it captures events from all crews in the flow. Each crew kickoff maps to one Kyvvu task. The Flow-level orchestration (step transitions, state management) is not captured as separate behaviors — only the crew executions within each step are traced.

## Run

```bash
pip install -r requirements.txt
source ../.env
python agent.py         # without Kyvvu
python agent_kyvvu.py   # with Kyvvu tracing
```
