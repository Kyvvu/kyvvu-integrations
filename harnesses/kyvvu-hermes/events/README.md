# Event evidence

`catalogue.yaml` lists the plugin hooks and middleware kinds of Hermes Agent
0.19.0, taken from `VALID_HOOKS` in `hermes_cli/plugins.py` and
`VALID_MIDDLEWARE` in `hermes_cli/middleware.py` of the
[PyPI release](https://pypi.org/project/hermes-agent/0.19.0/), and described
from the [hooks](https://hermesagent.com/docs/user-guide/features/hooks) and
[middleware](https://hermesagent.com/docs/developer-guide/middleware)
documentation as read on 2026-12-14. That documentation follows Hermes' main
branch and names hooks that 0.19.0 does not have; those are not in the
catalogue. Gateway event hooks (`HOOK.yaml`) and shell hooks are other ways to
receive the same events and are not used.

The Hermes plugin forwards the keyword arguments of each hook it subscribes to.
It leaves out conversation text, request bodies and provider response objects
(see `FIELDS` in `kyvvu_hermes/hermes_plugin/__init__.py`). The sidecar adds
`event` (the hook name) and, for a tool call, `call_id`: the `api_request_id`
and `tool_call_id` of the call joined by a dot.

`native_gate` and `input_denial` are synthetic contexts made by the sidecar;
their catalogue entries say when.

`captured.yaml` was captured by sending each `input` to the sidecar's event
endpoint (`kyvvu_hermes.serve_events.Service.handle`) on a local engine while
spying on `BehaviorTemplate.capture`. `context` is what the template received
and `expected` its reviewed result. `input.gate` runs the case under a policy
that requires a human gate; `input.oversize` names an argument the replay fills
with 300,000 characters.
