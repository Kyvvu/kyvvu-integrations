---
name: __name__
description: Add Kyvvu policy enforcement to __harness__ projects.
kind: framework
framework: __harness__
recognition:
  dependencies: [__harness__]
---

# Add Kyvvu to __harness__

Replace this starter with project recognition, the PyPI release install command,
the minimal integration change and a runnable local example using the packaged
manifest. Show an allowed step and a blocked step whose body never runs. Include
repository example and test commands, then explain obtaining a key with
`kyvvu connect` (install the command separately with `pip install kyvvu-cli`) and passing `KV_API_KEY` to integration setup.

Never import or depend on `kyvvu-cli` inside the integration. Never commit secrets.
Keep every command and Python sample covered by the package skill contract tests.
