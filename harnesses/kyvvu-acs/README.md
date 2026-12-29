# kyvvu-acs

<!-- BEGIN GENERATED STATUS -->
Status: **contributed** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Examples are source files in this repository. Run `git clone https://github.com/Kyvvu/kyvvu-integrations.git`
and use the cloned workspace for the example commands below.

The offline example in `examples/` runs with the packaged manifest and
shows an allowed step and a blocked step. `integration.yaml` declares supported
versions; `docs/index.md`, `events/` and `skill/` reserve the standard factory paths.


A Kyvvu **Guardian** for the [OWASP Agent Control Standard (ACS)](https://github.com/GenAI-Security-Project/agent-control-standard):
a local HTTP service that governs an ACS-emitting agent harness against your
Kyvvu policies. The harness posts its lifecycle hooks as JSON-RPC to
`POST /acs`; the Guardian maps each hook to an AAG behavior, evaluates it
in-process, and answers with an ACS decision before the action runs. Apache-2.0.

For the `kyvvu` commands below, install the CLI separately with
`pip install kyvvu-cli`.

## Install

```bash
uv tool install kyvvu-acs
```

Installing `kyvvu-acs` provides `kyvvu-acs serve` without the platform CLI.
When installed together in one environment it also adds `kyvvu acs` and a line
in `kyvvu doctor` through entry-point metadata. Python 3.11+.

## Quick start

Start a Guardian on a manifest, then drive it with the mock harness. The
`kyvvu-acs serve` command comes with the installed package, but the mock harness
is **not** shipped in the wheel — it runs from a checkout of the repository, with
a Python that has `kyvvu-acs` and `httpx` (`uv tool install` does not provide one):

```bash
git clone https://github.com/Kyvvu/kyvvu-integrations
cd kyvvu-integrations
python -m pip install kyvvu-acs httpx
kyvvu-acs serve --policy-file harnesses/kyvvu-acs/kyvvu_acs/manifests/acs-guardian.yaml --allow-unsigned
python harnesses/kyvvu-acs/harness/mock_harness.py --url http://127.0.0.1:8787/acs --scenario full
```

The harness replays a whole session and exits 0; `rm -rf /` is denied and a
benign file read is allowed. The Guardian binds `127.0.0.1:8787` and also serves
a `GET /health` probe.

[`examples/claude-code/`](https://github.com/Kyvvu/kyvvu-integrations/tree/main/harnesses/kyvvu-acs/examples/claude-code/) shows this Guardian governing
Claude Code **over ACS** — a stdlib-only hook that forwards each tool call and
enforces the decision (deny, or an approval prompt under `--ask`). It is an
ACS-interop example. To govern Claude Code in production, prefer the first-class
`kyvvu-claude` integration
([docs](https://docs.kyvvu.com/integrations/claude-code/)), which covers more of
Claude Code's surface than a lifecycle-hook shim can.

## Manifests

| Manifest in [`kyvvu_acs/manifests/`](https://github.com/Kyvvu/kyvvu-integrations/tree/main/harnesses/kyvvu-acs/kyvvu_acs/manifests/) | Used by default without an API key | What it does |
|---|---|---|
| `acs-guardian.yaml` | Yes | The rules of the stock ACS guardian, as Kyvvu policies. |
| `acs-example-guardian.yaml` | No | The four refusals that the ACS-Core conformance suite checks. Use it together with `acs-guardian.yaml` to run that suite. |
| `example.yaml` | No | Six policies that every integration ships: deleting and running code need an approval, no sending after reading personal data, at most 25 tool calls and 25 model calls, and a warning on steps that Kyvvu does not recognise. |

To use another one, give the path of the file:

```bash
kyvvu-acs serve --policy-file path/to/example.yaml
```

These manifests are examples and give no guarantee that an agent is secure. The
[Kyvvu platform](https://docs.kyvvu.com/) has maintained manifests, shows what all your agents did, and
lets you change policies without touching this machine. With an API key, the manifests come from the
platform only, and a local file is not used.

## Documentation

Full documentation — the three-layer architecture, signing and rotation, the
per-rule mapping table, `ask` → `step.gate`, the example manifest and the known
limitations — is at
[docs.kyvvu.com → Integrations → ACS Guardian](https://docs.kyvvu.com/integrations/acs/).
The wire protocol a harness must speak is in
[`kyvvu_acs/acs/README.md`](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-acs/kyvvu_acs/acs/README.md).

The bundled behavior template is `kyvvu_acs/templates/acs.template.yaml`.

## Run the example and tests

The examples are source files and are not included in wheels. With Python and
pip, clone the repository and run the offline example (no uv or test extras needed):

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu-acs httpx httpx2  # the examples' HTTP clients
python harnesses/kyvvu-acs/examples/offline.py
```

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory harnesses/kyvvu-acs python examples/offline.py
uv run --no-sync --directory harnesses/kyvvu-acs pytest tests/ -q
```

The example replays real hook messages locally. It prints `ALLOWED: ls -la` and
`BLOCKED: rm -rf / (body did not run)`. These strings are test payloads, never commands
to execute. The replay simulates the harness respecting a deny; it does not prove that a
live harness respects it.

The example loads a manifest shipped inside the integration package. It runs offline with no account, allows `ls -la`, and blocks `rm -rf /` before its body runs. Only the allowed operation appears in the returned execution list.
