# CrewAI

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

## What it is

Connects CrewAI crews to Kyvvu with synchronous tool/model hooks and crew lifecycle listeners. Use listener.kickoff(crew) to govern final response delivery.

The `kind` field identifies each recorded action kind, such as `step.message`
for the final response and `task.error` for a failed task.

## Install

<!-- sample: framework-install/crewai -->
```bash
pip install kyvvu-crewai
```
<!-- /sample -->

This installs the decorator integration (`kyvvu`) and a CrewAI release from
kyvvu-crewai's range (`crewai>=1.15.21,<2`; the workspace lock records the tested version) into
one environment; they do not conflict. It needs **Python 3.11 to 3.13**,
because CrewAI does not support Python 3.14 yet.

## Example

Examples are source files and are not included in wheels. With Python and pip:

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu-crewai
python frameworks/kyvvu-crewai/examples/offline.py
```

See the [crewai checkout example](https://github.com/Kyvvu/kyvvu-integrations/blob/main/frameworks/kyvvu-crewai/README.md#run-the-example-and-tests) for its manifest and expected output.

## With the platform

Install the CLI separately with `pip install kyvvu-cli`, then run
`kyvvu connect` in your project directory. After it writes `.env`, start Python
from that directory. `KyvvuSettings()` reads `KV_API_KEY`, `KV_API_URL`,
`KV_AGENT_KEY` and `KV_ENVIRONMENT` from the project's `.env`; exported
environment variables override the file. Keep the connected agent key: the API
key is restricted to that agent.

Build the crew as usual. This one has one agent with one tool, `search_web`,
and a real model (CrewAI reads the provider key, for example `OPENAI_API_KEY`,
from the environment). The search tool returns example content; replace its
body with your search provider:

<!-- sample: crewai/setup -->
```python
from crewai import Agent, Crew, Task
from crewai.tools import tool

@tool("search_web")
def search_web(query: str) -> str:
    """Return example content; replace with your search provider."""
    return f"example search result for {query}: a public AI governance briefing"

researcher = Agent(
    role="Researcher",
    goal="Draft briefings on AI governance from public sources",
    backstory="You research public sources.",
    llm="gpt-4o-mini",
    tools=[search_web],
)
task = Task(
    description="Write a short briefing on {topic}.",
    expected_output="A one-paragraph briefing",
    agent=researcher,
)
crew = Crew(agents=[researcher], tasks=[task])
```
<!-- /sample -->

Then register the agent and run the crew through the listener:

<!-- sample: crewai/platform -->
```python
from kyvvu import Kyvvu
from crewai.hooks import HookAborted
from kyvvu_engine import KyvvuSettings
from kyvvu_crewai import KyvvuCrewAIListener

kv = Kyvvu(
    settings=KyvvuSettings(),
)
kv.register_agent(
    name="Research Crew",
    purpose="Researches public sources and drafts briefings on AI governance",
    # The person or team accountable for the agent.
    owner_id="ai-governance@example.com",
    # Every tool the crew can call, by its CrewAI tool name.
    declared_tools=["search_web"],
)
listener = KyvvuCrewAIListener(kv)

try:
    result = listener.kickoff(crew, inputs={"topic": "AI governance"})
except HookAborted as exc:
    print(f"Policy blocked: {exc}")
```
<!-- /sample -->

`declared_tools` matters for a manifest that only allows declared tools, such as
`owasp-agentic-default.yaml` in [Kyvvu/manifests](https://github.com/Kyvvu/manifests). It
blocks every tool call whose name is not on that list, and blocks all of them when the list
is empty. List the name of each tool your crew uses. A tool named with spaces or capitals is
recorded under CrewAI's sanitized name (`"Search Web"` becomes `search_web`), and that is
the name to declare. Registration assigns no manifest: in platform mode, assign the policies you want to this agent in your workspace.

`owner_id` and `environment`. Some manifests also ask every agent to name an accountable
owner, such as `eu-ai-act-minimal.yaml`: without `owner_id`, its policy "Agent must
have a designated owner" warns at registration, and the platform opens an incident for it. The value is checked
whether or not the platform stores it (`store_metadata`). The snippet uses the environment
written by `kyvvu connect` through `KyvvuSettings()`.

## Offline, with no account

No API key and no network are needed to enforce the example manifest. The script
below passes an `agent_id` and the example manifest, which are optional. It runs as written: a scripted model stands in for a real
one, so it needs no provider key either.

<!-- sample: crewai/offline -->
```python
"""Offline: a CrewAI crew governed by the integration example, no account."""
from crewai import Agent, Crew, Task
from crewai.llms.base_llm import BaseLLM
from crewai.tools import tool

