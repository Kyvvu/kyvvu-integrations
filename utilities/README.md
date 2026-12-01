# Integration factory

The guide for writing an integration. Copy `skeletons/framework/` or
`skeletons/agent/`, replace the `__tokens__`, and implement the placeholders.
The skeleton is a required minimum: packages may add files. `__module__` is the
Python import package, `__name__` the integration identity, `__distribution__`
the installed distribution and console command, `__host__` the upstream product,
and `__version_range__` its supported versions. `__title__` is the docs page title. Rename `__manifest__` and
`__test__` to descriptive names. These two filenames accept any YAML manifest
and any `test_*.py`, respectively, in the layout check.

## What an integration is

The engine receives AAG actions. An integration captures the host's events,
uses a behaviour template to give them meaning, submits the actions, and
returns the decision so a block stops the action before it runs:

Host events → mapper (unchanged events) → behaviour template → AAG actions →
engine. The decision returns to the host for enforcement.

The behaviour template is the one place an event gets its meaning. A user
can extend or replace it without changing Python. Every event must be mapped
or explicitly ignored with a reason. Returning the decision is part of the
integration: stop blocked actions before execution, present warnings through
the host, and obtain gate answers through the host's approval mechanism.

## The standard form

One package holds one integration:

- Package root: `integration.yaml`, `pyproject.toml`, `README.md`,
  `CHANGELOG.md`, `LICENSE`.
- Import module `kyvvu_<name>/`: `__init__.py`, `mapper.py`,
  `templates/<name>.template.yaml`, `manifests/*.yaml`.
- Event evidence: `events/README.md`, `catalogue.yaml`, `ignored.yaml`, `captured.yaml`.
- Runnable example: `examples/offline.py`; package tests: `tests/test_*.py`.
- Documentation and coding-agent skill: `docs/index.md`, `skill/SKILL.md`.

`integration.yaml` declares `name`, `kind` (`framework` or `agent`),
`supported_versions` (upstream product to version range), and `certified`
(a boolean, initially `false`). **Nothing else declares the kind.** A
framework integration imports the engine into the host process. An agent
integration calls a separate `kyvvu-serve` process alongside the host.

The import package is taken from setuptools package discovery, rather than
inferred from the integration identity. The decorator is distributed as
`kyvvu`, lives in `frameworks/kyvvu-decorator/`, imports as `kyvvu`, and has identity `decorator`.
Claude Code is distributed as `kyvvu-claude`, imports as `kyvvu_claude`, and has
identity `claude-code`. Preserve these existing public names.

| Part | Contract |
| --- | --- |
| `mapper.py` | Capture every host event unchanged. Mapping belongs in the template. |
| `templates/<name>.template.yaml` | One behaviour template, loaded and applied with `kyvvu-templates`. Publish a `kyvvu.templates` entry point. User templates extend or replace it through the same template functions. |
| `manifests/` | At least one example manifest that blocks a step in the runnable example. Keep it inside the import package. Both manifests and templates must ship in the wheel. |
| `events/` | Event catalogue, captured fixtures, and ignored events with a reason per event. The YAML evidence format is defined below. |
| `examples/offline.py` | Offline, no account, packaged manifest; an allowed step and a blocked step whose body never runs. |
| `docs/index.md` | The six sections below; coverage is generated. Coverage markers are checked by the shared suite. |
| `skill/SKILL.md` | Reserved for the coding-agent skill authored in the integration-skills work. |
| `tests/` | Package behaviour tests and, the shared suite from test extras. |

Agent integrations also provide:

- A console script `kyvvu-<name>` with `setup` and `uninstall`. A second setup
  changes nothing; uninstall restores the host's previous settings. The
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

## Decisions of an agent integration

The shared rule belongs to `kyvvu_engine.agent_decision`; use that module
rather than implementing another decision rule in an integration.

| Engine decision | Host answer |
| --- | --- |
| allow | allow |
| warn | allow and show the warning through the host; ask if the host cannot show it without stopping |
| block where every violated policy only requires a gate | ask; record the human's pass or deny as the gate, and execute only after pass |
| any other block | deny |

