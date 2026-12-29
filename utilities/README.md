# Integration factory

The guide for writing an integration. Checkout paths are repository-relative;
paths within an integration describe the package being authored. Markdown links
are relative to this document. Coding agents should follow
[AGENT-INSTRUCTIONS.md](AGENT-INSTRUCTIONS.md) from documentation research through
the verified package. Copy `utilities/skeletons/framework/` or
`utilities/skeletons/harness/`, replace the `__tokens__`, and implement the placeholders.
The skeleton is a required minimum: packages may add files. `__module__` is the
Python import package, `__name__` the integration identity, `__distribution__`
the installed distribution and console command, `__harness__` the upstream product,
and `__version_range__` its supported versions. `__title__` is the docs page title. Rename `__manifest__` and
`__test__` to descriptive names. These two filenames accept any YAML manifest
and any `test_*.py`, respectively, in the layout check.

## What an integration is

The engine receives AAG actions. An integration captures the upstream's events,
uses a behavior template to give them meaning, submits the actions, and
returns the decision so a block stops the action before it runs:

Upstream events → mapper (unchanged events) → behavior template → AAG actions →
engine. The decision returns to the upstream for enforcement.

The behavior template is the one place an event gets its meaning. A user
can extend or replace it without changing Python. Every event must be mapped
or explicitly ignored with a reason. Returning the decision is part of the
integration: stop blocked actions before execution, present warnings through
the upstream, and obtain gate answers through the upstream's approval mechanism.

## The standard form

One package holds one integration:

- Package root: `integration.yaml`, `pyproject.toml`, `README.md`,
  `CHANGELOG.md`, `LICENSE`.
- Import module `kyvvu_<name>/`: `__init__.py`, `mapper.py`,
  `templates/<name>.template.yaml`, `manifests/*.yaml`.
- Event evidence: `events/README.md`, `catalogue.yaml`, `ignored.yaml`, `captured.yaml`.
- Runnable example: `examples/offline.py`; package tests: `tests/test_*.py`.
- Documentation and coding-agent skill: `docs/index.md`, `skill/SKILL.md`.

`integration.yaml` declares `name`, `kind` (`framework` or `harness`),
`supported_versions` (upstream product to version range), and `certified`
(a boolean, initially `false`). **Nothing else independently declares the kind; skill front matter repeats it for downloads.** A
framework integration imports the engine into the upstream process. A harness
integration calls a separate `kyvvu-serve` process alongside the upstream.

The import package is taken from setuptools package discovery, rather than
inferred from the integration identity. The decorator is distributed as
`kyvvu`, lives in `frameworks/kyvvu-decorator/`, imports as `kyvvu`, and has identity `decorator`.
Claude Code is distributed as `kyvvu-claude`, imports as `kyvvu_claude`, and has
identity `claude-code`. Preserve these existing public names.

| Part | Contract |
| --- | --- |
| `mapper.py` | Capture every upstream event unchanged. Mapping belongs in the template. |
| `templates/<name>.template.yaml` | One behavior template, loaded and applied with `kyvvu-templates`. Publish a `kyvvu.templates` entry point. User templates extend or replace it through the same template functions. |
| `manifests/` | `example.yaml`, the standard example, which the skeleton contains. It is the same file in every integration, and a test checks that. In a framework integration it applies when there is no API key and the user set no manifest. A harness has a default manifest of its own next to it. An integration can add manifests that show what only it can do. Keep it inside the import package. Both manifests and templates must ship in the wheel. |
| `events/` | Event catalogue, captured fixtures, and ignored events with a reason per event. The YAML evidence format is defined below. |
| `examples/offline.py` | Offline, no account, packaged manifest; an allowed step and a blocked step whose body never runs. |
| `docs/index.md` | The six sections below; coverage is generated. Coverage markers are checked by the shared suite. |
| `skill/SKILL.md` | Coding-agent instructions: recognition, release install, local block and the platform command. |
| `tests/` | Package behavior tests and, the shared suite from test extras. |

Harness integrations also provide:

- A console script `kyvvu-<name>` with `setup` and `uninstall`. A second setup
  changes nothing; uninstall restores the upstream's previous settings. The
  existing Claude Code command is `kyvvu-claude`.
- Their own configuration under `~/.kyvvu/integrations/<name>/` (Claude Code:
  `~/.kyvvu/integrations/claude-code/`). Never read the CLI's
  `~/.kyvvu/config.toml`. Restrict credentials to the owning user.
