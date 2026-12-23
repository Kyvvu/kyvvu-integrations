# Build an integration

This is the factory's coding-agent instruction document, rather than a skill.
Read it together with [README.md](README.md), the selected skeleton, the shared
suite in `utilities/integration-tests/kyvvu_integration_tests/suite.py` and the template
format in `shared/kyvvu-templates/README.md`. Run commands below from the
repository root. Checkout paths are repository-relative; `events/`, `tests/`,
`examples/`, `docs/`, `skill/`, templates and manifests describe the package
being authored. Markdown links are relative to this document. The result is a
package in the standard form, with reviewed event evidence and passing tests;
passing tests alone does not certify it.

## Start with the documented upstream surface

1. Decide the kind: `framework` imports the engine into the upstream process;
   `harness` forwards hooks to a separate `kyvvu-serve` process. Copy
   `utilities/skeletons/<kind>/` into `frameworks/kyvvu-<name>/` or
   `harnesses/kyvvu-<name>/`. Replace every token in filenames and contents,
   including `__manifest__` and `__test__`. Set the kind only in
   `integration.yaml`, record supported upstream versions, and leave
   `certified: false`. Retain all required skeleton paths.
2. Read the upstream versioned callback/hook documentation, including inherited
   callbacks, lifecycle/completion events and optional events. Follow links to
   payload schemas. Record the exact HTTPS URL and upstream version, or a dated
   documentation snapshot. Do not construct the catalogue from our template or
   only from subscribed callbacks. Compare the list to the upstream public
   callback API to catch omissions. Describe operations that produce no event.