from kyvvu import Kyvvu
from crewai.hooks import HookAborted
from importlib.resources import files
from kyvvu_engine import load_manifest_policies
from kyvvu.schemas import RiskClassification
from kyvvu_crewai import KyvvuCrewAIListener

class ScriptedLLM(BaseLLM):
    """Replays scripted replies; stands in for a real model."""

    replies: list[str]
    calls: int = 0

    def call(self, messages, **kwargs):
        self.calls += 1
        return self.replies[min(self.calls, len(self.replies)) - 1]

    def get_input_tokens_count(self, messages, tools=None, response_model=None):
        return 0  # Scripted replies use no tokens; CrewAI warns if it must estimate.

@tool("search_web")
def search_web(query: str) -> str:
    """Search the web."""
    return "Article 50 of the EU AI Act sets transparency obligations."

llm = ScriptedLLM(model="scripted", replies=[
    'Thought: I should search.\nAction: search_web\nAction Input: {"query": "EU AI Act Article 50"}',
    "Thought: I know the answer.\nFinal Answer: Article 50 sets transparency obligations.",
])
researcher = Agent(
    role="Researcher", goal="Answer questions about AI governance",
    backstory="You research public sources.", llm=llm, tools=[search_web],
)
task = Task(
    description="What does {topic} require?", expected_output="One sentence",
    agent=researcher,
)
crew = Crew(agents=[researcher], tasks=[task])

kv = Kyvvu(
    agent_id="research-crew",
    risk_classification=RiskClassification.LIMITED,
    read_only_tools=["search_web"],
    policies=load_manifest_policies(str(files("kyvvu_crewai") / "manifests" / "example.yaml")),
    log_location="none",  # "stdout" (the offline default) prints the trace
)
listener = KyvvuCrewAIListener(kv)

try:
    result = listener.kickoff(crew, inputs={"topic": "EU AI Act Article 50"})
    print(result)
except HookAborted as exc:
    print(f"Policy blocked: {exc}")