- Hooks that forward events to `kyvvu-serve` and return its answer. Hooks
  construct no engine or runner and hold no task state. Launch `kyvvu-serve`
  from `kyvvu-engine`.

Integrations may depend on `kyvvu-engine` and other integrations, including
`kyvvu-templates`; they never depend on or import `kyvvu-cli`, even in tests.
Optional CLI plugin entry points expose plain data and a Typer app without
importing the CLI. An optional `status()` returns a string; an optional
`doctor()` returns plain data with string `name`, `status` (`ok`, `info`, `warn`,
`fail`), `detail`, and optional `remedy`. Never import the CLI's diagnostic types.
`scripts/tests/test_package_boundaries.py` enforces the dependency rule.

## Decisions of a harness integration

The shared rule belongs to `kyvvu_engine.harness_decision`; use that module
rather than implementing another decision rule in an integration.

| Engine decision | Upstream answer |
| --- | --- |
| allow | allow |
| warn | allow and show the warning through the upstream; ask if the upstream cannot show it without stopping |
| block where every violated policy only requires a gate | ask; record the human's pass or deny as the gate, and execute only after pass |
| any other block | deny |

State how warnings appear under Known limitations. Claude Code cannot show a
warning without stopping, so it asks. If severity controls when a warn asks,
use one shared setting name and default across harness integrations. An arbitrary
answered question is not a passed policy gate.

## Credentials and registration

1. The API key is the only required credential. Without one, run locally.
2. `api_url` defaults to `https://platform.kyvvu.com`.
3. Derive a stable `agent_key` if omitted; allow an override, never require it.
4. Register through the engine's `PlatformClient.register_agent`, setting
   `metadata.integration`. Registration assigns no manifest.
5. A `setup` command accepts `--api-key` and `KV_API_KEY`. Standalone setup
   asks for a key when missing and names `kyvvu connect` as the way to get one.
   When hosted by the CLI, setup may call the optional
   `ctx.meta["kyvvu.connect"](api_url=...)` provider to obtain a key before
   configuring the integration. Local setup skips this provider. The provider
   belongs to the upstream; integrations never import the CLI. The optional
   `ctx.meta["kyvvu.api_url"]()` getter supplies the upstream's selected platform
   when setup has no explicit URL or saved key.
6. Hand every step to the engine. Only the engine writes or sends the trace;
   the engine-trace work implements this across integrations.

## The docs page

Copy `utilities/docs-template/index.md`. Its six required sections, in order, are:

1. What it is
2. Install
3. Example
4. What Kyvvu sees
5. Version support
6. Known limitations

The integration's own sections belong between "Example" and "What Kyvvu sees",
at their own heading levels. Other `###` headings are allowed outside "Known
limitations"; its four `###` parts are exactly those below.

What Kyvvu sees is the coverage statement generated from the event catalogue,
template and ignore list. Nobody writes coverage by hand. Known limitations
always includes these four parts: AAG action kinds and verbs never emitted;
captured but ignored events and their reasons; operations that emit no event;
and decisions that cannot be enforced, with the fallback behavior (including
warnings).

## Event evidence format

All files use safe YAML and UTF-8. `events/catalogue.yaml` declares `version: 1`,
`sources` (each with an HTTPS `url` and a pinned `version` or dated documentation
snapshot), and an ordered `events` list. Each event has a unique `name` and a
`rules` list naming the template rule IDs which map it. An optional `description`
explains the upstream surface. Include the documented upstream surface, including events
the integration does not subscribe to; do not infer the catalogue from the template.
Synthetic contexts (such as user messages extracted at chain start) are named as
such alongside the upstream callbacks. Claude tool names are payload variants of
PreToolUse, not new hook events.

`events/ignored.yaml` contains `ignored`, a mapping from event name to its reason
for having no template rule. An event must have rules or an ignore reason,
exclusively. A completion callback can settle an existing action without creating
a new one. Lifecycle and model contexts use the same template API as tool events.
Synthetic contexts are named explicitly.

If the mapper cannot emit an event as a separate template context, put a nonempty
`not_capturable` explanation on its catalogue entry. This covers unsubscribed
events and completion callbacks which only enrich a pending action. Do not claim
these events are captured by virtue of their presence in upstream documentation.

`events/captured.yaml` contains `cases`, each with:

- `id`: a descriptive unique fixture name.
- `event`: a catalogue event name; `rule`: the expected first matching rule ID.
- `input`: sanitized deterministic inputs for the integration's replay driver.
- `context`: the stable fields actually captured at BehaviorTemplate.match or capture;
  omit upstream-generated task identifiers rather than freezing random IDs.
