# Changelog

## [Unreleased]

- Add `paused_runs`: a run that pauses with `interrupt()` continues in the same task when it resumes.
- Add `check_gate_example`: an agent continues after a block that only needs a passed gate.
- The CrewAI conformance replay ends itself at a block that only needs an approval, because the crew can now continue.
- Check that a verb in a replacement template reaches the recorded action.
- Add `check_tool_properties` and `check_final_answer`: the same tool call and final answer have the same properties in every integration.

## [2.0.0] - Unreleased

- Require harness kind and display metadata instead of agent; discover packages in `harnesses/` instead of `agents/`. Status, layout and verification checks use the new names with no aliases.
- Standardize public terminology on behavior and decorator integration.
