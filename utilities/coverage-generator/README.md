# Coverage statement generator

The implementation ships with the shared test package, in
`kyvvu_integration_tests.coverage`. After installing the test extra, run
`kyvvu-integration-coverage <package-directory>`, or add `--check` to fail on
stale coverage without writing. Multiple package paths are accepted. Missing
or ambiguous coverage markers and invalid event evidence are errors.

The generator reads the catalogue, ignore list and behaviour template. Keep
its generated statement between the markers in docs/index.md; copy the same
statement to the existing public guide and its docs-site pair until automatic
site ingestion is available.
