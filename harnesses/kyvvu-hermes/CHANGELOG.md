# Changelog

## [0.1.1] - 2026-12-30

0.1.0 was not published to PyPI; its entries below apply to this release.

- **Added:** `setup` and `status` warn when the Hermes home belongs to another user, because Hermes then blocks every
  tool call. This happens with `docker exec` as `root` in the Hermes Docker image.
- **Added:** the README says how to set up Kyvvu in the Hermes Docker image.

## [0.1.0] - 2026-12-29

This is the first version, for Hermes Agent 1.0.7 up to and including 1.1.

- A Hermes plugin and a `kyvvu-serve` sidecar check every tool call before it runs, with the history of the
  session and its subagents.
- The trace has the messages of the user and the final answers as `step.message` with `message.channel: user`, the
  model calls, the tool calls and the approvals.
- Model calls are checked after they happened. A violated policy is logged and recorded, and cannot stop the call.
- `kyvvu-hermes setup`, `status`, `stop`, `uninstall` and `serve`. `setup` and `status` warn about a Hermes version
  that is not supported.
- Hermes asks the user after a warning, and when a policy requires an approval. A warning can be accepted for the rest
  of the session. An approval that a policy requires covers one call when the policy has `bind: action`, and else the
  rest of the session.
- The answer of the user to a warning or a required approval is recorded as a `step.gate` with the call, the policies and
  the scope of the answer.
- Four manifests: `hermes-safety.yaml`, which is the default without an account, `read-only.yaml`, `no-network.yaml` and
  `example.yaml`, which is the same file in every integration.
- `hermes-safety.yaml` also sees a dangerous command on a second line, such as `ls` followed by `rm -rf /`. A line of
  text that looks like such a command, for example in a commit message, is blocked too.
- What comes from the web, a browser page, an MCP server or a connector has `target.trust: external`: `web_search`,
  `web_extract`, `x_search`, the tools that open a URL, the browser tools and every MCP or connector tool that reads.
- A behavior template of your own (`template_file`) can label a tool, for example as one that reads personal data.
- The socket, the lock, the process id and the log are in `run/`, apart from the settings. A sandbox can make everything
  else read-only, so that a command cannot change the settings of Kyvvu.

If you installed an earlier version from source, run `kyvvu-hermes stop` before you update and `kyvvu-hermes setup` after
it. In a template of your own, replace the context keys `secret_path_pattern`, `write_patterns` and `mcp_words` with
`secret_files`, `classification` or `write_target`.
