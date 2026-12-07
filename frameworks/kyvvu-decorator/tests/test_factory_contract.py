"""Run the installable factory contract against this integration."""
from pathlib import Path

from kyvvu_integration_tests.suite import IntegrationTests
from kyvvu_integration_tests import reference, host_conformance
from typing import Any
from kyvvu import Kyvvu


def config(**kwargs: Any) -> Any:
    return Kyvvu(**kwargs)._settings


def register_agent(settings: Any) -> Any:
    return Kyvvu(settings=settings, framework="decorator").register_agent(name="Factory test")


class TestIntegration(IntegrationTests):
    package = Path(__file__).resolve().parents[1]
    conformance = staticmethod(host_conformance.decorator)
    replay = staticmethod(reference.decorator)
    config = staticmethod(config)
    register = staticmethod(register_agent)


def test_default_template_covers_every_declared_action() -> None:
    from kyvvu_engine.schemas import VALID_COMBINATIONS
    from kyvvu_templates import BehaviorTemplate

    template = BehaviorTemplate.from_path(TestIntegration.package / "kyvvu/templates/decorator.template.yaml")
    for kind, verb in VALID_COMBINATIONS:
        fields = template.match({"kind": kind.value, "verb": verb.value if verb else None, "name": "operation"})
        assert fields is not None, (kind, verb)