State how warnings appear under Known limitations. Claude Code cannot show a
warning without stopping, so it asks. If severity controls when a warn asks,
use one shared setting name and default across agent integrations. An arbitrary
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
   belongs to the host; integrations never import the CLI. The optional
   `ctx.meta["kyvvu.api_url"]()` getter supplies the host's selected platform
   when setup has no explicit URL or saved key.
6. Hand every step to the engine. Only the engine writes or sends the trace;
   the engine-trace work implements this across integrations.

## The docs page

Copy `docs-template/index.md`. Its six sections, in order, are:

1. What it is
2. Install
3. Example
4. What Kyvvu sees
5. Version support
6. Known limitations

What Kyvvu sees is the coverage statement generated from the event catalogue,
template and ignore list. Nobody writes coverage by hand. Known limitations
always includes these four parts: AAG action kinds and verbs never emitted;
captured but ignored events and their reasons; operations that emit no event;
and decisions that cannot be enforced, with the fallback behaviour (including
warnings).

## Event evidence format

All files use safe YAML and UTF-8. `events/catalogue.yaml` declares `version: 1`,
`sources` (each with an HTTPS `url` and a pinned `version` or dated documentation
snapshot), and an ordered `events` list. Each event has a unique `name` and a
`rules` list naming the template rule IDs which map it. An optional `description`
explains the host surface. Include the documented host surface, including events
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
  omit host-generated task identifiers rather than freezing random IDs.
- `expected`: the complete template result, including properties. Review this
  as the expected AAG meaning; never regenerate expectations during a test.

Every rule needs evidence, including catch-all and conditional rules. To capture
new evidence, spy on BehaviorTemplate.match or capture while driving the real
callback or hook entry point with a local deterministic input. Save the original input,
stable context fields and reviewed expected result. The suite replays that input,
compares the context, checks rule selection and checks that replacing the template
changes the mapper's returned action. Fixtures contain no account data or secrets.

## Shared tests and coverage generator

`integration-tests/` is the installable `kyvvu-integration-tests` package. Each
integration's `test` extra requires it; `tests/test_factory_contract.py` subclasses
IntegrationTests and supplies its package directory, replay callable, configuration
factory and registration callable. It imports no CLI. The reference replay drivers
exercise decorator calls, real callback handlers, CrewAI listeners and synchronous
hooks, Claude's tool, lifecycle and transcript mappers and ACS's parsed hooks.
Upstream accounts and hosted models are not required. The offline example check denies IP connections and
clears credentials. Agent examples replay the real hook protocol locally; they
cannot prove the behaviour of a hosted agent or an ACS client that ignores deny.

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
template and ignore list. Copy that generated statement and limitations to the
existing docs guide and its docs-site pair until the site reads package pages.
`coverage-generator/README.md` documents the entry point; no second generator
implementation exists. The rule-proposal tool and coding-agent instructions are
future factory work. These tests do not claim verification or certification.

## Complete behaviour templates

Capture passes host fields unchanged to `BehaviorTemplate.from_path()` and
`match()`. Agent integrations can call `capture()`, which applies the same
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

Template evaluation has per-event budgets for input and output size, expression
work, collections and regular expressions. A budget breach logs a warning and
leaves the event unmatched; capture uses the unknown-action fallback. Keep
context derivations ordered and preserve that order when serializing overlays.
The limits are defined by `kyvvu-templates` and exercised by its mapping-limit tests.

## Repository paths

Framework integrations live in `frameworks/`; the decorator's folder is
`frameworks/kyvvu-decorator`, while its distribution and import remain `kyvvu`.
Agent integrations live in `agents/`, templates in `shared/kyvvu-templates`,
and this factory's shared test package in `utilities/integration-tests`.
Test agents live in `utilities/zoo`. Run coverage commands with the package path
from the repository root. New packages join the matching workspace folder and
use workspace sources for sibling integrations; the root owns the engine pin.
