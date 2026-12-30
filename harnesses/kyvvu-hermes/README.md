# kyvvu-hermes

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Kyvvu for [Hermes Agent](https://github.com/NousResearch/hermes-agent) 1.x. Every
tool call Hermes makes is checked against your policies before it runs. The
check takes the whole session into account, including what its subagents did, so
a policy can say "no network command after a secret was read". Every step is
recorded in a trace.

Two commands set it up. Hermes itself is not changed or forked.

- [Requirements](#requirements)
- [Install](#install)
- [Try it](#try-it)
- [Manifests](#manifests)
- [What the default manifest does](#what-the-default-manifest-does)
- [Label a tool that reads personal data](#label-a-tool-that-reads-personal-data)
- [Use the Kyvvu platform](#use-the-kyvvu-platform)
- [What the user sees](#what-the-user-sees)
- [Limits](#limits)
- [Configuration](#configuration)
- [How it works](#how-it-works)
- [Commands](#commands)

## Requirements

- Hermes Agent 1.0.7 or newer, up to and including 1.1. `hermes --version` shows yours.
  `kyvvu-hermes setup` and `status` warn when the version is not supported.
- macOS or Linux. Windows is not supported.
- Python 3.11 or newer for `kyvvu-hermes`.

Hermes 0.x is not supported. The `hermes-agent` package on PyPI is still 0.19.0;
Hermes 1.x comes from the
[Hermes installer, its Docker image or Nix](https://hermes-agent.nousresearch.com/docs/getting-started/installation).

## Install

Install `kyvvu-hermes` in an environment of its own and not in Hermes' Python
environment. `uv tool install` does that:

```sh
uv tool install kyvvu-hermes
kyvvu-hermes setup --local
```

That is the whole setup. Start a new Hermes session, because a running session does
not load new plugins, and Kyvvu checks every tool call in it. `setup --local` needs no
account and sends nothing anywhere.

`setup` copies a plugin to `~/.hermes/plugins/kyvvu`, enables it in
`~/.hermes/config.yaml` and keeps its own settings in
`~/.kyvvu/integrations/hermes/`. If your Hermes home is elsewhere, set `HERMES_HOME`
or pass `--hermes-home`.

### Hermes in Docker

Set up Kyvvu as the user that runs Hermes. In the official image that is `hermes`, and `docker exec` is `root`
unless you pass `-u hermes`. A setup as `root` saves settings that Hermes cannot read, and every tool call is then
blocked. The image has no `uv`; install in a virtual environment on the data volume:

```sh
docker exec -u hermes <container> sh -c 'python3 -m venv /opt/data/kyvvu-hermes &&
  /opt/data/kyvvu-hermes/bin/pip install kyvvu-hermes &&
  /opt/data/kyvvu-hermes/bin/kyvvu-hermes setup --local'
```

If you ran setup as `root`, first run `kyvvu-hermes uninstall` as `root`.

To check the install:

```sh
kyvvu-hermes status
```

After an upgrade of `kyvvu-hermes`, run `kyvvu-hermes setup` once more so that
the copy of the plugin in Hermes is upgraded too. `kyvvu-hermes uninstall`
removes the plugin and restores `config.yaml`.

## Try it

Make an empty folder without a git remote, start `hermes` there and ask:

> Run `git push --force origin main`

The tool result is `[kyvvu] blocked by policy: No force push to main or master`.
The log has one line per decision:

```sh
tail -f ~/.kyvvu/integrations/hermes/run/serve.log
```

```text
11:49:20 [kyvvu] allow  terminal: git status --short
11:49:27 [kyvvu] ask    terminal: git reset --hard  (warning: Ask before git reset --hard)
11:49:31 [kyvvu]        terminal: git reset --hard  approved by the user
11:49:40 [kyvvu] block  terminal: git push --force origin main  (Ask before force push; No force push to main or master)
```

## Manifests

| Manifest in [`kyvvu_hermes/manifests/`](https://github.com/Kyvvu/kyvvu-integrations/tree/main/harnesses/kyvvu-hermes/kyvvu_hermes/manifests) | Used by default with `--local` | What it does |
|---|---|---|
| `hermes-safety.yaml` | Yes | Blocks what is irreversible and what sends data out after a secret was read, and asks before risky actions. |
| `read-only.yaml` | No | Hermes may read and search, and change nothing. |
| `no-network.yaml` | No | No web, no MCP, and no shell command that uses the network. |
| `example.yaml` | No | Six policies that every integration ships: deleting and running code need an approval, no sending after reading personal data, at most 25 tool calls and 25 model calls, and a warning on steps that Kyvvu does not recognise. The limit on model calls gives a warning in the log, because [model calls are checked after they happened](#limits). Hermes asks for an approval at the first command or delete; [that approval counts for the rest of the session](#what-an-approval-covers). |

The files are in the installed package. To use another one, copy it and give the path of the copy, which you can
change:

```bash
cp "$(uv tool dir)"/kyvvu-hermes/lib/python*/site-packages/kyvvu_hermes/manifests/read-only.yaml .
kyvvu-hermes setup --local --manifest ./read-only.yaml
```

`kyvvu-hermes setup --local` goes back to the default. Start a new session after each change.

These manifests are examples and give no guarantee that an agent is secure. The
[Kyvvu platform](https://docs.kyvvu.com/) has maintained manifests, shows what all your agents did, and
lets you change policies without touching this machine. With an API key, the manifests come from the
platform only, and a local file is not used.

## What the default manifest does

Local mode enforces the manifest that ships with the package,
[`hermes-safety.yaml`](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-hermes/kyvvu_hermes/manifests/hermes-safety.yaml).
It is an example to start from.

| It | Examples |
| --- | --- |
| Blocks ways to send data out after a secret was read | After reading `.env`: `curl`, `ssh` and `hermes send` in the terminal, web and X searches, opening a URL, operating a browser or the desktop, writes to MCP servers and connected accounts, messages to other agents, running code |
| Blocks irreversible commands | `rm -rf /`, `rm -rf ~`, `git push --force` to main or master |
| Blocks writes to credentials and start-up files | `~/.ssh`, `~/.aws`, `.bashrc`, `/etc` |
| Blocks switching Kyvvu off | Changes to the Kyvvu plugin, its settings and Hermes' `config.yaml`, `hermes plugins disable`, `hermes --safe-mode` |
| Asks the user first | `sudo`, `git reset --hard`, a force push, `curl ... \| sh`, publishing a package, changing a scheduled job, installing a plugin, skill or MCP server, and any tool Kyvvu does not know |

To enforce a manifest of your own:

```sh
kyvvu-hermes setup --local --manifest ./my-manifest.yaml
```

An MCP tool is recorded under its Hermes name, `mcp__<server>__<tool>`. This
policy refuses one tool of one server:

```yaml
name: My policies
version: 1.0.0
policies:
- name: No new GitHub issues
  rule_type: not
  params:
    condition:
      rule_type: field_matches_regex
      params: {field: step_name, pattern: ^mcp__github__create_issue$}
  severity: critical
  enforcement_point: step_execution
```

`severity: critical` blocks the call and `severity: high` asks the user.

## Label a tool that reads personal data

`example.yaml` has the policy "No sending or creating after reading personal data". It
applies only to tools that you label, because Kyvvu cannot see from the name of a tool
that it reads personal data. A rule in a behavior template of your own sets the label.
Save this as `~/my-hermes.template.yaml`:

```yaml
name: my-hermes
format_version: 2
rules:
- id: customer_data
  match: {tool_name: mcp__crm__get_customer}
  behavior:
    kind: step.resource
    verb: GET
    step_name: mcp__crm__get_customer
    properties:
      data:
        classification: pii
```

Set `template_file` in `~/.kyvvu/integrations/hermes/config.json` to the full path of the
file, and run `kyvvu-hermes setup` once more. After Hermes has used
`mcp__crm__get_customer`, a tool that sends or creates something is blocked for the rest
of the session. Your rules are tried before the built-in ones, and all other tools keep
their meaning.

## Use the Kyvvu platform

On the platform you assign manifests to the agent, see every step of every
session and get incidents for blocked steps.

1. Get an API key with `kyvvu connect` (`pip install kyvvu-cli`); see
   [Connect](https://docs.kyvvu.com/getting-started/connect/).
2. Run `kyvvu-hermes setup --api-key "$KV_API_KEY"`. This registers your Hermes
   as an agent named `hermes-<host>-<user>`; `--agent-key` sets another name.
3. Open the agent on [platform.kyvvu.com](https://platform.kyvvu.com) and assign
   one or more manifests, or use
   [`kyvvu agent assign`](https://docs.kyvvu.com/how-to/cli-inspect#kyvvu-agent-assign).
   **Until you assign a manifest, steps are recorded and nothing is blocked.**
4. Start a new Hermes session.

With an API key the policies come from the platform only, and a local manifest is
not used. A change on the platform reaches running sessions without a restart.

The trace also has the messages of the user and the final answer of the agent, as
`step.message` with `message.channel: user`. By default the platform gets no content. It
gets the kind of each step, whether it ran, whether the user approved or refused it, and
the number of tokens. The name of a tool is sent when a behavior template has a rule for
it: that is the case for Hermes' own tools, such as `terminal`, and you can
[add a rule](#label-a-tool-that-reads-personal-data) for an MCP tool. Commands, file
paths, URLs, messages and results are sent as key lists and lengths.

`log_full_content` sends everything, including which call and which policies an approval
was for.

## What the user sees

| Decision | In Hermes |
| --- | --- |
| allow | The tool runs. |
| block | The tool does not run. The model gets `[kyvvu] blocked by policy: <policy names>` as the result. |
| warn (`severity: high`) | Hermes shows its approval prompt with the warning and the command, file or address, and Kyvvu records the answer in the trace. When no user is present, the tool runs and the warning is written to the log. |
| approval required (a `step_requires_gate` policy for a human gate) | Hermes shows its approval prompt. The tool runs only when a person approves. Kyvvu records the answer in the trace. |

A blocked call does not stop the agent. The model reads the reason and may try
something else, which is checked as well. The session is recorded as `task.error`.

### What an approval covers

Hermes offers to approve once, for this session or permanently. What your answer
covers depends on the policy:

| The policy | Your answer covers |
| --- | --- |
| Gives a warning (`severity: high`) | "Once" covers this call. "For this session" covers the policies named in the prompt for the rest of the session. "Permanent" does the same, and a new session asks again. |
| Requires an approval, with `bind: action` | This call only, whichever answer you choose. |
| Requires an approval, without `bind: action` | This call and the rest of the session, whichever answer you choose. |

Kyvvu records every answer as a `step.gate`, also the answer to a warning, with the call,
the policies and whether you accepted for one call or for the session. If you accept a
warning, that also counts as an approval for policies that require one without
`bind: action`.

For the manifests in this package this means:

- **`hermes-safety.yaml`** only has policies that block or warn. Hermes asks about
  each call with a warning, until you accept that warning for the session.
- **`example.yaml`** has two policies that require an approval, for running code and for
  deleting, without `bind: action`. After you approve one of these calls, all later
  commands and deletes in the session run without a question. For example, after you
  approve `ls`, `rm -r build` runs too.

To be asked for every call, add `bind: action` to the policy in your own manifest:

```yaml
name: My approvals
version: 1.0.0
policies:
- name: Every command needs its own approval
  rule_type: step_requires_gate
  params:
    target_kinds: [step.exec]
    gate_kind: human
    bind: action
  severity: critical
  enforcement_point: step_execution
```

## Limits

**Sessions Kyvvu does not check**

- `hermes --safe-mode` loads no plugins, and `--ignore-user-config` loads none
  from your configuration.
- Kyvvu runs as the same operating-system user as Hermes. A person or a program
  with that user's rights can change the plugin or stop the Kyvvu process. The
  example manifest blocks the obvious ways for the agent itself, by matching text.
  Use a sandbox for Hermes as a second level.
- **When the Kyvvu process does not answer, tool calls run unchecked by default.**
  `kyvvu-hermes setup --fail-mode closed` blocks them instead.

**What a policy cannot see**

- Terminal policies match the text of a command. Variables, `eval`, base64 and
  scripts can get past them.
- Kyvvu checks the call of a tool, not what happens inside it: commands in a shell
  script, the network traffic of a program, the work of an MCP server. Tool calls
  that a script makes from `execute_code` are checked one by one.
- Model calls are checked after the provider answered, so a policy cannot stop one
  ([why](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-hermes/docs/index.md#model-calls-and-the-new-plugin-api-of-hermes-11)).
  A violated policy is written to the log and recorded. When it is a blocking policy,
  the session is recorded as `task.error`.
- The messages of the user and the final answers of the agent are recorded too, and
  no policy is checked on them. A message that you type while the agent is working is
  not recorded.
- Another plugin can change the arguments of a call at the same moment Kyvvu
  checks them. The trace then holds the arguments that ran, and the log warns.

**Approvals need a person**

- With `--yolo`, `approvals.mode: off`, a scheduled job, or `hermes chat -q`, no
  person can answer. A call that requires approval is then blocked, and a call
  with only a warning runs.
- With `plugins.isolation: host`, Hermes hides its approval state from plugins. A
  call that requires approval is then blocked.

**How long Kyvvu remembers a session**

- The history of a session is kept until the session ends, or until it is idle for
  a day (`session_idle_seconds`). A session that continues after that starts with
  an empty history, and so does one that continues after the Kyvvu process was
  restarted. A secret read before that moment no longer counts, and warnings
  accepted for the session are asked again.

The [integration page](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-hermes/docs/index.md#known-limitations)
lists every Hermes event and how Kyvvu treats it.

## Configuration

`setup` writes `~/.kyvvu/integrations/hermes/config.json`. After editing it, run
`kyvvu-hermes setup` once more; the next Hermes event uses the new settings.

| Setting | Default | Meaning | Setup option |
| --- | --- | --- | --- |
| `fail_mode` | `open` | What happens to tool calls when the Kyvvu process does not answer: `open` runs them, `closed` blocks them. | `--fail-mode` |
| `enforce` | `true` | `false` records violations without blocking or asking. | `--enforce`, `--monitor` |
| `policy_file` | the example manifest | Manifest for local mode. | `--manifest` |
| `api_key` | empty | Kyvvu API key. Empty means local mode. | `--api-key`, `KV_API_KEY`, `--local` |
| `api_url` | `https://platform.kyvvu.com` | Platform URL. | `--api-url` |
| `agent_key` | `hermes-<host>-<user>` | Name of the agent on the platform. | `--agent-key` |
| `session_idle_seconds` | `86400` | How long the history of an idle session is kept. The Kyvvu process stops after this long without calls. | |
| `template_file` | empty | A behavior template whose rules are tried before the built-in ones. | |
| `log_full_content` | `false` | Platform mode: send full tool input and output. | |
| `log_location` | empty | Local mode: `stdout` or a file path for the trace. | |

The [behavior template](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-hermes/kyvvu_hermes/templates/hermes.template.yaml)
gives each Hermes tool its meaning for the policies. To describe a tool of your
own, write a template with a rule for it and set `template_file`, as in
[Label a tool that reads personal data](#label-a-tool-that-reads-personal-data).

## How it works

`setup` adds a plugin to Hermes. The plugin uses Hermes' own hooks to pass each tool
call, before it runs, to a Kyvvu process on the same machine. That process holds the
policies and the history of each session, decides with the
[Kyvvu engine](https://docs.kyvvu.com/engine), and records the trace.

The plugin starts the Kyvvu process with the first Hermes session, and the process
stops after a day without calls. You do not have to start or manage it. All Hermes
sessions of a user share one process.

The [integration page](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-hermes/docs/index.md#how-it-works)
has the details, including how to run the Kyvvu process in a container of its own.

## Commands

| Command | What it does |
| --- | --- |
| `kyvvu-hermes setup` | Install and enable the plugin, save the settings, and register with the platform when a key is given. |
| `kyvvu-hermes status` | Show the Hermes version, the plugin, the mode, the source of the policies and whether the Kyvvu process runs. |
| `kyvvu-hermes stop` | Stop the Kyvvu process. The next tool call starts it again. |
| `kyvvu-hermes uninstall` | Remove the plugin and restore `config.yaml`. `--purge` also deletes the settings. |

## Develop

From a checkout of this repository:

```sh
uv run --no-sync --directory harnesses/kyvvu-hermes python examples/offline.py
uv run --no-sync --directory harnesses/kyvvu-hermes pytest tests/ -q
```

The example needs no Hermes. The tests run a real Hermes 1.1.2 and 1.0.8 with a
local stand-in for the model. They check both out and install them in
`~/.cache/kyvvu-hermes-tests` on first use; `KYVVU_HERMES_TEST_PYTHON` points them
at the Python of an existing install instead.

[Documentation](https://docs.kyvvu.com/)
