"""The decorator integration recognizes credential reads, creation, rotation, and revocation."""

from kyvvu_integration_tests.engine_source import engine_source
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

from kyvvu import Kyvvu
from kyvvu.schemas import Action, ActionKind, EvalResult, Verb
from kyvvu.templates import load


@pytest.mark.parametrize("verb", list(Verb))
def test_decorator_template_maps_each_credential_operation(
    verb: Verb,
) -> None:
    matched = load("decorator").match({
        "kind": "step.credential", "verb": verb.value,
        "name": "credential_operation",
        "kwargs": {"name": "service_token", "provider": "vault"},
    })
    assert matched is not None
    assert matched["kind"] == "step.credential"
    assert matched["verb"] == verb.value
    assert matched["properties"]["auth"] == {
        "credential_name": "service_token", "provider": "vault",
    }


@pytest.mark.parametrize("verb", list(Verb))
def test_manual_credential_step_preserves_verb_in_evaluation_and_recording(verb: Verb) -> None:
    client = Kyvvu(agent_id="credential-agent")
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    client._runner = runner
    client.start_task("credential-task")
    runner.reset_mock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    client.add_step(ActionKind.step_credential, "credential_operation", verb=verb)

    intended = runner.evaluate.call_args.args[0]
    completed = runner.record.call_args.args[0]
    assert intended.verb is verb
    assert completed.verb is verb


def test_credential_verbs_need_no_aag_conformance_exception() -> None:
    allowed = engine_source(Path(__file__).resolve().parents[3]) / "conformance/aag" / "allowed_differences.yaml"
    entries = yaml.safe_load(allowed.read_text(encoding="utf-8"))
    assert not any(entry["id"] == "credential_verb_set" for entry in entries)