```
<!-- /sample -->

Saved as `crew.py` and run with `python crew.py`, it prints (timestamps and warning locations omitted; task IDs shown as `<task-id>`):

<!-- sample: crewai/offline-output -->
```text
kyvvu_engine.io.runner INFO Loaded 6 policies from the local policy source (inline policies=).
kyvvu_engine.io.runner INFO task <task-id> ended — 7 steps (task.start×1, step.message×2, step.model×2, step.resource×1, task.end×1)
Article 50 sets transparency obligations.
```
<!-- /sample -->

The tool ran, because the example manifest allows a read, and the crew's answer came back.

- `agent_id` is optional offline. Without it, the agent key is the ID. Without platform
  credentials nothing registers, so policies that run at registration are inert, and
  step policies still enforce.

- For a manifest that only allows declared tools, pass `declared_tools=["search_web"]` or set
  `KV_DECLARED_TOOLS=search_web`. The trace location can come from `KV_LOG_LOCATION` (a file path keeps it).
  Set `log_location="stdout"` or leave it out to see the trace.

- Without `policies=`, the client uses the example manifest of `kyvvu_crewai` and logs a
  warning that says so. For a manifest of your own, set `KV_POLICY_FILE=my-manifest.yaml`
  or pass `policy_file=`.

### When a policy blocks a call

Run the same script with a tool that deletes something: replace every `search_web` with
`delete_page`, and leave out the `read_only_tools` line. The example manifest blocks the tool
before its body runs, because nobody approved it. The run goes on, because the call only needs
an approval, and the model reads that. A real model can then ask for the approval or say that
it could not delete the page. The scripted model gives its second reply, whatever it reads:

<!-- sample: crewai/blocked-output -->
```text
kyvvu_engine.io.runner INFO Loaded 6 policies from the local policy source (inline policies=).
kyvvu_engine.io.runner INFO policy violation: task=<task-id> step='delete_page' action=block risk=1.00 (1 violations)
kyvvu_engine.io.runner INFO task <task-id> ended — 7 steps (task.start×1, step.message×2, step.model×2, step.resource×1, task.end×1)
Article 50 sets transparency obligations.
```
<!-- /sample -->

To run such a tool, [ask for an approval](#native-human-approval-before-a-call).

A block for any other reason ends the run: `listener.kickoff()` raises CrewAI's `HookAborted`,
which the script catches and prints as `Policy blocked: ...`.

Such a block is reported once, by the engine's `policy violation` line, and the
exception carries it to your code. CrewAI itself would also log the abort as
`crewai.flow.runtime ERROR Error executing listener call_llm_and_parse: Step
'send_email' blocked ...` and print two `[CrewAIEventsBus] Warning: Event
pairing mismatch` lines while it unwinds the crew; the listener quiets those
three for a Kyvvu block only. Any other failure is left as CrewAI reports it:
a model that raises, for example, logs that ERROR line once per attempt (CrewAI
retries a failed task up to the agent's `max_retry_limit`, so with the default
of 2 it appears three times), prints no pairing warnings, and `kickoff()`
raises the model's own exception. On the
[direct `crew.kickoff()` path](#calling-crewkickoff-directly) the ERROR line is
quiet too, but the two pairing warnings still print, and CrewAI raises its own
`HookAborted` with the same policy message.

### When a tool call only needs an approval

A tool call that only needs a passed human gate does not end the run. The tool does
not run, the blocked step stays in the trace, and the model reads that the call needs an
approval. A tool of the crew can record that approval with
[`listener.gate()`](#recording-a-gate-from-inside-the-crew), and the agent can then make a
new call. Without a passed gate, the new call is blocked too. If the agent gives up, the
run ends normally with `task.end`.

This is only for tool calls. A model call, the input or the final answer that needs an
approval still ends the run, and so does every block for another reason.

- With `bind: action` the gate must name the call, and the agent does not know the id of
  its next call. Use [native human approval](#native-human-approval-before-a-call) for that.
- With function calling, CrewAI uses the result of a `result_as_answer` tool as the final
  answer, also when the call was blocked. The agent then cannot try again.

## Mark an answer as made by AI

`listener.kickoff()` records the crew's final answer as a `step.message POST`
named `crew_output`. A manifest can ask for a check before that step.
`eu-ai-act-minimal.yaml` in [Kyvvu/manifests](https://github.com/Kyvvu/manifests)
does: two policies on Article 50 of the EU AI Act warn (`high`, risk 0.75) when the
model's answer reaches a person with no gate recorded after the model call. The
content is then not marked as AI-generated (Art. 50(2)), and the person was not told
they are dealing with an AI (Art. 50(1)). It is a warning, not a block: the crew's
result is returned, the verdict is recorded on the step
(`meta["kyvvu.eval"].action` is `warn`), and with the platform each violated policy
opens an incident. The packaged example manifest does not have these policies.

The remedy is a passing `step.gate` recorded after the last model call and
before the answer is delivered: the point where your application marks the
content and discloses that it comes from an AI. In a crew, record it with
`listener.gate()` from a [task guardrail](#recording-a-gate-from-inside-the-crew),
which CrewAI runs at exactly that point. The same warning on a decorator agent
is explained in
[Your first agent](https://docs.kyvvu.com/getting-started/first-agent#why-the-demo-agent-shows-compliance-warnings).

The `UserWarning` names the line in **your** code that called
`listener.kickoff()`, not a line inside Kyvvu or CrewAI. Python shows it once
per location; `warnings.simplefilter("error", UserWarning)` turns it into an
exception.

## Recording a gate from inside the crew

`listener.gate(name, *, decision, kind="human", **properties)` records a
completed `step.gate` in the task of the kickoff that is running:

- `decision` is `"pass"` or `"deny"`, recorded as `output.decision`.
- `kind` is `"human"` (a person decided) or `"guardrail"` (code decided),
  recorded as `properties.kind`.

- Any further keyword is recorded as a property of the gate (I-JSON values
  only, because policies read them). The CrewAI task description is added
  under `properties.crewai`.

Call it from code CrewAI runs during the kickoff: a task guardrail, a task
callback, or a tool. CrewAI runs that code with no Kyvvu task selected,
so `kv.add_step()` cannot record there; `listener.gate()` finds the kickoff the
same way the listener attributes the crew's tool and model calls, so two
kickoffs running at once each record into their own task. Called anywhere else,
it raises `KyvvuConfigError`. A `kind` or `decision` outside the values above
raises `ValueError`, as `kv.add_step()` does.

A task guardrail runs after the agent's last model call and before the crew
returns its answer, which is where `eu-ai-act-minimal.yaml` wants the gate. This script
marks the answer and records the gate there, and runs as written with no
account, network or provider key:

<!-- sample: crewai/disclosure -->
```python
"""Offline, with a disclosure gate: no Art. 50 warning on crew_output."""
from crewai import Agent, Crew, Task
from crewai.llms.base_llm import BaseLLM

