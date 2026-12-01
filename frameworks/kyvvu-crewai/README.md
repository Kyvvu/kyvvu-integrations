# kyvvu-crewai

<!-- BEGIN GENERATED STATUS -->
Status: **contributed** ([suite results](../../STATUS.md)).
<!-- END GENERATED STATUS -->

The offline example in `examples/` runs with the packaged manifest and
shows an allowed step and a blocked step. `integration.yaml` declares supported
versions. `docs/index.md` documents the integration and its generated event
coverage; `events/` holds the test evidence. `skill/` reserves the coding-agent skill.


CrewAI event listener and policy enforcement for Kyvvu.

Releases use `CREWAI_VERSION` in the repository's `VERSIONS` file and
`crewai-v*` tags. Changes are recorded in [CHANGELOG.md](https://docs.kyvvu.com/reference/changelog).

```sh
pip install kyvvu-crewai
```

```python
from kyvvu import Kyvvu
from kyvvu_crewai import KyvvuCrewAIListener

kv = Kyvvu(api_url="https://platform.kyvvu.com", api_key="...", agent_key="crew")
listener = KyvvuCrewAIListener(kv)
result = listener.kickoff(crew)
```

Code CrewAI runs during a kickoff (a task guardrail, a task callback, a tool) can
record a gate in that kickoff's task with `listener.gate()`. A passing gate
after the model call is what clears the example manifest's EU AI Act Article 50
warning on the crew's answer:

```python
def disclose(output):
    listener.gate("ai_disclosure", kind="guardrail", decision="pass")
    return True, output

task = Task(description="...", expected_output="...", agent=writer, guardrail=disclose)
```

A `deny` decision is recorded, not enforced: return `(False, "reason")` from the
guardrail as well for CrewAI to retry or stop. See
[the CrewAI guide](https://docs.kyvvu.com/integrations/crewai#recording-a-gate-from-inside-the-crew).

The workspace lock records the tested CrewAI release; the declared range starts at 1.15.21.
This package requires Python 3.11 through 3.13: CrewAI does not support 3.14
yet.