- `expected`: the complete template result, including properties. Review this
  as the expected AAG meaning; never regenerate expectations during a test.

Every rule needs evidence, including catch-all and conditional rules. To capture
new evidence, spy on BehaviorTemplate.match or capture while driving the real
callback or hook entry point with a local deterministic input. Save the original input,
stable context fields and reviewed expected result. The suite replays that input,
compares the context, checks rule selection and checks that replacing the template
changes the mapper's returned action. Fixtures contain no account data or secrets.

## Shared tests and coverage generator

`utilities/integration-tests/` is the installable `kyvvu-integration-tests` package. Each
integration's `test` extra requires it; `tests/test_factory_contract.py` subclasses
IntegrationTests and supplies its package directory, replay callable, configuration
factory and registration callable. It imports no CLI. The reference replay drivers
exercise decorator calls, real callback handlers, CrewAI listeners and synchronous
hooks, Claude's tool, lifecycle and transcript mappers and ACS's parsed hooks.
Upstream accounts and hosted models are not required. The offline example check denies IP connections and
clears credentials. Harness examples replay the real hook protocol locally; they
cannot prove the behavior of a hosted agent or an ACS client that ignores deny.

### Callables supplied by the package

Set `package = Path(__file__).resolve().parents[1]` on the `IntegrationTests`
subclass and bind these callables with `staticmethod`:

- `replay(case, template_path) -> list[Behavior]`: drive the real callback or hook
  with `case["input"]`, load the supplied template path through the integration,
  and return the actions it produced. The suite observes template calls and
  replaces the template to check that capture uses it. Do not return fixture
  expectations directly. See `kyvvu_integration_tests.reference` and the existing
  packages' `tests/test_factory_contract.py` for drivers.
- `config(**kwargs)`: construct the integration's configuration without network
  access, forwarding overrides such as `api_key` and `agent_key`. Repeated calls
  must derive the same default agent key; no key means local mode.
- `register(config)`: invoke the integration's real registration path with that
  configuration. The suite intercepts `PlatformClient.register_agent` to check
  `metadata.integration` and that no manifest is assigned.

For harness offline tests, install `kyvvu-engine[serve]` and use
`KyvvuRunner.create_app(token=..., policy_file=..., api_key="", api_url="",
log_location="none")` to build the real HTTP app with a local manifest. The
underlying factory is `kyvvu_engine.serve.app.create_app`; the shared runner is
available at `app.state.kyvvu_runner`. Use a test client or local socket, sending
`Authorization: Bearer <token>` on every request. Explicit empty credentials
avoid environment fallback. Stop the runner after the test. Construct this app
in the test/server process; hooks still only forward events to the server.

The suite reports layout (step 1), capture accounting (step 2), rule fixtures,
shared template loading/application and mapper purity (step 3), an allowed and a
blocked-before-body offline example (step 6), the six docs sections and four
limitation parts (step 7), and credential/registration rules 1–4. The repository's
skeleton layout guard additionally compares every path to the selected skeleton.
Mapper purity must pass for every integration, including Claude Code and ACS.

Generate or verify a package page from the repository root:

Run `uv run --no-sync kyvvu-integration-coverage frameworks/kyvvu-langchain` to write the
statement, or `uv run --no-sync kyvvu-integration-coverage --check frameworks/kyvvu-langchain`
to verify it without writing.

The command replaces only the single BEGIN/END GENERATED COVERAGE marker pair in
`docs/index.md`. Its statement is a deterministic function of the catalogue,
template and ignore list. The site imports this package page directly.
`utilities/coverage-generator/README.md` documents the entry point; no second generator
implementation exists. The status runner adds the verification path below; capture evidence alone does not grant verified.

## Complete behavior templates

Capture passes upstream fields unchanged to `BehaviorTemplate.from_path()` and
`match()`. Harness integrations can call `capture()`, which applies the same
matching and finalization and constructs the engine action with transport
identity, time and sequence supplied separately. No shell, capability, secret-path or event-to-kind
decision belongs in capture code.

Template format 2 adds ordered `context` derivations, typed value expressions and `finalize` fields
for mappings that need more than string interpolation. User templates replace
or prepend rules through `overlay()`, retaining the context that older templates
already received. Format 2 overlays may override that context too. Trust names
only when the template's literal rule registry declares them; an event cannot
declare its own trusted name. The `kyvvu-templates` package README documents
the complete expression syntax.

