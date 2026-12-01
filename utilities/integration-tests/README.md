# Shared integration contract

Install `kyvvu-integration-tests` through an integration's `test` extra. Import
`IntegrationTests` from `kyvvu_integration_tests.suite` and subclass it in a
collected test module. Supply `package`, `replay`, `config`, and `register` as
shown by the six reference integrations' `tests/test_factory_contract.py`.
The factory README defines the evidence schema, capture process and test steps.
Run `pytest tests/test_factory_contract.py -v -rxX` to see each step's result.
The package has no dependency on or import of kyvvu-cli.

The package also provides the factory catalogue importer and format-2 rule
proposer as Python module commands. See [the factory guide](../README.md) for
input formats, review steps and the full coding-agent instructions.