3. Transcribe the documented events into a local YAML list using the format in
   [README.md](README.md#build-a-catalogue-from-documentation). Use dotted paths
   for nested payload fields, retain upstream spelling, and describe when the
   event fires (especially whether execution has already occurred). This is a
   reviewed transcription, not a web scraper. Do not copy entire documentation
   pages or assume that a field name proves its meaning. Record synthetic
   contexts separately and label their provenance in their description.
4. Run the catalogue importer to a new file, review it against those docs, then
   move the reviewed file to `events/catalogue.yaml`. The importer retains a
   source per event and deduplicates the source list; it deliberately leaves
   `rules: []`. Start `events/ignored.yaml` with `ignored: {}`. Document the
   sources, capture procedure, and payload-field meanings in `events/README.md`.
   Add a nonempty `not_capturable` explanation for events that cannot become
   independent template contexts. Do not hide them from the catalogue.

## Capture first, then assign meaning

5. Implement the mapper as capture only. Drive the real callback or hook with
   deterministic local inputs while spying on `BehaviorTemplate.match()` or
   `capture()`. Save each original replay `input`, stable captured `context`,
   unique case `id` and catalogue `event` in `events/captured.yaml`. Pending
   cases may have `rule: null` until reviewed. Sanitize secrets and account data;
   omit random upstream task identifiers. Capture variants and failure paths, not
   just the happy path. Mark completion events that only enrich a pending
   action as not independently capturable, with the reason.
6. Load the template through `BehaviorTemplate.from_path()` and apply `match()`
   or `capture()`. Pass upstream data unchanged. The mapper must contain no
   event-to-kind/verb, shell, capability, secret-path or trust classification.
   Template format 2 owns context derivations, typed expressions and finalization.
   Supply transport identity/time/sequence separately to `capture()`.
7. Run the rule proposer to a new review file outside the integration. It lists
   events with neither rules nor ignore entries, suggests kinds/verbs from
   names and payload shape, and ranks nearby rules using names and captured
   field overlap. Read its evidence and warnings. Similarity is a hint, not
   proof; no captured values or neighbouring trust properties are copied into
   the proposed behavior. Unrecognised events get `step.unknown`.
8. Review each proposed selector against the real context, and kind/verb against
   the engine's AAG vocabulary and upstream timing. Use nearby rules as examples,
   not inherited authority. One event may need several conditional rules. Add
   properties, derivations and finalization in the template as required. Check
   typed results with `BehaviorTemplate.match()`; do not evaluate captured
   strings as expressions. Review task boundaries explicitly. Before accepting
   a draft, remove its review metadata and merge only reviewed rules into
   `<module>/templates/<name>.template.yaml` with `format_version: 2`.
9. Account for every catalogue event with rule IDs or an explicit ignore reason,
   exclusively. Set every mapped case's first matching `rule` and complete
   reviewed `expected` result, including properties. Never generate expectations
   during tests. Every rule, including catch-all/conditional rules, needs a
   captured case. Keep ignored events' captures where independently capturable.
   The shared suite intentionally fails while evidence is incomplete.

## Finish the runnable package

10. Return engine decisions to the upstream before execution: blocked bodies never
    run, warnings reach the upstream, and gates use its approval mechanism. Harness
    integrations use `kyvvu_engine.harness_decision`, forward hooks to
    `kyvvu-serve`, and keep task state and engine construction out of hooks.
    Implement idempotent setup and an uninstall that restores previous settings.
    Follow the factory README's credential and registration contract; local
    mode requires no key, registration assigns no manifest, and configuration
    lives under the integration's own directory.
11. Write an example manifest inside the import package and an
    `examples/offline.py` that loads that packaged manifest, runs an allowed
    step, and blocks another before its body runs. Expose `run()` returning
    the executed bodies, print `ALLOWED:` and `BLOCKED:`, and require no account,
    credentials, model download or IP connection. Harness examples replay the
    real hook protocol locally. Test warning, gate and denial paths separately.
12. Publish a `kyvvu.templates` entry point and include templates and manifests
    in the wheel. Author `README.md`, `CHANGELOG.md` and `skill/SKILL.md` with
    installation and practical agent usage for this integration. Replace the
    skeleton's skill placeholder; keep its instructions consistent with the
    public configuration and offline example.
13. Copy `utilities/docs-template/index.md` to `docs/index.md`, fill its six
    sections and all four limitation subsections, then run
    `uv run --no-sync kyvvu-integration-coverage <package-directory>`.
    Never write coverage by hand. Verify with the same command plus `--check`.
    Maintain any existing public guide and published site pair using the same
    generated coverage and limitations. Use the repository's docs generator
    and navigation/source mapping rules where applicable.

## Dependencies and public content

The engine depends on no integration; the CLI and platform depend only on the
engine. Integrations may depend on the engine and other integrations, including
`kyvvu-templates`. Never depend on or import `kyvvu-cli`, including in tests.
Optional CLI plugins expose a Typer app and plain diagnostic data, never CLI
classes. Keep sibling requirements within their declared major compatibility
range and use workspace sources; the repository root owns the engine pin.
Format 2 requires `kyvvu-templates>=1.3,<2`. Declare upstream dependencies and type
stubs in the package that uses them, including its own dev extra.

Publish only public upstream URLs, synthetic local examples and sanitized
captures. Do not include customer names, account data, credentials, internal
hostnames, private repository links or issue/PR references in public text.
Use decorator integration in public pages. Check licences before copying upstream
content. Do not read secrets or make external account calls to build fixtures.

## Verify until finished

14. Subclass `IntegrationTests` in `tests/test_factory_contract.py`, supplying
    the package directory, replay callable, configuration factory and
    registration callable. Replay must drive the real capture entry point,
    not call the template directly. Add package tests for enforcement and upstream
    edge cases. Verify template replacement changes the mapper's returned
    action, including properties. Follow TDD for behavior changes.

    Required verification steps, declared in `tests/verification.yaml`, run with
    real upstream objects for every framework and harness integration:

    - Step 14 (A): the arguments passed to the governed callable equal those
      evaluated, or the call is blocked. For the decorator this is the callable
      Kyvvu directly wraps; transformers inside it belong to the governed body.
      Put Kyvvu innermost relative to input transformers. Include validators
      and later input-changing hooks.
    - Step 15 (B): under `step_requires_gate` with `bind: action` and
      `gate_kind: human`, approval satisfies only the call named by
      `properties.approves`, matching its non-empty `properties.call_id`.
      Exercise parallel interleaving wherever the upstream supports parallelism.
    - Step 16 (C): recovery of a hard block cannot produce a successful
      `task.end`. Assert both the executed bodies and terminal trace; the
      guarded upstream entry point must withhold a blocked action's result. Missing
      native evidence leaves the integration contributed. A block that only
      needs a passed human gate is not a hard block: use `check_gate_example` from
      `kyvvu_integration_tests.recovery` to show that the agent can continue.
    - Step 17 (D): compare small and oversized events (for example 1 MiB model
      input/history or tool arguments) through real upstream objects. The large
      event keeps the small event's kind, verb and classification, with copied
      payload truncation marked in `properties.template_truncation`, or is
      denied before its body runs. Check recorded payloads and executed bodies;
      an allowed `step.unknown` fallback is not oversized-event evidence.

15. Run `uv sync --all-packages --all-extras`. Packaging edits require
    `make lock`, `make lock-check` and `make version-check`. Run
    `python3 scripts/check-packages.py --package <distribution>` for isolated
    package ruff, `mypy --strict` and pytest checks, then `make check`.
    Fix failures without disabling tests or suppressing type errors. Re-run
    the shared suite until layout, capture accounting, rule fixtures, template
    replacement, mapper purity, offline enforcement, docs and registration all
    pass. Report the exact commands and results and any limitations.
16. Inspect the built wheel to confirm packaged templates/manifests, install it
    in a fresh environment as a customer would, and run the offline example.
    Keep large build/test environments in the repository's designated temporary
    directory and remove them when finished. Do not claim real-upstream verification
    from offline replay; report any separate live verification explicitly.

A live acceptance run against a previously unsupported framework is separate
from implementing these factory tools and instructions.
