# Custom template for a LangChain agent

The LangChain template has a `rules` list of match rules. The first rule that matches an
event wins and sets the AAG step's `kind`, `verb`, `step_name` and `properties`.
The built-in `tool_default` rule maps ordinary tools to `step.resource`. An event unmatched by a custom template becomes `step.unknown`.

For the `kyvvu` commands below, install the CLI separately with
`pip install kyvvu-cli`.

## Start from the installed template

With the optional platform CLI installed in the same environment:

```sh
kyvvu template show langchain > kyvvu.langchain.yaml
```

Edit the copy. A rule for a tool that reads personal data:

```yaml
- id: read_customer
  match:
    event: on_tool_start
    name_pattern: "^read_customer$"
  behavior:
    kind: step.resource
    verb: GET
    step_name: "{{ name }}"
    properties:
      data:
        classification: personal
```

Keep every task-boundary rule from the template you copied. A custom template
replaces the supplied one. The handler refuses a template without `on_chain_start`, `on_chain_end` and `on_chain_error` task-boundary rules.

## Load the template

Pass the template to the client so the handler uses it:

Load your edited copy with `BehaviorTemplate.from_path("kyvvu.langchain.yaml")` from `kyvvu_templates`, and pass it as `template=` to `KyvvuLangChainHandler(kv, template=...)`. Keep the same offline client, packaged manifest and runnable workflow from the skill's Connect probe.

## Match fields

Templates declare `context_keys`, the context root names available to rules. Match dot paths are checked by root; regex selectors need no declaration. An undeclared match key logs one warning per key per load, including its rule ID. Invalid declarations fail loading. Overlays inherit the base declaration and union additional keys, including when prepending rules.

| Field | Meaning |
| --- | --- |
| `event` | Exact callback event, such as `on_tool_start`. |
| `name_pattern` | Regular expression on the tool name. |
| `behavior.kind` | `task.*` boundary or `step.*` operation. |
| `behavior.properties` | Policy facts, such as `data.classification`. |
