# Changelog

## [Unreleased]

- **Changed:** `example.yaml` is now the same file in every integration, with six policies. Deleting and running code
  need an approval, nothing is sent after reading personal data, and more than 25 tool or model calls in a task
  and an unclassified step give a warning.
- **Changed:** code tools are recorded as `step.exec` with their `command`, and a tool that runs a SQL query records the
  verb of its statement. A policy on `step.resource` no longer covers code tools.
- Policies on `input.tool_args` see the arguments of a tool under their own names.
- **Breaking:** a tool that works on a file is recorded with `target.resource_type: file` and the path in `target.host`, and
  a tool that opens a web address with `target.resource_type: url`, `target.trust: external` and the address in
  `target.host`. Both had `target.resource_type: tool`. The template finds them by the names of the arguments.
- **Changed:** a step on a secret file, such as `.env`, has `data.classification: secret`. A shell command that writes a file
  has the file in `target.host`.
- **Changed:** the command of a code or shell tool is found by the name of its argument, so a second argument that is text no
  longer ends up in `properties.command`.
- **Changed:** the final answer to the user has `message.channel: user`, and so has the message of the user.
- **Changed:** when the tool changes its arguments before it runs, the properties and the verb now describe the final
  arguments. They described the arguments of the model.

## [2.1.0] - 2026-12-24

- **Changed:** a tool call records the verb of the tool's name: `DELETE` for `delete_customer`, and `GET` for
  `lookup_customer` without a declaration, because the name starts with a read word. A name that does not say
  what the tool does, or that has the read word later, such as `tavily_search`, still records `POST`.
  A policy with `target_verb: POST` no longer covers a tool that now records another verb.
- **Fixed:** a tool could run with arguments that no policy had checked, when CrewAI filled in a default or
  changed an argument. The final arguments are now checked with function calling too, and a refused call stays
  refused when CrewAI tries it again.
- **Changed:** a tool call that only needs a passed human gate no longer ends the run. The model is told that the
  call needs an approval, and can then make a new call. If it never does, the run ends with `task.end`; the
  blocked step stays in the trace. `listener.is_blocked` stays `False` for such a call.
- Warn when a direct `crew.kickoff()` delivers its answer although its task was evicted.
- A governed kickoff whose task was evicted before it finished raises `KyvvuConfigError`
  instead of `TaskClosedError`.
- **Changed:** without an API key and without a manifest, `KyvvuCrewAIListener` uses the example manifest of this
  package, and says so in the log. It used the example of the decorator.

## [2.0.1] - Unreleased

- Release 2.0, rebuilt with the engine 2.0.2 release. 2.0.0 was a release candidate and was never published.

## [2.0.0] - Unreleased

- Standardize public terminology on behavior and decorator integration; CLI plugin kinds are `framework` and `harness` (replacing `library` and `host`). This is a clean 2.0 break without aliases.

- Preserve CrewAI’s native `HookAborted` for policy vetoes, complete blocked-start audit records, preserve full policy-visible model inputs, and support native hook approval with explicit permission.

- Add integration metadata, the standard documentation and skill placeholders, and an offline example using the packaged manifest.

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
- **Breaking:** requires Python 3.11 to 3.13 (`requires-python = ">=3.11,<3.14"`), with `kyvvu-engine` 1.0. The lock's `filelock>=4.2.1` constraint (CVE-2026-112907, -112913, -112914, -112937) no longer needs a `python_version >= '3.11'` marker.

## [0.1.0] - 2026-10-17

- First release of the CrewAI adapter.
- A successful governed run no longer logs `CrewAI event has no live kickoff`. The listener follows the agent executor's internal `FlowStartedEvent`, keeps each event's parent link so an event handled before its parent on CrewAI's handler pool still resolves, and logs an unattributable event only for a kickoff's completion or failure. The direct `crew.kickoff()` warning now says the final answer is recorded without evaluation.
- `listener.gate(name, *, decision, kind="human", **properties)` records a completed `step.gate` in the running kickoff's task, from a task guardrail, a task callback, or a tool. It resolves the kickoff the way the call hooks attribute tool and model calls, so concurrent kickoffs each record into their own task, and raises `KyvvuConfigError` outside a governed kickoff. A passing gate from a task guardrail clears the bundled baseline's two Article 50 warnings on `crew_output`. A `deny` decision is recorded, not enforced.
- A policy block inside `listener.kickoff()` is reported once: by the engine's `policy violation` line and the `KyvvuBlockedError` the caller receives. CrewAI no longer also logs `crewai.flow.runtime ERROR Error executing listener call_llm_and_parse: ...` for it, nor prints its two `Event pairing mismatch` warnings while the crew unwinds. Only a Kyvvu block is quieted: any other failure keeps CrewAI's ERROR line and warnings, and a caller's own CrewAI `RAISE` or `SILENT` event-context setting is left as it is.
