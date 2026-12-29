# Changelog

## [Unreleased]

- **Changed:** the socket, the lock, the process id and the log are now in `run/`, apart from the settings. A sandbox can
  make everything else read-only, so that a command cannot change the settings of Kyvvu. Run `kyvvu-hermes stop` before
  you update and `kyvvu-hermes setup` after it.
- **Changed:** `example.yaml` is now the same file in every integration, with six policies. Deleting and running code
  need an approval, nothing is sent after reading personal data, and more than 25 tool or model calls in a task
  and an unclassified step give a warning.
- Add `read-only.yaml` and `no-network.yaml`.
- Explain in `hermes-safety.yaml` what it does, what it does not see and how to use it.
- **Changed:** `hermes-safety.yaml` 1.1.0 also sees a dangerous command on a second line, such as `ls` followed by `rm -rf /`.
  A line of text that looks like such a command, for example in a commit message, is blocked too.
- **Added:** what comes from the web, a browser page, an MCP server or a connector has `target.trust: external`:
  `web_search`, `web_extract`, `x_search`, the tools that open a URL, the browser tools and every MCP or connector tool that
  reads. A manifest that already has a policy on `target.trust: external` now also applies to these steps.
- **Breaking for a custom template:** the context keys that only helped to write the expressions are gone, such as
  `secret_path_pattern`, `write_patterns` and `mcp_words`. A template that uses them needs `secret_files`, `classification` or `write_target` instead.

## [0.1.0] - Unreleased

- First version, for Hermes Agent 1.0.7 up to and including 1.1: a Hermes plugin and a
  `kyvvu-serve` sidecar that check every tool call before it runs, with the
  history of the session and its subagents.
- A warning can be accepted for the rest of the session. An approval that a policy
  requires covers one call when the policy has `bind: action`, and else the rest of the session.
- A behavior template of your own (`template_file`) can label a tool, for example as one that reads personal data.
- The Hermes Safety example manifest.
- The `kyvvu-hermes` command: `setup`, `status`, `stop`, `uninstall`, `serve`. `setup` and `status` warn about a
  Hermes version that is not supported.
