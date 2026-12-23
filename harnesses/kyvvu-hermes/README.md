# kyvvu-hermes

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Kyvvu for [Hermes Agent](https://github.com/NousResearch/hermes-agent) 1.x. Every
tool call Hermes makes is checked against your policies before it runs. The
check takes the whole session into account, including what its subagents did, so
a policy can say "no network command after a secret was read". Every step is
recorded in a trace.

Kyvvu installs as a Hermes plugin. Hermes itself is not changed or forked.

- [Requirements](#requirements)
- [Install](#install)
- [Try it](#try-it)
- [What the example manifest does](#what-the-example-manifest-does)
- [Use the Kyvvu platform](#use-the-kyvvu-platform)
- [What the user sees](#what-the-user-sees)
- [Limits](#limits)
- [Configuration](#configuration)
- [Run the sidecar separately](#run-the-sidecar-separately)
- [Commands](#commands)

## Requirements

- Hermes Agent 1.0.7 or 1.0.8. `hermes --version` shows yours.
- Python 3.11 or newer for `kyvvu-hermes`, and macOS or Linux.

Hermes 0.x is not supported. The `hermes-agent` package on PyPI is still 0.19.0;
Hermes 1.x comes from the
[Hermes installer, its Docker image or Nix](https://hermes-agent.nousresearch.com/docs/getting-started/installation).

## Install

`kyvvu-hermes` is not on PyPI yet. Install it from source, in an environment of
its own and not in Hermes' Python environment:

```sh
uv tool install "kyvvu-hermes @ git+https://github.com/Kyvvu/kyvvu-integrations.git#subdirectory=harnesses/kyvvu-hermes"
kyvvu-hermes setup --local
```

`pipx install` takes the same address. `setup --local` needs no account and sends
nothing anywhere. It does three things:

1. It copies the plugin to `~/.hermes/plugins/kyvvu`.
2. It adds `kyvvu` to `plugins.enabled` in `~/.hermes/config.yaml`.
3. It saves its own settings in `~/.kyvvu/integrations/hermes/`.

If your Hermes home is elsewhere, set `HERMES_HOME` or pass `--hermes-home`.
Start a new Hermes session afterwards, because a running session does not load
new plugins. Then check the install:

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
tail -f ~/.kyvvu/integrations/hermes/serve.log
```

```text
11:49:20 [kyvvu] allow  terminal: git status --short
11:49:27 [kyvvu] ask    terminal: git reset --hard  (warning: Ask before git reset --hard)
11:49:31 [kyvvu]        terminal: git reset --hard  approved by the user
11:49:40 [kyvvu] block  terminal: git push --force origin main  (Ask before force push; No force push to main or master)
```

## What the example manifest does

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

The trace sent to the platform holds tool input and output as key lists and
lengths, not as content. The fields that policies look at are sent as they are:
commands, file paths, URLs and search queries. `log_full_content` sends
everything.

## What the user sees

| Decision | In Hermes |
| --- | --- |
| allow | The tool runs. |
| block | The tool does not run. The model gets `[kyvvu] blocked by policy: <policy names>` as the result. |
| warn (`severity: high`) | Hermes shows its approval prompt with the warning. When no user is present, the tool runs and the warning is written to the log. |
| approval required (a `step_requires_gate` policy for a human gate) | Hermes shows its approval prompt. The tool runs only when a person approves this call. Kyvvu records the answer in the trace. |

A blocked call does not stop the agent. The model reads the reason and may try
something else, which is checked as well. The session is recorded as `task.error`.

An approval covers one call, also when the user picks "for this session" or
"permanent" in Hermes.

## Limits

**Sessions Kyvvu does not check**

- `hermes --safe-mode` loads no plugins, and `--ignore-user-config` loads none
  from your configuration.
- Kyvvu runs as the same operating-system user as Hermes. A person or a program
  with that user's rights can change the plugin or stop the sidecar. The example
  manifest blocks the obvious ways for the agent itself, by matching text. Use a
  sandbox for Hermes as a second level, and
  [run the sidecar separately](#run-the-sidecar-separately) to keep the policies
  and the API key out of the agent's reach.
- **When the sidecar cannot be reached, tool calls run unchecked by default.**
  `kyvvu-hermes setup --fail-mode closed` blocks them instead.

**What a policy cannot see**

- Terminal policies match the text of a command. Variables, `eval`, base64 and
  scripts can get past them.
- Kyvvu checks the call of a tool, not what happens inside it: commands in a shell
  script, the network traffic of a program, the work of an MCP server. Tool calls
  that a script makes from `execute_code` are checked one by one.
- Model calls are recorded after the provider answered and cannot be blocked.
  Messages of the user and answers of the agent are not recorded.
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
  an empty history, and so does one that continues after the sidecar was restarted.
  A secret read before that moment no longer counts.

The [integration page](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-hermes/docs/index.md#known-limitations)
lists every Hermes event and how Kyvvu treats it.

## Configuration

`setup` writes `~/.kyvvu/integrations/hermes/config.json`. After editing it, run
`kyvvu-hermes setup` once more; the next Hermes event uses the new settings.

| Setting | Default | Meaning | Setup option |
| --- | --- | --- | --- |
| `fail_mode` | `open` | What happens to tool calls when the sidecar cannot be reached: `open` runs them, `closed` blocks them. | `--fail-mode` |
| `enforce` | `true` | `false` records violations without blocking or asking. | `--enforce`, `--monitor` |
| `policy_file` | the example manifest | Manifest for local mode. | `--manifest` |
| `api_key` | empty | Kyvvu API key. Empty means local mode. | `--api-key`, `KV_API_KEY`, `--local` |
| `api_url` | `https://platform.kyvvu.com` | Platform URL. | `--api-url` |
| `agent_key` | `hermes-<host>-<user>` | Name of the agent on the platform. | `--agent-key` |
| `session_idle_seconds` | `86400` | How long the history of an idle session is kept. The sidecar stops after this long without events. | |
| `external_sidecar` | `false` | The sidecar is started separately and never by the plugin. | `--external-sidecar`, `--managed-sidecar` |
| `template_file` | empty | A behavior template whose rules are tried before the built-in ones. | |
| `log_full_content` | `false` | Platform mode: send full tool input and output. | |
| `log_location` | empty | Local mode: `stdout` or a file path for the trace. | |

The [behavior template](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-hermes/kyvvu_hermes/templates/hermes.template.yaml)
gives each Hermes tool its meaning for the policies. To describe a tool of your
own, write a template with a rule for it and set `template_file`.

## Run the sidecar separately

| Part | Where it runs | What it does |
| --- | --- | --- |
| Plugin | Inside Hermes | Sends each event to the sidecar over a private Unix socket and returns the answer. It uses the Python standard library only and keeps no state. |
| Sidecar | A process of its own | Keeps the history of each session and evaluates the policies with [`kyvvu-engine`](https://docs.kyvvu.com/engine). Only the sidecar talks to the platform. |

The plugin starts the sidecar when it is needed. You can also run it yourself, for
example in a container next to the one Hermes runs in:

```sh
export KYVVU_HERMES_CONFIG_DIR=/run/kyvvu     # a directory both sides can reach
kyvvu-hermes setup --external-sidecar --fail-mode closed --hermes-home /path/to/hermes-home
kyvvu-hermes serve --foreground
```

Set the same `KYVVU_HERMES_CONFIG_DIR` for Hermes, and give Hermes only the
`plugin/` folder in it. That folder holds the plugin's settings, the socket and the
access token. The API key, the policies and the log stay outside it. The files are
readable by their owner only, so both sides run under the same user id.

The agent can then no longer read or change its policies. Programs it runs can
still reach the socket, and the plugin itself is still in the Hermes home.

Our tests cover two separate processes on one machine. We have not tested a setup
with two containers.

## Commands

| Command | What it does |
| --- | --- |
| `kyvvu-hermes setup` | Install and enable the plugin, save the settings, and register with the platform when a key is given. |
| `kyvvu-hermes status` | Show the plugin, the mode, the source of the policies and the sidecar. |
| `kyvvu-hermes stop` | Stop the sidecar. The next Hermes event starts it again. |
| `kyvvu-hermes uninstall` | Remove the plugin and restore `config.yaml`. `--purge` also deletes the settings. |
| `kyvvu-hermes serve` | Run the sidecar. The plugin does this for you. |

## Develop

From a checkout of this repository:

```sh
uv run --no-sync --directory harnesses/kyvvu-hermes python examples/offline.py
uv run --no-sync --directory harnesses/kyvvu-hermes pytest tests/ -q
```

The example needs no Hermes. The tests run a real Hermes 1.0.8 with a local
stand-in for the model. They check it out and install it in
`~/.cache/kyvvu-hermes-tests` on first use; `KYVVU_HERMES_TEST_PYTHON` points them
at the Python of an existing install.

[Documentation](https://docs.kyvvu.com/)
