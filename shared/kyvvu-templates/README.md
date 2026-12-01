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

## Licence

Apache License 2.0. See
`LICENSE`, included in the distribution.
