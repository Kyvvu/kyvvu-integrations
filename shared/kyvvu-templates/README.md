# kyvvu-templates

Kyvvu behavior templates, Apache-2.0. A template is a YAML file of
first-match-wins rules that turns a framework event into the fields of a
governed agent step: its kind, verb, step name and properties.

## Installation

```bash
pip install kyvvu-templates
```

The decorator integration (`kyvvu`) and every other Kyvvu integration already depend on it.

## Usage

```python
from kyvvu_templates import BehaviorTemplate

template = BehaviorTemplate.from_path("my.template.yaml")
fields = template.match({"event": "on_tool_start", "name": "search_web"})
```

The public interface is exactly `kyvvu_templates.__all__`: `BehaviorTemplate`,
`load_template`, `deep_merge`, `discover_templates`, `derive_mcp_verb` and
`TemplateError`. A template is checked against the action kinds and verbs of
`kyvvu-engine`, which this package depends on. Each Kyvvu integration ships its
own template and declares it in the `kyvvu.templates` entry-point group.
`derive_mcp_verb` remains available for existing consumers. Integrations declare
their MCP classification in their own behavior templates.

## Format 2: complete event mapping

Released in 1.3.0. `format_version: 2` opts into typed value expressions; the
separate `version` field identifies the integration's mapping revision. Omitting
`format_version` means format 1. Existing rules, interpolation, first-match order
and `match()` results are unchanged for format 1 user templates.

```yaml
name: example
context_keys: [event, arguments, path]
version: "1.1"
format_version: 2
context:
  event: {$expr: "raw.get('event', '')"}
  path: {$expr: "raw.get('arguments', {}).get('path', '')"}
rules:
  - id: read
    match: {event: read}
    behavior:
      kind: step.resource
      verb: GET
      properties:
        target:
          host: {$expr: path}
finalize:
  input: {$expr: "raw.get('arguments')"}
```

All integrations load with `BehaviorTemplate.from_path()` and apply with
`match()`. `capture()` calls the same `match()` and constructs an engine
`Behavior`, coercing input, output, properties and metadata to I-JSON. Transport
identity, sequence and timestamp are passed as keyword envelope fields.

`context` is an ordered mapping. Each value may reference the original event
as `raw`, the supplied context fields, and previously derived values. It never
changes the event. Rules match this derived context using the existing equality
and regex selectors. A mapping containing exactly `{$expr: "expression"}`
returns a typed value, including dictionaries, lists, booleans and null. Other
strings keep the existing `{{ path }}` interpolation in behavior blocks.
Captured strings and expression results are never interpreted again.

After matching, `finalize` replaces selected behavior fields. Expressions can
also reference `matched`, the selected and rendered behavior. Finalization
values are evaluated independently against that same result. No match still
returns `None`. Rules may now set `input`, `meta` and `aag_version` alongside
the existing fields. Task boundaries set no verb, input or output, and a
`task.start` supplies its AAG version in the template.

An expression reads a field of the event or calls one named function. A template
holds no loop, condition or regular expression of its own: that logic is a named
function in this package, with a test, and the template calls it by name. Lists
such as the names of secret files stay in the template and are passed to the
function. `scripts/tests/test_template_expressions.py` checks every template in
this repository for this.

Expressions use a deliberately limited Python-like data syntax: literals,
names, indexing and slices, conditional expressions, boolean operations,
comparisons, addition, negation, list/dict comprehensions and dictionary
unpacking. There is no `eval`, import, file access, assignment, arbitrary call
or object attribute access. Unsupported operations are rejected at load time.
The available functions are:

- `str`, `int`, `bool`, `dict`, `list`, `len`, `min`, `max`, `sorted`, `set`,
  `any`, `all`, `isinstance`, `enumerate`, `first(values, default=None)`.
- `search(pattern, text, group=0, flags=0)` returns a matched string or `""`;
  `fullmatch(pattern, text)` returns a boolean. `split` and `sub` use Python
  regular-expression semantics. Patterns and flags are declared in YAML.
- `host(value)` extracts a URL hostname or returns `""`; `shell_words(value)`
  splits shell words, returning `[]` for invalid quoting; `loopback(value)`
  tests whether an IP address is loopback.
