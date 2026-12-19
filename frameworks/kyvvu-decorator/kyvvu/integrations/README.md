<a id="kyvvu-client-integrations"></a>

# Framework integrations

Framework adapters that bind a third-party agent framework's event stream to
the Kyvvu atomic-behavior vocabulary, so policies are evaluated in-process
before each step executes.

- **Functional documentation**: https://docs.kyvvu.com/integrations

---

For the `kyvvu` commands below, install the CLI separately with
`pip install kyvvu-cli`.

## Three integration patterns

Kyvvu integrates by *pattern*, not per-platform. There are three:

| Pattern | Entry point | Use for |
|---|---|---|
| **Decorator** | `@kv.step` | Custom Python agents |
| **Callback** | `KyvvuLangChainHandler` / `KyvvuLangGraphHandler` | LangChain and LangGraph |
| **Listener** | `KyvvuCrewAIListener` | CrewAI (wired to the event bus) |

All three share the same machinery via `FrameworkAdapter` (`_base.py`):
template matching, task lifecycle emission, two-phase step emission
(`_emit_step` / `_record_step`), and a circuit-breaker hook on block.

---

## How the callback/listener adapters work

`KyvvuLangChainHandler` extends LangChain's `BaseCallbackHandler` *and*
`FrameworkAdapter`. It is a **pure adapter**: it accepts an already-constructed
`Kyvvu` instance and binds the callback stream to it. It does not manage
identity acquisition — the caller configures and (optionally) registers the
`Kyvvu` instance first.

Each callback method builds a context dict and delegates to the base class,
which runs it through the framework's behavior template. Events map to the
v0.05 atomic-behavior vocabulary:

| LangChain callback | Kyvvu kind | Notes |
|---|---|---|
| `on_chain_start` (top-level) | `task.start` | Opens the task; also emits a `step.message` for the user input |
| `on_chain_end` (top-level) | `task.end` | Closes the task; emits a `step.message` for the response. `on_agent_finish` records nothing: the root chain end closes the task |
| `on_chain_error` (top-level) | `task.error` | Closes the task with an error |
| `on_llm_start` / `on_chat_model_start` | `step.model` | Model name extracted from `serialized.kwargs` |
| `on_tool_start` | `step.resource` | Tool name becomes `step_name` |
| `on_retriever_start` | `step.resource` (GET) | Retrieval step |
| `on_custom_event` | `step.unknown` (template-overridable) | `adispatch_custom_event` |
| any other callback the handler treats as a step, which the template has no rule for | `step.unknown` | Named after the event; a warning is logged once per event. Never dropped |

Nested chains are tracked via `_chain_depth` — only the top-level chain opens
and closes a task. Nested callbacks resolve to the root task via
`_resolve_root` so every step lands in the correct task buffer.

**The handler owns the task it opens.** Do not call `kv.start_task()` around it: if a task is already active in the current context, the handler raises `KyvvuConfigError` (and, if an earlier step was blocked, tells you to end that task first). It closes only the tasks it opened, so a task you ended yourself gets no second `task.end`.

**Do not decorate a tool the handler runs.** `@kv.step` on a tool the handler is running would record the call twice, so it raises `KyvvuConfigError`. Decorate helpers the tool calls, or use `kv.add_step(...)` inside the tool.

---

## Usage

Run `kyvvu connect` in your project directory, then start Python there after
it writes `.env`. `KyvvuSettings()` reads `KV_API_KEY`, `KV_API_URL`,
`KV_AGENT_KEY` and `KV_ENVIRONMENT` from that file; exported environment
variables override it. Keep the connected agent key, which the API key is
restricted to.

The adapter takes a constructed `Kyvvu` instance and an optional template
override:

```python
from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings
from kyvvu_langchain import KyvvuLangChainHandler

kv = Kyvvu(settings=KyvvuSettings())
kv.register_agent(name="Math Agent")

handler = KyvvuLangChainHandler(kv)
result = agent.invoke({"input": "2+2"}, config={"callbacks": [handler]})
```

LangGraph uses `langchain_core` callbacks under the hood, so the same handler
works — pass it via `config={"callbacks": [handler]}`. For node metadata and
`GraphInterrupt` → `step.gate` mapping, use the dedicated
`KyvvuLangGraphHandler` (`kyvvu_langgraph.langgraph`), a subclass of
`KyvvuLangChainHandler`.

