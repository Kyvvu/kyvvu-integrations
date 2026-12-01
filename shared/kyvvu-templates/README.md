# kyvvu-templates

Kyvvu behaviour templates, Apache-2.0. A template is a YAML file of
first-match-wins rules that turns a framework event into the fields of a
governed agent step: its kind, verb, step name and properties.

## Installation

```bash
pip install kyvvu-templates
```

The `kyvvu` Python client and every Kyvvu integration already depend on it.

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
their MCP classification in their own behaviour templates.

## Format 2: complete event mapping

Released in 1.3.0. `format_version: 2` opts into typed value expressions; the
separate `version` field identifies the integration's mapping revision. Omitting
`format_version` means format 1. Existing rules, interpolation, first-match order
and `match()` results are unchanged for format 1 user templates.

```yaml
name: example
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
- `truncate(value, max_length=2000)` bounds strings with the original-length
  marker and leaves other values intact.

Read-only data methods are allowed: dict `get/keys/values/items`; string
`lower/upper/strip/rstrip/split/rsplit/rpartition/startswith/endswith/`
`removeprefix/removesuffix/join/replace`. Calls cannot mutate captured values.
Names beginning with `_` and methods outside this list are forbidden.

`base.overlay(data)` replaces rules while inheriting context and finalization;
`base.overlay(data, extend=True)` prepends rules. Other mappings deep-merge.
This preserves the derived fields old user templates already received, while
letting format 2 templates change those derivations. Claude uses replacement;
ACS uses prepend, preserving their established configuration behavior.
`legacy_protected_rules` names built-in rules for events that previously bypassed
user templates (task boundaries and Claude transcript calls). Those rules stay
ahead of format 1 replacements/overlays. A format 2 overlay opts into governing
those events too.

Privacy names are declared by literal `match.tool_name` or literal tokens in
anchored `name_pattern` alternations, never by event input. `declared_names()`
reads this registry. A `finalize.trusted_step_name` claim is checked against
that registry by `capture()`; an unknown claim becomes empty. Null leaves the
engine's normal naming behavior intact. `casefold_names: true` enables the
ACS registry's existing case-insensitive lookup.

## Deterministic resource budgets

Each event has independent counters, shared by context derivation, rule matching,
interpolation and finalization. Mapping never reads the clock. Exhaustion logs a
warning and leaves the event unmatched; `capture()` returns the unknown-action
fallback. A later event gets fresh counters.

Limits count characters and expanded container entries: template and input size
1,048,576 each, output size 262,144, cumulative expression allocations 8,388,608,
and data nesting depth 128. Expressions are limited to 16,384 characters, 1,024
AST nodes and depth 48 at load time. An event permits 50,000 evaluated operations
and 10,000 iterations, with 1,000 iterations per comprehension or native
collection call.

Regular expressions use a counted interpreter with a shared allowance of 4,194,304
work units per event. Each visited state charges one unit plus the number of
pending instructions and capture slots, bounding state copying as well as
backtracking. Queued continuations are charged before copying, including
paths a successful first alternative never visits. Instruction keys use identities
and scalar repeat state, so memoization never traverses unvisited instruction trees.
Fixed-width character and anchor sequences use Python's regular-expression
primitives, charging each character class by its worst-case number of entries
and charging the total sequence cost for worst-case prefix scans; all branches, repetition and assertions
run in the counted interpreter. There is no regex timeout or wall-clock fallback.

The supported Python regex subset includes literals, character classes,
categories, anchors, alternation, capturing/noncapturing and named groups,
scoped flags, greedy/lazy/bounded repetition, lookahead and fixed-width lookbehind.
Pattern backreferences, capture-dependent conditionals, atomic groups and
possessive repetition are rejected. Replacement backreferences remain supported.
Rule selectors and literal patterns passed to expression regex functions are
checked at load time. Patterns derived from context values are checked at runtime
before matching; unsupported patterns leave that event unmatched with a warning. Patterns are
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