- `tool_verb(name)` derives a verb from a tool's name, and returns `POST` when the
  name does not say what the tool does. `sql_verb(text)` derives a verb from the
  words of a SQL statement.
- For values of any type: `mapping(value)`, `items(value)`, `text(value)` and
  `count(value)` return the value when it is a dict, list, string or whole number,
  and an empty value otherwise. `optional(key, value)` returns `{key: value}`, or
  `{}` when the value is empty. `only_if(condition, value)` returns the value when
  the condition is true, and null otherwise. `merged(*parts)` merges dicts, and a
  later one wins. `without_keys(value, keys)` leaves keys out, and
  `first_key(value, keys)` keeps the first key that is there.
- For the arguments of a tool: `first_argument(arguments, names)` returns the first
  argument in `names` that is text. `command_text(arguments)` returns the command
  or code, found by the name of the argument, or the text of all arguments when
  that is not clear.
- For the name of a tool: `is_shell_tool(name)`, `is_code_tool(name)` and
  `is_sql_tool(name)`; for `mcp__server__tool`, `mcp_server(name)`,
  `mcp_tool(name)` and `mcp_verb(name, write_words)`.
- For a shell command: `is_directory_listing(command)`, `shell_write_target(command)`
  (the file it writes), `shell_web_host(command)` (the host it calls) and
  `web_trust(host)` (`internal` for the machine itself, `external` for another
  host). `secret_class(paths, command, secret_files)` returns `secret` when a path
  is a secret file or the command reads one.
- For arguments that ACS wraps with their origin: `wrapped_values(arguments)`,
  `wrapped_origins(arguments)` and `wrapped_text(outputs)`.
- `truncate(value, max_length=2000)` bounds strings with the original-length
  marker and leaves other values intact.

`set(values)` and set literals deduplicate in insertion order and return lists,
so iteration and work counts are independent of the process hash seed. Dictionary
views are materialized and charged. Membership scans, sorting comparisons,
string expansion and numeric conversions spend the same event work budget;
exhaustion stops mapping before dispatch.

Read-only data methods are allowed: dict `get/keys/values/items`; string
`lower/upper/strip/rstrip/split/rsplit/rpartition/startswith/endswith/`
`removeprefix/removesuffix/join/replace`. Calls cannot mutate captured values.
Names beginning with `_` and methods outside this list are forbidden.

`base.overlay(data)` replaces the base rules while inheriting context and
finalization. `base.overlay(data, extend=True)` prepends user rules to the base
rules. Other mappings deep-merge. The template's `replacement_rules` lists the
specific built-in rules retained after user rules even in a replacement. These
cover events whose kinds previously came directly from integration code, such
as native gates; ordinary omitted events remain unmapped. An explicit user
mapping (including a catch-all rule) wins over these retained rules.
This preserves the derived fields old user templates already received, while
letting format 2 templates change those derivations. Claude uses replacement;
ACS uses prepend, preserving their established configuration behavior.
`legacy_protected_rules` names built-in rules for events that previously bypassed
user templates (task boundaries and Claude transcript calls). Those rules stay
ahead of format 1 replacements/overlays. A format 2 overlay opts into governing
those events too.

A template can declare `boundary_key`, a context key that is true when an event
is a task boundary. It names one of the template's own `context_keys`. This
matters when a boundary can be implied by an ordinary event, for example when the
first event of a session is also that session's `task.start`. A format 2 overlay
rule then matches a boundary only if its `match` states the boundary key. A rule
that does not mention it is skipped whenever the key is true in the derived
context, so an overlay keyed on a tool name cannot turn a session's `task.start`
into that tool's step. Without `boundary_key` nothing changes.

Privacy names are declared by literal `match.tool_name` or literal tokens in
anchored `name_pattern` alternations, never by event input. `declared_names()`
reads this registry. A `finalize.trusted_step_name` claim is checked against
that registry by `capture()`; an unknown claim becomes empty. Null leaves the
engine's normal naming behavior intact. `casefold_names: true` enables the
ACS registry's existing case-insensitive lookup.

