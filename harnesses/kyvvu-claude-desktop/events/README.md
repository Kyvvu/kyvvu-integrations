# Event evidence

`catalogue.yaml` lists every hook event in the Claude Code reference, and the
synthetic events that the integration makes from them. `ignored.yaml` gives the
reason for each event without a rule. `captured.yaml` holds, for every rule, hook
events with made-up content, the event as the template receives it, and the
reviewed step. No account data is captured.

The names of the tools come from the Claude app on 31 December 2026. A tool that
is not in the template is logged as `step.unknown` with its name.
