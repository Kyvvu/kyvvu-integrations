"""The Claude mapper preserves credential verbs from matched behaviors."""

from unittest.mock import patch


import pytest
from kyvvu_engine.schemas import ActionKind, Verb

from kyvvu_claude import mapper


@pytest.mark.parametrize("verb", list(Verb))
def test_claude_mapper_preserves_credential_verb_from_matched_behavior(verb: Verb) -> None:
    matched = {
        "kind": "step.credential", "verb": verb.value,
        "step_name": "credential_operation",
    }
    stub = mapper._template().overlay({"rules": [{
        "id": "credential", "match": {}, "behavior": matched,
    }]})
    with patch.object(mapper, "_template", return_value=stub):
        behavior = mapper.map_tool_to_behavior("CredentialTool", {}, "task", 1)

    assert behavior.kind is ActionKind.step_credential
    assert behavior.verb is verb