## Properties that every integration records

A manifest works for every integration when the same information is in the same
property. A template records what a step is. What a manifest does with a property
is no reason to leave it out.

| Property | Value | On |
|---|---|---|
| `command` | the command or code | a tool that runs a command or code |
| `target.resource_type` | `file`, `url`, or another type of the integration | a tool that works on something |
| `target.host` | the path of the file, or the web address | a file or web tool, and a command that writes a file |
| `target.trust` | `external` | what comes from the web or from an MCP server |
| `data.classification` | `secret` | a file tool or command on a secret file, such as `.env` or a private key |
| `message.channel` | `user` | a message to or from the user, such as the final answer |
| `call_id` | the id of the tool call | a tool call; an approval names it in `approves` |

For a copy or move, `target.host` is the destination.

There are three differences:

- ACS records the host name of a web address in `target.host`, and not the whole
  address. It also records the host that a shell command calls, with its trust.
- Claude Code, Hermes and Pydantic AI have no event for the final answer.
- The decorator integration records what the developer gives it.

`check_tool_properties()` in `kyvvu-integration-tests` sends the same tool calls
through every integration and compares these properties.

## Deterministic resource budgets

Conditions and ordered context derivations evaluate the **full original values**.
No projection, prefix, omitted collection entry or truncation marker is supplied
as condition input. This includes commands, file paths and network hosts.
`prepare_context()` likewise derives values from the complete event.

Each event has independent counters shared by context derivation, rule matching,
interpolation and finalization. Mapping never reads the clock. Input size `B`
counts UTF-8 bytes in strings (including keys), plus one unit per scalar and
container, including repeated aliases. Cycles and nesting beyond 128 are rejected
with `kyvvu_templates.limits.BudgetError` before selection.
Integer sizes also count their magnitude in bytes. Integers in input, templates
and evaluated results are limited to **8,192 bits** (absolute magnitude), including
nested values. Larger integers raise `BudgetError`; this bounds the operand size
of native arithmetic as well as conversions.

Iterator-producing helpers (currently `enumerate`) and dictionary view methods
return materialised lists. Every yielded element spends an iteration and its
expanded size, including integer bytes, before template code can consume the list.
Thus membership, `len()` and `str()` share charged, deterministic values, including
iterators nested inside other collections. String conversion rejects unsupported
objects whose representations could contain process-specific addresses.

The total work allowance is **4,194,304 + 1,024 × B**. Work is expression
operations + regex VM steps + expanded bytes/entries of evaluated results.
Results that merely reference input are conservatively charged too. The
allocation allowance is **8,388,608 + 256 × B**; operations and iterations also
have caps of **50,000 + 1,024 × B** and **10,000 + 1,024 × B** respectively.
Comprehensions and native collection calls share these counters, rather than a
fixed entry limit. Scope copying and sorting work are charged before copying or
sorting. Native string expansion is checked before allocation. Thus repeated
scans and pathological patterns must finish within an allowance linear in the
complete event's input size, or fail explicitly.

The coefficient 1,024 was selected from counted benchmarks of every packaged
capture fixture, a 1 MiB history for each template, Claude's 70,000-character
command and secret path, and ACS's 1,001 nested arguments. Reproduce from the
repository root:

```bash
uv run --no-sync python scripts/benchmark-template-budgets.py
```

Measured peak work/input ratios (the additive base is not subtracted):

| Template | Maximum units per input byte |
| --- | ---: |
| ACS | 104.06 |
| Claude Code | 585.75 |
| CrewAI | 253.53 |
| Decorator | 22.93 |
| Hermes | 133.00 |
| LangChain | 174.01 |
| LangGraph | 174.45 |
| Pydantic AI | 60.42 |

Claude's command used 41,024,497 units for 70,037 input units, including
37,801,733 regex units; its allowance is 75,912,192. The coefficient provides
about 1.75 times the measured worst slope, plus the base allowance. These
measurements establish headroom for the packaged cases, not a promise that an
arbitrary user regex will finish. Small and large pathological equivalents can
have different outcomes: the small one may classify, while the large one raises
a mapping error. A budget failure never returns an allowed `step.unknown`.