from kyvvu import Kyvvu
from importlib.resources import files
from kyvvu_engine import load_manifest_policies
from kyvvu.schemas import RiskClassification
from kyvvu_crewai import KyvvuCrewAIListener

DISCLOSURE = "\n\n(This answer was generated by an AI system.)"

class ScriptedLLM(BaseLLM):
    """Replays scripted replies; stands in for a real model."""

    replies: list[str]
    calls: int = 0

    def call(self, messages, **kwargs):
        self.calls += 1
        return self.replies[min(self.calls, len(self.replies)) - 1]

    def get_input_tokens_count(self, messages, tools=None, response_model=None):
        return 0  # Scripted replies use no tokens; CrewAI warns if it must estimate.

kv = Kyvvu(
    agent_id="briefing-crew",
    risk_classification=RiskClassification.LIMITED,
    policies=load_manifest_policies(str(files("kyvvu_crewai") / "manifests" / "example.yaml")),
    log_location="none",
)
listener = KyvvuCrewAIListener(kv)

def disclose(output):
    """Task guardrail: mark the answer as AI-generated, then record the gate."""
    output.raw += DISCLOSURE
    listener.gate("ai_disclosure", kind="guardrail", decision="pass", marking="appended notice")
    return True, output

llm = ScriptedLLM(model="scripted", replies=[
    "Thought: I know the answer.\nFinal Answer: Article 50 sets transparency obligations.",
])
writer = Agent(
    role="Writer", goal="Answer questions about AI governance",
    backstory="You write short briefings.", llm=llm,
)
task = Task(
    description="What does {topic} require?", expected_output="One sentence",
    agent=writer, guardrail=disclose,
)
crew = Crew(agents=[writer], tasks=[task])

result = listener.kickoff(crew, inputs={"topic": "EU AI Act Article 50"})
print(result)
```
<!-- /sample -->

Saved as `crew_gate.py` and run with `python crew_gate.py`, it prints
(timestamps omitted; task IDs shown as `<task-id>`):

<!-- sample: crewai/disclosure-output -->
```text
kyvvu_engine.io.runner INFO Loaded 6 policies from the local policy source (inline policies=).
kyvvu_engine.io.runner INFO task <task-id> ended — 6 steps (task.start×1, step.message×2, step.model×1, step.gate×1, task.end×1)
Article 50 sets transparency obligations.

