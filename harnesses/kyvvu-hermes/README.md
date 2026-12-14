# kyvvu-hermes

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Kyvvu for [Hermes Agent](https://github.com/NousResearch/hermes-agent). Every
tool call Hermes makes is checked against Kyvvu policies before it runs, with
the history of the session taken into account, and recorded in a trace.

Hermes is a harness: an agent you run, not one you write. Hermes has a plugin
system with a hook before every tool call, so Kyvvu installs as a Hermes plugin.
No fork of Hermes and no change to Hermes' code is needed.

## How it fits together

| Part | Where it runs | What it does |
| --- | --- | --- |
| Kyvvu plugin (`~/.hermes/plugins/kyvvu`) | Inside Hermes | Forwards Hermes' hooks to the sidecar over a private Unix socket and returns the answer: allow, block, or ask the user. It uses the Python standard library only and keeps no state. |
| Sidecar (`kyvvu-serve` with the Hermes extension) | Its own process | Turns each hook into an [AAG](https://github.com/Kyvvu/AAG) action with the behavior template, keeps the task history of each session, and evaluates the policies with `kyvvu-engine`. Only this process talks to the Kyvvu platform. |
| `kyvvu-hermes` command | Your shell | `setup`, `status`, `uninstall`. |

`kyvvu-hermes` is installed outside Hermes' own Python environment. Hermes
pins its dependencies to exact versions, and the plugin has none, so the two
cannot conflict.

## Install

Requirements: Hermes Agent 0.18.2 or 0.19.x (tested with 0.18.2 and 0.19.0),
Python 3.11+, macOS or Linux.

```sh
uv tool install kyvvu-hermes
kyvvu-hermes setup --local
```

`pipx install kyvvu-hermes` works as well, and so does a checkout of this
repository: `uv tool install ./harnesses/kyvvu-hermes`. `setup` does three
things:

1. It copies the plugin to `<hermes home>/plugins/kyvvu`. The Hermes home is
   `--hermes-home`, else `HERMES_HOME`, else `~/.hermes`.
2. It adds `kyvvu` to `plugins.enabled` in `<hermes home>/config.yaml`. Hermes
   loads a user plugin only when it is listed there.
3. It saves its own configuration in `~/.kyvvu/integrations/hermes/`.

Start a new Hermes session afterwards; a running session does not load new
plugins. The plugin starts the sidecar on the first event and the sidecar stops
after an hour without events. Running `setup` again changes nothing.

Check the install:

```sh
kyvvu-hermes status
```

## Local mode and the Hermes Safety manifest

`setup --local` needs no account. The sidecar enforces the manifest shipped in
this package,
[`hermes-safety.yaml`](kyvvu_hermes/manifests/hermes-safety.yaml), and sends
nothing anywhere. It is an example to start from:

| The manifest | Examples |
| --- | --- |
| Blocks sending data out after a secret was read | After `read_file .env`: `curl`, `ssh` and similar terminal commands, `web_search`, `web_extract`, browser navigation and input, `send_message`, MCP tools that write, `execute_code` |
| Blocks irreversible commands | `rm -rf /`, `rm -rf ~`, `git push --force` to main or master |
| Blocks writes to credentials and start-up files | `~/.ssh`, `~/.aws`, `.bashrc`, `/etc`, by file tools and by the terminal |
| Blocks switching Kyvvu off | Writes to `~/.hermes/plugins/kyvvu`, `~/.hermes/config.yaml` and `~/.kyvvu/integrations/hermes`; `hermes plugins disable` |
| Asks the user first | `sudo`, `git reset --hard`, force push, `curl ... \| sh`, publishing a package, changing a scheduled job, a tool the template has no rule for |

To use your own manifest locally:

```sh
kyvvu-hermes setup --local --manifest ./my-manifest.yaml
```

Terminal policies match the command text with regular expressions. Shell
indirection (variables, `eval`, base64) can get past them. Use operating-system
file and network controls as well.

## With the Kyvvu platform

On the platform you assign manifests to the agent, see every step of every
session, and get incidents for blocked steps.

1. Get an API key. `kyvvu connect` creates one from the command line
   (`pip install kyvvu-cli`); see
   [Connect](https://docs.kyvvu.com/getting-started/connect/).
2. Run setup with the key:

   ```sh
   kyvvu-hermes setup --api-key "$KV_API_KEY"
   ```

   Setup registers this Hermes install as an agent named
   `hermes-<host>-<user>` (`--agent-key` changes the name) and prints its id.
3. On [platform.kyvvu.com](https://platform.kyvvu.com), open the agent and
   assign one or more manifests, or use
   [`kyvvu agent assign`](https://docs.kyvvu.com/how-to/cli-inspect#kyvvu-agent-assign).
   Registration assigns none. Until a manifest is
   assigned, steps are recorded and nothing is blocked.
4. Start a new Hermes session and run `kyvvu-hermes status`.

With an API key the policies come from the platform only; the local manifest is
not used. The sidecar refreshes the policies on the engine's schedule, so a
change on the platform reaches a running session without a restart.

By default the trace sent to the platform carries tool input and output as key
lists and lengths, not as content. The fields the template derives for the
policies (the command, file paths, URLs) are sent as they are. Set
`log_full_content` to `true` to send full input and output.

## What the user sees in Hermes

| Engine decision | In Hermes |
| --- | --- |
| allow | The tool runs. |
| block | The tool does not run. The model receives `{"error": "[kyvvu] blocked by policy: <policy names>"}` as the tool result. |
| block that only an approval can lift (`step_requires_gate` with a human gate) | Hermes shows its own approval prompt. If the user approves, the sidecar records the approval as a gate for this one call and checks the call again before it runs. If the user declines, or nobody can be asked, the tool does not run. |
| warn | Hermes shows its approval prompt with the warning. When nobody can be asked (`hermes chat -q`, cron, `--yolo`), the tool runs and the warning is written to Hermes' log. |

A blocked call marks the session's task: it ends as `task.error`, also when the
model carries on with something else.

Hermes' own screen shows a blocked call as a tool call without a result. The
sidecar log has one line per decision, with the policies that decided it:

```sh
tail -f ~/.kyvvu/integrations/hermes/serve.log
```

```text
18:21:07 [kyvvu] allow  terminal: git status --short
18:21:08 [kyvvu] block  terminal: git push --force origin main  (Ask before force push; No force push to main or master)
```

## Configuration

`~/.kyvvu/integrations/hermes/config.json`, written by `setup`:

| Setting | Default | Meaning | Setup option |
| --- | --- | --- | --- |
| `api_key` | empty | Kyvvu API key. Empty means local mode. | `--api-key`, `KV_API_KEY`, `--local` |
| `api_url` | `https://platform.kyvvu.com` | Platform URL. | `--api-url` |
| `agent_key` | `hermes-<host>-<user>` | Name of the agent on the platform. | `--agent-key` |
| `policy_file` | empty (the packaged manifest) | Manifest for local mode. | `--manifest` |
| `enforce` | `true` | `false` records violations without blocking. | `--monitor`, `--enforce` |
| `fail_mode` | `open` | What happens to tool calls when the sidecar cannot be reached: `open` runs them, `closed` blocks them. | `--fail-mode` |
| `template_file` | empty | A behavior template whose rules are tried before the built-in ones. | edit the file |
| `log_full_content` | `false` | Platform mode: send full tool input and output in the trace. | edit the file |
| `log_location` | empty | Local mode: `stdout` or a file path for the trace. | edit the file |
| `serve_idle_exit_seconds` | `3600` | The sidecar stops after this long without events. | edit the file |

After editing the file, run `kyvvu-hermes stop`; the next Hermes event starts
the sidecar with the new settings.

The [behavior template](kyvvu_hermes/templates/hermes.template.yaml) is the one
place where a Hermes event gets its meaning. To map a tool of your own, write a
template with a rule for it and set `template_file`.

## Commands

| Command | What it does |
| --- | --- |
| `kyvvu-hermes setup` | Install and enable the plugin, save the configuration, register with the platform when a key is given. |
| `kyvvu-hermes status` | Show the plugin state, the mode, the policy source and the sidecar. |
| `kyvvu-hermes stop` | Stop the sidecar. |
| `kyvvu-hermes uninstall` | Stop the sidecar, remove the plugin, and restore `config.yaml`. `--purge` also deletes the saved configuration. |
| `kyvvu-hermes serve` | Run the sidecar. The plugin calls this. |

`uninstall` puts `config.yaml` back byte for byte when it was not changed since
setup. Otherwise it only takes `kyvvu` out of `plugins.enabled`.

## Limits to know before relying on it

The full list is under Known limitations in the
[integration page](docs/index.md#known-limitations).

- Hermes loads no plugins with `--safe-mode`, and none from the user
  configuration with `--ignore-user-config`. Such a session is not checked.
- Model calls are recorded after the provider answered. They cannot be blocked.
- User messages and final responses are not recorded as steps.
- A plugin of another author that registers a `tool_execution` middleware after
  Kyvvu's can change the arguments after Kyvvu's last check.
- When the sidecar stops during a long session, the session continues as a new
  task with an empty history.

## Run the example and the tests

From a checkout of this repository:

```sh
uv run --no-sync --directory harnesses/kyvvu-hermes python examples/offline.py
uv run --no-sync --directory harnesses/kyvvu-hermes pytest tests/ -q
```

The example needs no Hermes install. `tests/test_real_hermes.py` and the
conformance replay run a real Hermes Agent. They build a Hermes environment
with `uv` in `~/.cache/kyvvu-hermes-tests` on first use;
`KYVVU_HERMES_TEST_PYTHON` points them at an existing one and
`KYVVU_HERMES_TEST_VERSION` selects the release (default 0.19.0).

[Documentation](https://docs.kyvvu.com/)