After selection and full-value rendering, the copied `input`, `output`,
`properties` and `meta` are bounded when the result exceeds 262,144 size units.
The selected kind, verb and step name are retained; they must themselves fit the
output limit. A copied payload receives 65,536 units, strings at most 16,384
characters, containers at most 1,000 entries, and nesting at most 16. Each child
gets an equal allowance so one sibling cannot consume another's share. Overlong
keys are omitted rather than renamed. Conditions never read this copy.
Frameworks with separately captured input use `BehaviorTemplate.copy_payload()`
and put its returned input and properties into the recorded step. Pydantic AI
uses this template truncation contract without a separate tool-argument bound.

Shortened copied paths are marked in `properties.template_truncation`:

```yaml
properties:
  template_truncation:
    - path: [input, messages, 0, content]
      original_size: 1048576
      unit: characters
```

Paths refer to the recorded step, not the source context. Markers count original
characters for strings and direct entries for containers. Provenance retains at
most 32 markers, each path at most 256 characters across at most 16 components;
long paths are flagged `path_clipped: true` and additional markers are omitted.
It is an indication of truncation,
not an exhaustive inventory. Traversal, marker construction and copied results
are charged to the work/allocation budgets. The final result including provenance
must fit 262,144 units. Normal engine payload privacy settings apply to the
truncated input and its provenance.

Exhaustion logs a warning and raises the dedicated `limits.BudgetError` from
`match()`, `capture()` and `prepare_context()`. A later event gets fresh counters.
Only an actual no-match returns `None`. Every integration stops governed action
dispatch on mapping budget failure, including Claude `fail_mode=open` and ACS
`on_decision_failure=proceed`: those settings govern service/policy unavailability,
not failed mapping. Completion callbacks cannot undo an already executed action.

Template size is limited to 1,048,576 units; expressions to 16,384 characters,
1,024 AST nodes and depth 48 at load time. Regex VM states charge one unit plus
pending instructions and capture slots. Queued continuations are charged before
copying. Fixed-width native character/anchor sequences charge their worst-case
scan cost; branching, repetition and assertions run in the counted VM. There is
no wall-clock timeout or listing fallback after a failed mapping.

The supported Python regex subset includes literals, character classes,
categories, anchors, alternation, capturing/noncapturing and named groups,
scoped flags, greedy/lazy/bounded repetition, lookahead and fixed-width lookbehind.
Pattern backreferences, capture-dependent conditionals, atomic groups and
possessive repetition are rejected. Replacement backreferences remain supported.
Rule selectors and literal patterns passed to expression regex functions are
checked at load time. Patterns derived from context values are checked at runtime
before matching; unsupported patterns raise `BudgetError` with a warning. Patterns are
limited to 4,096 characters and nesting depth 48; the conservative product of
numeric repeat bounds cannot exceed 10,000. These compilation limits apply even to cached patterns.
The interpreter isolates Python's private regex parser/compiler in `regex_vm.py`;
compatibility with supported Python versions is covered by matching tests.
Missing private modules or incompatible parser/compiler shapes fail closed with
`TemplateError`, without falling back to unrestricted regex matching.

## Licence

Apache License 2.0. See
`LICENSE`, included in the distribution.

[Documentation](https://docs.kyvvu.com/)

Before authorizing dispatch, integrations call `kyvvu_templates.limits.require_policy_payload(input, properties)`.
It refuses truncated payloads and full policy inputs/properties exceeding `MAX_OUTPUT`
(262,144 UTF-8 bytes plus container entries). Mapping and classification can still inspect
larger events; bounded trace copies do not establish authorization. Catch the mapping
failure and deny dispatch even when ordinary policy-service failures would fail open.

### Context declarations

Templates declare `context_keys`, a list of the context root names available to
rules (raw capture fields and derived context). Match dot paths are checked by
root; built-in regex selectors remain available without a declaration. Unknown
match keys log one warning per key per load, including the rule ID. This retains
compatibility with existing user templates that omit declarations. Invalid
declarations are load errors. Overlays inherit the base declaration and union
any additional declared keys, including when prepending rules.
