# Event evidence

`catalogue.yaml` pins the documented framework surface and source versions.
`ignored.yaml` gives the reason each event has no template rule.
`captured.yaml` contains sanitized deterministic inputs, captured template
contexts, and reviewed expected output fields. The shared suite replays these
through the integration, checks first-match rule selection, and verifies a
replacement template changes the resulting action. No account data is captured.

See the integration factory README for the YAML schema and capture procedure.