Template conditions evaluate full event values under deterministic work budgets
that scale linearly with input size. Only copied payloads receive size limits;
expression work, collections and regular expressions share the event budget. Oversized payloads
are truncated with provenance in `properties.template_truncation`, keeping the matched
kind. A budget breach logs a warning and raises a mapping error; integrations
must stop governed dispatch rather than substitute an allowed unknown action. Keep
context derivations ordered and preserve that order when serializing overlays.
The limits are defined by `kyvvu-templates` and exercised by its mapping-limit tests.

## Repository paths

Framework integrations live in `frameworks/`; the decorator's folder is
`frameworks/kyvvu-decorator`, while its distribution and import remain `kyvvu`.
Harness integrations live in `harnesses/`, templates in `shared/kyvvu-templates`,
and this factory's shared test package in `utilities/integration-tests`.
Test agents live in `utilities/zoo`. Run coverage commands with the package path
from the repository root. New packages join the matching workspace folder and
use workspace sources for sibling integrations; the root owns the engine pin.

## Build a catalogue from documentation

Read the upstream versioned event reference and inherited callbacks/hooks, then
transcribe every documented event, including unsupported ones. Follow payload
schema links, preserve exact names, and record nested fields as dotted paths.
Compare the finished list with the public callback API; the helper does not
fetch pages or discover missing events. Record the event timing and any synthetic
contexts in descriptions and explain the capture procedure in `events/README.md`.
Use a pinned documentation version or dated snapshot for every URL.

Create `documented-events.yaml` with this input shape:

```yaml
events:
  - url: https://example.com/framework/2.0/events
    version: "2.0"
    name: before_file_read
    description: Fires before opening a file; path is relative to the workspace.
    payload_fields: [path, options.encoding]
```

With the integration test extra installed (or after workspace sync), run:

```bash
uv run --no-sync python -m kyvvu_integration_tests.import_catalogue documented-events.yaml --output catalogue.draft.yaml
```

The helper validates names, HTTPS URLs, versions and field lists, preserves order,
deduplicates sources and retains each event's source and payload fields. It writes
only the new output file and refuses to overwrite an existing one. Review it
against the documentation before moving it to `<package>/events/catalogue.yaml`.
Rules start empty; create `ignored.yaml` and `captured.yaml` using the evidence
format above. Pending catalogues are expected to fail the finished shared suite.
An optional `payload_fields` list and per-event `source` in the catalogue retain
documentation evidence; existing catalogues without them remain supported.

## Propose rules for review

After capturing deterministic cases, run from the repository root:

```bash
uv run --no-sync python -m kyvvu_integration_tests.propose frameworks/kyvvu-example --output example.rules.review.yaml
```

The command lists every catalogue event with neither rule IDs nor an ignore entry
and writes a new format-2 template draft. The output must be outside the integration
and must not already exist. It never writes the integration template or evidence.
The implementation lives beside the coverage generator in `utilities/integration-tests/`;
no network access, model service or account is required.

Each proposal includes an exact event selector, inferred AAG kind/verb and a typed
`input` expression preserving the captured context. Names take priority over
payload-field hints; unknown names/shapes produce `step.unknown`. If captures use
another event discriminator, the proposer selects a field holding the event name
in all its captured cases. Missing/ambiguous evidence is flagged for review.
Lifecycle and run wrapper names produce `step.unknown` with a `review: lifecycle`
warning so prompt or tool payloads cannot imply a message or execution step.
Approval and gate names produce `step.gate` candidates requiring review of the
native answer and its call binding. Completion events may settle existing actions
rather than warrant another action.

The draft's `review` list retains the catalogue entry, case IDs, inference reason,
warnings and up to three closest existing rules. Similarity uses event/rule name
tokens and captured field paths with deterministic ordering; scores are Jaccard
overlap, not confidence. Neighbour rules are references, never copied mapping or
trust decisions. Captured payload values are not copied into proposed behaviors.
The draft loads with `BehaviorTemplate.from_path()` for experiments, but it does
not inherit the existing template's context/finalization and may need adaptation.

Review selectors, AAG meaning, properties, timing and conditional variants against
the docs and real captures. Then manually merge only accepted rules into the
integration's format-2 template, update catalogue rule IDs, or record ignore
reasons instead. Remove draft review metadata, add complete reviewed expectations,
run the shared suite and regenerate coverage. Never treat a proposal as verified
coverage. See [AGENT-INSTRUCTIONS.md](AGENT-INSTRUCTIONS.md) for the full workflow.

## Verification and generated status

