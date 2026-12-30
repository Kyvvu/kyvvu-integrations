# Changelog

## [2.1.1] - 2026-12-30

2.1.0 was not published to PyPI; its entries below apply to this release.

- **Fixed:** the README installs `kyvvu-langchain[middleware]`, which `examples/middleware.py` needs.

## [2.1.0] - 2026-12-29

- **Changed:** `example.yaml` is now the same file in every integration, with six policies. Deleting and running code
  need an approval, nothing is sent after reading personal data, and more than 25 tool or model calls in a task
  and an unclassified step give a warning.
- **Changed:** `KyvvuMiddleware` checks the calls of a sub-agent, and of a tool that another tool calls, and records them
  in the task of the agent. It did not see these calls before. A limit such as "at most 25 tool calls per task" now
  counts them too, so an agent with sub-agents reaches the limit sooner.
- Allow the same `KyvvuMiddleware` object on an agent and its sub-agent. This raised `KyvvuConfigError`.
- The message to the model about a call that was rejected or needs an approval names that call. For a call of a
  sub-agent it named the tool that runs the sub-agent.
- Add `sql-agent.yaml`, for an agent with the SQL toolkit or the requests tools of LangChain.
- **Breaking:** a tool that works on a file is recorded with `target.resource_type: file` and the path in `target.host`, and
  a tool that opens a web address with `target.resource_type: url`, `target.trust: external` and the address in
  `target.host`. Both had `target.resource_type: tool`. The template finds them by the names of the arguments.
- **Changed:** a step on a secret file, such as `.env`, has `data.classification: secret`. A shell command that writes a file
  has the file in `target.host`.
- **Changed:** `properties.command` of a code or shell tool holds the command itself, found by the name of its
  argument. A policy on `properties.command` no longer has to match the text of all arguments.
- **Changed:** `requests_get` of the requests toolkit is recorded as `GET`. It was a `POST`, because its name starts with another word.
- **Changed:** the final answer to the user has `message.channel: user`, and so has the message of the user.
- **Changed:** `properties.tags` of a tool call holds only the tags of the tool itself, with the callback handler and
  with `KyvvuMiddleware`. The tags of runs, models and retrievers are no longer recorded. What a policy needs to know
  about the run goes in `metadata["kyvvu"]` of the run config, see "Run information" in the docs. The callback handler
  refuses a tool call that has tags and does not go through LangChain's own `run()`, because it cannot tell whose
  they are.
- **Changed:** when the tool changes its arguments before it runs, the properties and the verb now describe the final
  arguments. They described the arguments of the model.
- The example manifest is the file that every integration ships. Its two approval policies have `gate_kind: human`
  and no `bind: action`, so an approval also covers a later call in the task that needs the same gate. Add
  `bind: action` to an approval policy in your own manifest when each call needs its own approval.
- **Changed:** a run that pauses with LangGraph's `interrupt()` keeps its task open, and the run that resumes it
  with `Command(resume=...)` continues that task. Policies still see the steps from before the pause. It was a new
  task. A resume in another process, with another `Kyvvu` client or after the task expired raises `KyvvuConfigError`.
  A run that resumes with `None` after `interrupt_before`, `interrupt_after` or an error is still a new task, and
  the handler logs a warning that says so. So is the resume of a graph that runs inside another runnable. Only an
  interrupt that ends a direct child of the top-level run pauses the task: a graph with its own checkpointer that a
  tool starts pauses by itself, and the answer of the outer run is checked as before.
- **Changed:** a tool call records the verb of the tool's name: `DELETE` for `delete_customer`, and `GET` for
  `lookup_customer` without a declaration, because the name starts with a read word. A name that does not say
  what the tool does, or that has the read word later, such as `tavily_search`, still records `POST`.
  A policy with `target_verb: POST` no longer covers a tool that now records another verb.
- **Changed:** code and shell tools such as `terminal` and `python_repl` are recorded as `step.exec` with their
  `command`, and `write_todos` as `step.self`. A policy on `step.resource` no longer covers them.
- **Changed:** a tool that runs a SQL query, such as `sql_db_query`, records the verb of its statement, so
  `DROP TABLE` is a `DELETE`.
- Add `KyvvuMiddleware` for `create_agent`, in the new `middleware` extra. It checks each
  tool call before its body runs, with the arguments available to policies by name.
- The `middleware` extra requires `langchain-core>=1.3.0`. With an older version, metadata from a
  LangSmith trace header can replace the properties that a tool declares.
- Add `KyvvuLangChainHandler.tool_input()` and `final_input()`. A subclass can override them
  to change how a tool's arguments are recorded; the handler still records them as text.
- Fix a tool body that calls another tool with callbacks disabled: it no longer fails with
  an `action_id` that is already used.
- Fix `KyvvuLangChainHandler` with LangSmith tracing on: tool, model and retriever calls inside
  an agent's middleware, or inside a `@traceable` function that the agent calls, are recorded in
  the agent's task.
- Fix `KyvvuLangChainHandler` with LangSmith tracing on: an agent that starts inside a `@traceable`
  function is no longer refused. It opens its own task, as it does with tracing off. A trace header
  alone still opens no task.
- **Fixed:** a LangSmith trace header that names a run of an open task no longer puts a new call in that
  task; the call is refused. This also refuses a call in a new thread that only gets
  `tracing_context(parent=...)`: run it in a copy of the agent's context instead.
- **Fixed:** a call whose config sets `run_id` to the id of a run in another open task no longer joins or disturbs
  that task; the call is refused.
