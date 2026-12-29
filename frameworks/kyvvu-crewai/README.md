# kyvvu-crewai

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Examples are source files in this repository. Run `git clone https://github.com/Kyvvu/kyvvu-integrations.git`
and use the cloned workspace for the example commands below.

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

Start locally, with no account and no API key:

```python
from kyvvu import Kyvvu
from kyvvu_crewai import KyvvuCrewAIListener

kv = Kyvvu(framework="crewai", declared_tools=["search_web"])
listener = KyvvuCrewAIListener(kv)
result = listener.kickoff(crew)
```

This enforces the example manifest in `kyvvu_crewai` and prints the trace. The client
logs a warning that names the example it uses.
Pass `policy_file="manifest.yaml"` or set `KV_POLICY_FILE` to use your own manifest.

To use the platform, install the CLI separately with `pip install kyvvu-cli`, then run
`kyvvu connect` in your project directory. After it writes `.env`, start Python
from that directory. `KyvvuSettings()` reads `KV_API_KEY`, `KV_API_URL`,
`KV_AGENT_KEY` and `KV_ENVIRONMENT` from the project's `.env`; exported
environment variables override the file. Keep the connected agent key: the API
key is restricted to that agent.

```python
from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings
from kyvvu_crewai import KyvvuCrewAIListener

kv = Kyvvu(settings=KyvvuSettings())
kv.register_agent(
    name="Research Crew",
    purpose="Researches public sources and drafts briefings on AI governance",
    owner_id="ai-governance@example.com",
    declared_tools=["search_web"],
)
# Declare the actual tool names your crew uses above.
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

For per-call approval, set `bind: action` in the `step_requires_gate`
policy parameters with `gate_kind: human` and the protected `target_kinds`.
Every governed call has a non-empty `properties.call_id`; its passed human gate
records the same value in `properties.approves`. The engine checks that equality,
so another branch's approval cannot authorize this call. Parallel nodes, `Send`,
subgraphs and asynchronous tasks may interleave without borrowing approval.
Request a fresh approval for each call. CrewAI hook contexts keep approvals
separate even when asynchronous tasks ask identical questions.

A tool call that only needs a passed human gate does not end the run: the model reads that
the call needs an approval, and can make a new call after it. See
[the CrewAI guide](https://docs.kyvvu.com/integrations/crewai#when-a-tool-call-only-needs-an-approval).

For final-response blocks, only `listener.kickoff(crew)` raises CrewAI's
`HookAborted` to the caller, with the original `KyvvuBlockedError` as its cause.
Direct `crew.kickoff()` collects completion-listener exceptions and can return
the blocked answer. Kyvvu still records `task.error`, never `task.end`, and
exposes `listener.is_blocked` and `listener.blocked_exception`; discard that
returned answer. Completion-listener exceptions cannot change the direct kickoff return path.

## Run the example and tests

The examples are source files and are not included in wheels. With Python and
pip, clone the repository and run the offline example (no uv or test extras needed):

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu-crewai
python frameworks/kyvvu-crewai/examples/offline.py
```

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory frameworks/kyvvu-crewai python examples/offline.py
uv run --no-sync --directory frameworks/kyvvu-crewai pytest tests/ -q
```

Expect `ALLOWED: read_record` and `BLOCKED: read_payroll (body did not run)`. Only
`read_record` is declared; the manifest blocks the undeclared tool. The example asserts
that only the allowed body ran.

The example loads a manifest shipped inside the integration package. It runs offline with no account, allows `read_record`, and blocks `read_payroll` before its body runs. Only the allowed operation appears in the returned execution list.
