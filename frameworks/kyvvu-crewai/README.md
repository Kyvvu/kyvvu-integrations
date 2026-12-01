# kyvvu-crewai

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](../../STATUS.md)).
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

For per-call approval, set `max_steps_since_gate: 1` in the
`step_requires_gate` policy parameters, alongside `gate_kind: human` and the
protected `target_kinds`. Without that bound, a passed gate satisfies later
actions in the same task. The gate's `properties.approved_run_id` identifies the
approved call's action ID; that property is audit evidence, while the history
bound enforces per-call scope. The completed gate is recorded immediately before
the approved action. Invoke the protected action directly after approval;
request a fresh approval for each subsequent call. This binding relies on the approval being the step directly before its call
in the task's history, so it holds only when approvals and their calls run one
after another. With parallel branches (tasks run with `async_execution`),
another branch's steps can come between them: a correctly approved call may then
be blocked, and an answer to one approval is accepted by another approval with
the same name, question and call. Until the engine can bind a gate to a specific
action, keep approval-protected calls out of parallel branches and give each
approval a distinct name.

For final-response blocks, only `listener.kickoff(crew)` raises CrewAI's
`HookAborted` to the caller, with the original `KyvvuBlockedError` as its cause.
Direct `crew.kickoff()` collects completion-listener exceptions and can return
the blocked answer. Kyvvu still records `task.error`, never `task.end`, and
exposes `listener.is_blocked` and `listener.blocked_exception`; discard that
returned answer. Completion-listener exceptions cannot change the direct kickoff return path.
