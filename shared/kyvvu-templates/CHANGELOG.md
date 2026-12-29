# Changelog

## [Unreleased]

- Add named expression functions for the arguments, name and command of a tool, so that a template holds no loop, condition or regular expression. They are listed in the README. The templates of kyvvu-claude, kyvvu-hermes, kyvvu-acs, kyvvu-pydantic-ai, kyvvu-langchain, kyvvu-langgraph and kyvvu-crewai use them.

## [1.4.0] - 2026-12-24

- Add the expression function `tool_verb(name)`: the verb of a tool from its name, and `POST` when the name does not say.
- Add the expression function `sql_verb(text)`: the verb of a SQL statement, from the words in the whole text, and `POST` when it knows none of them.

## [1.3.1] - Unreleased

- Release 2.0, rebuilt with the engine 2.0.2 release. 1.3.0 was a release candidate and was never published.

## [2.0.0] - Unreleased

- Standardize public terminology on behavior and decorator integration; CLI plugin kinds are `framework` and `harness` (replacing `library` and `host`). This is a clean 2.0 break without aliases.


## [1.3.0] - Unreleased

- **Changed:** format 2 overlays supplied as loaded templates also require an explicit boundary key to match task boundaries. Guarded rules now warn when loaded, naming the rule and required key. Boundary keys must always be declared in `context_keys`.

- Add `boundary_key`: a template names the context key that marks a task boundary. A format 2 overlay rule then matches a boundary only when its `match` states that key; a rule that does not mention it no longer maps a session's implicit `task.start`.
- Bound template loading, expression complexity, event iterations, allocations and output; reject cycles. Regex execution counts interpreter work, with separate compilation limits and a documented Python regex subset. Event mapping has no wall-clock limit. Exhausted events warn and map to an unmatched step.
- Preserve legacy rule semantics and colliding user rules when overlaying format 2 templates; render nested behavior lists only in format 2.

- Add opt-in format 2 typed expressions, ordered context derivation and finalization, with no arbitrary code execution. Format 1 user templates remain compatible.
- Add shared capture, overlay and declared-name functions for complete integration mappings and trusted-name validation.

## [1.2.0] - Unreleased

- **Changed:** requires `kyvvu-engine>=2.0.0,<3.0.0`, released with the engine's 2.0.0 release set. No change to the template format or the public interface.

## [1.1.0] - 2026-11-13

- **Added:** the kyvvu-claude classification and write-target keys and the ACS context keys are known, so those templates load without warnings.
- **Changed:** one MCP write list, shared by kyvvu-claude and kyvvu-acs.

## [1.0.0] - 2026-10-31

- First standalone release of behavior templates: `BehaviorTemplate`,
  `load_template`, `deep_merge`, `discover_templates` and `TemplateError`,
  moved out of `kyvvu-engine`, which no longer exports them. Requires
  `kyvvu-engine>=1.0.0,<2.0.0`; licensed Apache-2.0.