(This answer was generated by an AI system.)
```
<!-- /sample -->

The trace reads `step.model`, then the `ai_disclosure` gate, then `crew_output`, so
both Article 50 policies pass on `crew_output` when you use `eu-ai-act-minimal.yaml`.

A `deny` decision is a record, not a block. `listener.gate(...,
decision="deny")` does not raise and does not stop the crew. A denied gate
does not satisfy the disclosure policy, so `crew_output` then still warns (the
marking policy only asks that some gate sits between the model call and the
delivery). A guardrail that wants CrewAI to retry the task, or to stop, must
also return CrewAI's failure result:

<!-- sample: crewai/review -->
```python
def review(output):
    approved = reviewer_approves(output.raw)  # your own check
    listener.gate("human_review", kind="human", decision="pass" if approved else "deny")
    return (True, output) if approved else (False, "Rejected by the reviewer")
```
<!-- /sample -->

## Native human approval before a call

CrewAI tool and model hook contexts provide `request_human_input()`. The
listener's helper records a pending human gate while that prompt waits,
passes only on the literal answer `approve`, and records a denial and raises
`HookAborted` for every other answer. It must run before the listener's
before-call governance hook, so register the approval hook first:

```python
from crewai.hooks import register_before_tool_call_hook
from kyvvu_crewai import KyvvuCrewAIListener

def approve_sensitive_call(context):
    if context.tool_name == "delete_record":
        listener.approval(context, "Allow this deletion?", name="approve_deletion")