CrewAI uses a listener wired to the event bus. Install it with
`pip install kyvvu-crewai`. CrewAI pins `pydantic<2.13` and `openai<3`, which
conflict with the Kyvvu API's pydantic pin, so run CrewAI agents in their own
environment.
The LangChain handler installs with `pip install "kyvvu-langchain"`.

```python
from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings
from kyvvu_crewai import KyvvuCrewAIListener

kv = Kyvvu(settings=KyvvuSettings())
kv.register_agent(name="Research Crew")

listener = KyvvuCrewAIListener(kv)
# listener auto-registers on the CrewAI event bus
result = listener.kickoff(crew, inputs={"topic": "AI governance"})
```

### Constructor

```python
KyvvuLangChainHandler(kyvvu, template=kyvvu.default_template)
```

| Parameter | Default | Notes |
|---|---|---|
| `kyvvu` | required | A configured (and registered) `Kyvvu` instance |
| `template` | `kyvvu.default_template` | A `BehaviorTemplate` **replaces** the built-in and governs both the steps and the task boundaries the handler opens. The default sentinel resolves to `KV_TEMPLATE_LOCATION` if set, else the built-in for the adapter's `template_name`. `None` is refused with `KyvvuConfigError`: a callback integration cannot build behaviors without a template |

---

## Block propagation

`KyvvuLangChainHandler.raise_error = True`, so LangChain propagates exceptions
raised inside callbacks. When a policy blocks a step, the engine records the
blocked step (`output.status = "blocked"`, with its evaluation under
`meta["kyvvu.eval"]`) and the adapter re-raises `KyvvuBlockedError` —
halting the chain. A block never ends the task by itself: LangChain then reports
the failure through `on_chain_error`, which closes the handler's task as
`task.error`; code that catches the error inside the chain and carries on has a
task that is still open. Catch it at the top level:

```python
from kyvvu import KyvvuBlockedError

try:
    result = agent.invoke({"input": query}, config={"callbacks": [handler]})
except KyvvuBlockedError as exc:
    print(f"Policy blocked: {exc}")
```

CrewAI's event bus swallows exceptions. Use `listener.kickoff(crew, inputs=...)`
to evaluate the final outbound message on the calling thread and raise
`KyvvuBlockedError` before returning a blocked result. Direct `crew.kickoff()`
calls log a warning when message policies are loaded. The listener also keeps
`is_blocked` / `blocked_reason` for callers inspecting a run scope.

---

## Custom templates

To change how events map to behaviors (e.g. mark a tool as PII-handling, or
classify a tool as a destructive DELETE), supply a custom template:

```python
from kyvvu_templates import BehaviorTemplate
from kyvvu_langchain import KyvvuLangChainHandler

template = BehaviorTemplate.from_path("my_template.yaml")
handler = KyvvuLangChainHandler(kv, template=template)
```

A custom template **replaces** the built-in; nothing falls through to it, and an
event it has no rule for is recorded as `step.unknown`. It must also contain the
rules for the task boundaries the handler opens (`on_chain_start`,
`on_chain_end`, `on_chain_error`), which is checked when the
handler is built. Start from a copy of the built-in:

```bash
kyvvu template show langchain > my_template.yaml
```

The built-in template YAML files ship in `kyvvu/templates/`
(`langchain.template.yaml`, `langgraph.template.yaml`, `crewai.template.yaml`,
`decorator.template.yaml`). The template system (loading, matching,
interpolation) is the `kyvvu_templates` package; `kyvvu.templates.load(name)`
loads a bundled template by short name.

For LangChain/LangGraph, a tool can also self-declare its Kyvvu attributes
co-located with the tool definition via `metadata={"kyvvu": {...}}` (shaped like
a step's `properties`). The handler forwards these — for tools, retrievers, and
models — and deep-merges them **over** the template-matched properties, so the
tool's own labels win on leaf conflicts while template siblings are preserved
(a runtime warning is logged on override). Use the template for fleet-wide
baselines and per-tool metadata for tools you own.

---

## Tests

```bash
cd frameworks/kyvvu-decorator && pytest tests/integrations/ -v

# With coverage
cd frameworks/kyvvu-decorator && pytest tests/integrations/ --cov=kyvvu/integrations --cov-report=html
```

Integration tests that exercise a live API require a running API
(`make dev` from the repo root). Unit tests mock the runner and run standalone.