Run `uv run --no-sync python -m kyvvu_integration_tests.status` from the repository
root. The runner combines each package's capture contract with the remaining
verification steps, writes `STATUS.md`, updates generated status blocks in its
README and docs pages, and prints every missing or failing step. Contributions
with incomplete verification remain contributed. Package quality checks remain
mandatory and run separately from the optional verification path.

The [suite README](integration-tests/README.md) defines native acceptance-test
selection and conformance replay evidence. Framework integrations take steps 1–11; harness integrations
also take steps 12–13. Both kinds additionally require steps 14–17 (final
arguments, action-bound approval, hard-block recovery and oversized events). A skip never grants verification. Only verified
integrations can set `certified: true`, with current-head Kyvvu owner approval.
Engine source conformance files are read from the exact root uv source pin;
there is no vendored copy to drift. Set `KYVVU_ENGINE_SOURCE` to a checkout of
that exact commit when the uv Git cache is elsewhere.

## Skills consumed by the documentation site

The site importer consumes `integration.yaml`, `docs/index.md` and `skill/SKILL.md`
from a pinned integration release. In addition to the factory fields, metadata
supplies a `framework` or `harness` display name (matching `kind`) and a
`recognition` mapping describing dependencies, imports, files or code patterns.
The site uses that mapping in its machine-readable skill index.

Each skill starts with YAML front matter containing `name`, `description`,
`kind`, the matching `framework` or `harness`, and the same `recognition` mapping.
Use Markdown only: no raw HTML, fence attributes, private links or issue numbers.
Public instructions contain no secrets. The site sanitizes contributed content
and adds its own source notice; contribution instructions do not override the
consuming agent's policies.

Skills explain the smallest integration change, install the PyPI release version
recorded in `VERSIONS` (or, for a package with no release there, a git direct
reference to its subdirectory of this repository, as `install_requirement()` in
`kyvvu_integration_tests.release` returns), prove a first local block with the packaged manifest, and name `kyvvu connect`
for the platform. Framework
Python fences are complete offline probes. Harness skills use their actual setup
or serve commands and the offline hook replay. Never import the upstream CLI to test
these instructions. The shared `IntegrationTests` suite checks every integration's
skill metadata, release install, checkout commands, console entry points and
flags; it executes framework Python fences with network access denied and runs
agent replay examples. Console flags are checked against the installed command's
help; existing setup tests exercise configuration and mocked registration.

The bundled/example manifests and factory skeletons include a baseline warning
for `step.unknown`. This highlights events needing template review while allowing
the action; mapping failures still deny dispatch independently of manifest policy.

## Approval scope and task failure

For per-call approval, set `bind: action` in the `step_requires_gate`
policy parameters with `gate_kind: human` and the protected `target_kinds`.
Every governed call has a non-empty `properties.call_id`; its passed human gate
records the same value in `properties.approves`. The engine checks that equality,
so another branch's approval cannot authorize this call. Parallel nodes, `Send`,
subgraphs and asynchronous tasks may interleave without borrowing approval.
Request a fresh approval for each call. LangGraph checkpoints a unique request
occurrence, so identical questions in different branches accept different answers.

Required native verification steps 14, 15, 16 and 17 prove final-argument
input enforcement, action-bound approval, hard-block recovery and oversized-event
meaning respectively.
Declare their test targets in `tests/verification.yaml`; missing, skipped or
failed evidence cannot grant verified status.

Integrations retain hard blocks through upstream recovery and close the task with
`task.error`. The decorator refuses successful closure after a caught hard block.
The decorator, LangChain and LangGraph do not retain a block that only needs a passed human
gate, so the agent can pass the gate and make a new call. CrewAI does the same for a tool call.
`kyvvu_integration_tests.recovery.check_gate_example` tests this.
CrewAI's completion event bus cannot withhold a direct kickoff result;
use `listener.kickoff()` to raise a final-response block to the caller.

Step 17 (D) requires native small/oversized event comparisons: preserve kind,
verb and classification with `properties.template_truncation`, or deny dispatch.

Policy evaluation requires the complete mapped input and properties within the shared 262,144-byte payload budget (UTF-8 bytes plus container entries). If mapping has truncated either field, dispatch is denied before execution; the bounded trace copy is never used as policy input. Mapping conditions still inspect the full event.

Required A evidence includes oversized transformed tool input (A+D) and validation after an action-bound human gate with `max_steps_since_gate: 1` (A+B). The corresponding cases are also selected by B and D so isolated checks cannot miss those interactions.