register_before_tool_call_hook(approve_sensitive_call)
listener = KyvvuCrewAIListener(kv)
result = listener.kickoff(crew)
```

This uses CrewAI's synchronous console prompt. It does not provide persisted
resume of an interrupted kickoff. `listener.gate()` remains available for
recording a decision already made by a task guardrail or application code.
A policy block on the gate itself stops it before the question is asked.

## How enforcement works

`listener.kickoff()` runs the crew inside a Kyvvu run scope. It evaluates the
complete final response as `step.message POST` in the calling thread before
returning the original CrewAI output. A blocked response is recorded once as a
blocked step, closes the task as `task.error`, and raises
CrewAI's `HookAborted`. Tool and model calls are enforced earlier by CrewAI's
synchronous before-call hooks, and a blocked tool or model call also reaches
the caller as CrewAI’s `HookAborted`, with the policy error as its cause, unless a tool
call [only needs an approval](#when-a-tool-call-only-needs-an-approval).

### Calling `crew.kickoff()` directly

Tool and model calls are enforced the same way, and **the final answer is
evaluated too, but it cannot be withheld**. CrewAI's event bus delivers the
answer to the caller of `crew.kickoff()` whatever the handler decides, so a
blocking outbound message policy records the `crew_output` step as blocked,
files an incident, ends the task with `task.error` and sets
`listener.is_blocked`, while the caller still receives the answer. When a
loaded step policy could apply to that message, the listener says so once per
run:

<!-- sample: crewai/direct-output -->
```text
kyvvu_crewai.crewai WARNING CrewAI's event bus cannot stop direct crew.kickoff() from delivering a blocked final answer; use listener.kickoff(crew, inputs=...) to withhold it
```
<!-- /sample -->

Use `listener.kickoff()` whenever a blocked final answer must not reach the caller.

## `mcp` and CVE-2026-59951

CrewAI 1.15.29 and later require `mcp>=1.30.0,<2`, and the tested lock uses
CrewAI 1.15.47 with `mcp` 1.30.0, which carries the 1.x fix for
[CVE-2026-59951 (GHSA-84m7-p3x7-pcfv)](https://github.com/modelcontextprotocol/python-sdk/security/advisories/GHSA-84m7-p3x7-pcfv).
The install above therefore needs no override: pip and uv resolve the fixed
`mcp` from CrewAI's own metadata, and the environment checks clean:

<!-- sample: framework-install/crewai-check -->
```bash
pip check
```
<!-- /sample -->

which prints `No broken requirements found.`

CrewAI 1.15.21 to 1.15.28, the older end of kyvvu-crewai's range, pin
`mcp~=1.28.1`, which is affected: in those versions a stateful Streamable HTTP
server can retain unlimited session state. An environment that already holds
one of those releases keeps that `mcp` until CrewAI itself is upgraded to
1.15.29 or later. If you added an `override-dependencies` entry or a
post-install `mcp` upgrade to work around the old pin, you can remove it.

## What Kyvvu sees

<!-- BEGIN GENERATED COVERAGE -->

| Event | AAG mapping or reason ignored | Capture |
| --- | --- | --- |
| on_message_in | `message_in` → step.message GET | Captured |
| on_message_out | `message_out` → step.message POST | Captured |
| AgentEvaluationCompletedEvent | Ignored: AgentEvaluationCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | AgentEvaluationCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| AgentEvaluationFailedEvent | Ignored: AgentEvaluationFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | AgentEvaluationFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| AgentEvaluationStartedEvent | Ignored: AgentEvaluationStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | AgentEvaluationStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| AgentExecutionCompletedEvent | Ignored: AgentExecutionCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | AgentExecutionCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| AgentExecutionErrorEvent | Ignored: AgentExecutionErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | AgentExecutionErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| AgentExecutionStartedEvent | Ignored: AgentExecutionStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | AgentExecutionStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| AgentReasoningCompletedEvent | Ignored: AgentReasoningCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | AgentReasoningCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| AgentReasoningFailedEvent | Ignored: AgentReasoningFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | AgentReasoningFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| AgentReasoningStartedEvent | Ignored: AgentReasoningStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | AgentReasoningStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| CrewKickoffCompletedEvent | `crew_kickoff_completed` → task.end | Captured |
| CrewKickoffFailedEvent | `crew_kickoff_failed` → task.error | Captured |
| CrewKickoffStartedEvent | `crew_kickoff_started` → task.start | Captured |
| CrewTestCompletedEvent | Ignored: CrewTestCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | CrewTestCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| CrewTestFailedEvent | Ignored: CrewTestFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | CrewTestFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| CrewTestResultEvent | Ignored: CrewTestResultEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | CrewTestResultEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| CrewTestStartedEvent | Ignored: CrewTestStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | CrewTestStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| CrewTrainCompletedEvent | Ignored: CrewTrainCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | CrewTrainCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| CrewTrainFailedEvent | Ignored: CrewTrainFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | CrewTrainFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| CrewTrainStartedEvent | Ignored: CrewTrainStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | CrewTrainStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| FlowCreatedEvent | Ignored: FlowCreatedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | FlowCreatedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| FlowFailedEvent | Ignored: FlowFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | FlowFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| FlowFinishedEvent | Ignored: FlowFinishedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | FlowFinishedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| FlowInputReceivedEvent | Ignored: FlowInputReceivedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | FlowInputReceivedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| FlowInputRequestedEvent | Ignored: FlowInputRequestedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | FlowInputRequestedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| FlowPausedEvent | Ignored: FlowPausedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | FlowPausedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| FlowPlotEvent | Ignored: FlowPlotEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | FlowPlotEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| FlowStartedEvent | Ignored: FlowStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | FlowStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| GoalAchievedEarlyEvent | Ignored: GoalAchievedEarlyEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | GoalAchievedEarlyEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| HumanFeedbackReceivedEvent | Ignored: HumanFeedbackReceivedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | HumanFeedbackReceivedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| HumanFeedbackRequestedEvent | Ignored: HumanFeedbackRequestedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | HumanFeedbackRequestedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| KnowledgeQueryCompletedEvent | Ignored: KnowledgeQueryCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | KnowledgeQueryCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| KnowledgeQueryFailedEvent | Ignored: KnowledgeQueryFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | KnowledgeQueryFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| KnowledgeQueryStartedEvent | Ignored: KnowledgeQueryStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | KnowledgeQueryStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| KnowledgeRetrievalCompletedEvent | Ignored: KnowledgeRetrievalCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | KnowledgeRetrievalCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| KnowledgeRetrievalStartedEvent | Ignored: KnowledgeRetrievalStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | KnowledgeRetrievalStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| KnowledgeSearchQueryFailedEvent | Ignored: KnowledgeSearchQueryFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | KnowledgeSearchQueryFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| LLMCallCompletedEvent | Ignored: LLMCallCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | LLMCallCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| LLMCallFailedEvent | Ignored: LLMCallFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | LLMCallFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| LLMCallStartedEvent | `llm_call_started` → step.model | Captured |
| LLMGuardrailCompletedEvent | Ignored: LLMGuardrailCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | LLMGuardrailCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| LLMGuardrailFailedEvent | Ignored: LLMGuardrailFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | LLMGuardrailFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| LLMGuardrailStartedEvent | Ignored: LLMGuardrailStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | LLMGuardrailStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| LLMStreamChunkEvent | Ignored: LLMStreamChunkEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | LLMStreamChunkEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| LLMThinkingChunkEvent | Ignored: LLMThinkingChunkEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | LLMThinkingChunkEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| LiteAgentExecutionCompletedEvent | Ignored: LiteAgentExecutionCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | LiteAgentExecutionCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| LiteAgentExecutionErrorEvent | Ignored: LiteAgentExecutionErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | LiteAgentExecutionErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| LiteAgentExecutionStartedEvent | Ignored: LiteAgentExecutionStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | LiteAgentExecutionStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MCPConfigFetchFailedEvent | Ignored: MCPConfigFetchFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MCPConfigFetchFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MCPConnectionCompletedEvent | Ignored: MCPConnectionCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MCPConnectionCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MCPConnectionFailedEvent | Ignored: MCPConnectionFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MCPConnectionFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MCPConnectionStartedEvent | Ignored: MCPConnectionStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MCPConnectionStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MCPToolExecutionCompletedEvent | Ignored: MCPToolExecutionCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MCPToolExecutionCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MCPToolExecutionFailedEvent | Ignored: MCPToolExecutionFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MCPToolExecutionFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MCPToolExecutionStartedEvent | Ignored: MCPToolExecutionStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MCPToolExecutionStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MemoryQueryCompletedEvent | Ignored: MemoryQueryCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MemoryQueryCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MemoryQueryFailedEvent | Ignored: MemoryQueryFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MemoryQueryFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MemoryQueryStartedEvent | Ignored: MemoryQueryStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MemoryQueryStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MemoryRetrievalCompletedEvent | Ignored: MemoryRetrievalCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MemoryRetrievalCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MemoryRetrievalFailedEvent | Ignored: MemoryRetrievalFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MemoryRetrievalFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MemoryRetrievalStartedEvent | Ignored: MemoryRetrievalStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MemoryRetrievalStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MemorySaveCompletedEvent | Ignored: MemorySaveCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MemorySaveCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MemorySaveFailedEvent | Ignored: MemorySaveFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MemorySaveFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MemorySaveStartedEvent | Ignored: MemorySaveStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MemorySaveStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MethodExecutionFailedEvent | Ignored: MethodExecutionFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MethodExecutionFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MethodExecutionFinishedEvent | Ignored: MethodExecutionFinishedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MethodExecutionFinishedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MethodExecutionPausedEvent | Ignored: MethodExecutionPausedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MethodExecutionPausedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| MethodExecutionStartedEvent | Ignored: MethodExecutionStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | MethodExecutionStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| PlanRefinementEvent | Ignored: PlanRefinementEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | PlanRefinementEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| PlanReplanTriggeredEvent | Ignored: PlanReplanTriggeredEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | PlanReplanTriggeredEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| StepObservationCompletedEvent | Ignored: StepObservationCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | StepObservationCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| StepObservationFailedEvent | Ignored: StepObservationFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | StepObservationFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| StepObservationStartedEvent | Ignored: StepObservationStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | StepObservationStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| TaskCompletedEvent | Ignored: TaskCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | TaskCompletedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| TaskEvaluationEvent | Ignored: TaskEvaluationEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | TaskEvaluationEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| TaskFailedEvent | Ignored: TaskFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | TaskFailedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| TaskStartedEvent | Ignored: TaskStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | TaskStartedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| ToolExecutionErrorEvent | Ignored: ToolExecutionErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | ToolExecutionErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| ToolSelectionErrorEvent | Ignored: ToolSelectionErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | ToolSelectionErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| ToolUsageErrorEvent | Ignored: ToolUsageErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | ToolUsageErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| ToolUsageFinishedEvent | Ignored: ToolUsageFinishedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | ToolUsageFinishedEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| ToolUsageStartedEvent | `tool_shell_write` → step.exec; `tool_shell` → step.exec; `tool_code` → step.exec; `tool_sql` → step.resource {{ sql_verb }}; `tool_url` → step.resource {{ tool_verb }}; `tool_file_writer` → step.resource {{ tool_verb }}; `tool_file` → step.resource {{ tool_verb }}; `tool_default` → step.resource {{ tool_verb }} | Captured |
| ToolValidateInputErrorEvent | Ignored: ToolValidateInputErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. | ToolValidateInputErrorEvent has no independent AAG mapping. Nested lifecycle events enrich the crew task; model and tool results settle the synchronous call hooks. Other event families are not subscribed to. |
| native_gate | `native_gate` → step.gate | Captured |

Catalogue sources:
- [CrewAI 1.15.47 event listener reference; snapshot 2026-12-01](https://docs.crewai.com/en/concepts/event-listener)
- [CrewAI synchronous model/tool call hooks](https://docs.crewai.com/en/learn/execution-hooks)

<!-- END GENERATED COVERAGE -->

## Version support

- crewai: `>=1.15.21,<2`.

These are the declared supported ranges. The event catalogue pins the reference version and documentation snapshot used for its evidence; it does not certify every version in the range.

## Known limitations

### AAG action kinds and verbs never emitted

The default event template never emits step.exec, step.credential or step.self. Explicit listener.gate() and listener.approval() calls use its native_gate rule to emit step.gate. The verb of a tool comes from its name, and is POST when the name does not say; read/write declarations and custom templates refine this. task.idle is not emitted. Policies on absent kinds or verbs never fire under the default mapping.

### Captured but ignored events and reasons

See the generated table above for individual events and reasons, and [LangChain capture conventions](https://docs.kyvvu.com/integrations/langchain/#captured-but-ignored-events-and-reasons).

### Operations with no event

Direct work inside tools and unsupported event families (including independent flows, training, knowledge and memory activity) have no independently governed action.

### Decisions that cannot be enforced and fallback behavior

Input above the engine's payload limit is denied before the action runs.

Synchronous hooks abort blocked tool/model calls. The run continues after a tool call that only needs a passed human gate. Visible Python warnings allow execution to continue. The event bus cannot stop a final response delivered by direct crew.kickoff(); use listener.kickoff(crew) to withhold it. Use listener.approval(context, question) from a preceding call hook for CrewAI’s native synchronous human prompt; only an explicit approve answer passes. Interrupted kickoffs have no persisted approval resume.

For per-call approval, set `bind: action` in the `step_requires_gate`
policy parameters with `gate_kind: human` and the protected `target_kinds`.
Every governed call has a non-empty `properties.call_id`; its passed human gate
records the same value in `properties.approves`. The engine checks that equality,
so another branch's approval cannot authorize this call. Parallel nodes, `Send`,
subgraphs and asynchronous tasks may interleave without borrowing approval.
Request a fresh approval for each call. CrewAI hook contexts keep approvals
separate even when asynchronous tasks ask identical questions.

For final-response blocks, only `listener.kickoff(crew)` raises CrewAI's
`HookAborted` to the caller, with the original `KyvvuBlockedError` as its cause.
Direct `crew.kickoff()` collects completion-listener exceptions and can return
the blocked answer. Kyvvu still records `task.error`, never `task.end`, and
exposes `listener.is_blocked` and `listener.blocked_exception`; discard that
returned answer. Completion-listener exceptions cannot change the direct kickoff return path.

Kyvvu checks a tool's arguments a second time, after CrewAI has filled in defaults and cleaned
them up, and just before the tool runs. If the tool fails and CrewAI tries the same call again,
the tool gets the same checked arguments. See
[LangChain final input enforcement](https://docs.kyvvu.com/integrations/langchain/#final-input-enforcement).

There are two exceptions:

- With function calling, the second check is skipped for a tool class that has its own `run`
  method and does not call the original one.
- If another hook runs the same tool after Kyvvu's hook, the second check applies to that run
  and not to the agent's call.