- The README, the docs page and the skill show both ways to add Kyvvu, the middleware and the callback handler, with
  a table for choosing one and a quickstart for each. Approval, recovery after a block and the limits of the
  middleware moved from the README to the docs page.
- **Changed:** `KyvvuMiddleware` checks each call that reaches the model before it runs and records it as
  `step.model`, with the same fields as the callback handler. A call that another middleware repeats, or makes with
  a fallback model, is a step of its own. A blocked model call ends the run, with every value of `on_block`. A
  policy on `step.model`, or one that counts steps, now applies to an agent with the middleware. The middleware also
  records a model that another middleware calls with the callbacks of the model or tool node.
- Add `KyvvuMiddleware(on_block="ask")`. When a passed gate is all that a tool call is missing, the middleware
  pauses the run with LangGraph's `interrupt()` before the call is recorded as blocked. Resume with
  `Command(resume=approval_answer(item.value, approved))`. The answer is recorded as the human gate of this call,
  also for a policy with `bind: action`. After an approval the tool runs once. After a rejection it does not run and
  the model gets an error message. Without a checkpointer the call is blocked, and the message says that one is
  needed. Every other block still ends the run, and the default stays `"error"`.
- `KyvvuLangChainHandler(kv, on_block="ask")` asks in the same way, and with the same answer. After a rejection a
  callback handler raises `KyvvuBlockedError`, because a callback cannot return a message to the model.
- The question shows the arguments that the tool receives, after every other middleware has changed them.
- A tool can state its own verb and kind: `metadata={"kyvvu": {"verb": "DELETE"}}` on the tool, and optionally
  `"kind": "step.message"`. They win over the rules that look at the tool's name, in the new template rules
  `tool_declared` and `tool_declared_exec`, and they are not also recorded as properties. A verb alone is a
  `step.resource` call. A tool in the client's `write_tools` is still never recorded as `GET`. An unknown verb
  or kind raises `KyvvuConfigError` with the allowed values. Only the tool's own metadata counts: `verb` and
  `kind` in the metadata of a run config or a trace header are ignored, with a warning. A custom template reads
  them from the new context key `declared`.
- **Fixed:** `KyvvuLangChainHandler` checks a default value that only a tool's `_run` or `_arun` has. The value was not in the
  arguments that policies see, so the tool could run with it unchecked. A tool whose sync and async functions
  have different defaults is refused with `KyvvuConfigError`.
- A caught block that only needs a passed human gate no longer fails the run. If the agent
  never passes the gate, the run now ends with `task.end`; the blocked step stays in the trace.
- `KyvvuMiddleware()` also works with an API key, for example after `kyvvu connect`. It registers the
  agent when it is created and uses the policies of the platform. A wrong key or an unreachable platform
  without a cached registration raises there. It raised `KyvvuConfigError` before.
- Add `KyvvuMiddleware(on_block="continue")`, which returns such a block to the model as an
  error message. By default a block still ends the run.
- A run whose task was evicted before it finished raises `KyvvuConfigError` instead of
  `TaskClosedError`.
- **Changed:** without an API key and without a manifest, `KyvvuLangChainHandler` uses the example manifest of this
  package, and says so in the log. It used the example of the decorator.

## [2.0.1] - Unreleased

- Release 2.0, rebuilt with the engine 2.0.2 release. 2.0.0 was a release candidate and was never published.

## [2.0.0] - Unreleased

- Standardize public terminology on behavior and decorator integration; CLI plugin kinds are `framework` and `harness` (replacing `library` and `host`). This is a clean 2.0 break without aliases.

- **Pre-release breaking change:** resume approval with `approval_answer(interrupt_value, approved)`
  exported by both packages; bare booleans are refused. Request tokens bind name,
  question and optional call fingerprint using public interrupt values, without
  checkpoint reads or private runtime keys. Supports async nodes, interleaved
  native interrupts, exit durability and delayed savers.

- Preserve checkpointed approval answers across node replay and fresh handler instances; bind each answer to its next captured call.

- Add integration metadata, the standard documentation and skill placeholders, and an offline example using the packaged manifest.

- **Breaking:** LangGraph moved to `kyvvu-langgraph`. Install it and use
  `from kyvvu_langgraph import KyvvuLangGraphHandler`; `kyvvu_langchain` no longer exports this handler.

- Ship example manifests in the integration wheel; remove the retired policy-content dependency.

## [1.1.0] - 2026-11-13

- **Changed:** released with the 1.1.0 release set; no functional changes.

## [1.0.0] - 2026-10-30

Released with `kyvvu-engine` 1.0.0, at the release set's version; 0.2.0 was
never published, and its changes ship here. The 1.0 public surface is listed
on the [stability page](https://docs.kyvvu.com/reference/stability).


- **Changed:** depends on `kyvvu-templates>=1.0.0,<2.0.0`, which now ships
  the behavior templates the engine no longer exports.

- **Changed:** requires `kyvvu>=1.0.0,<2.0.0`; 0.1.0's `kyvvu<0.24.0` could not install beside kyvvu 1.0.
- **Breaking:** requires Python 3.11 or newer (`requires-python = ">=3.11"`), with `kyvvu-engine` 1.0.

## [0.1.0] - 2026-10-17

- First release of the LangChain and LangGraph adapters.
- Each handler declares `emitted_events`, every event it puts in a template
  context; a context for any other event is refused. The built-in LangGraph
  template no longer carries a `task.end` rule for `on_agent_finish`, which
  neither handler emits: the root `on_chain_end` closes the task.
