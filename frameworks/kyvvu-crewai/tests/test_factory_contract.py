"""Run the installable factory contract against this integration."""
from pathlib import Path
from collections.abc import Iterator

import pytest

from kyvvu_integration_tests.suite import IntegrationTests
from kyvvu_integration_tests import reference, host_conformance
from typing import Any
from kyvvu import Kyvvu


def config(**kwargs: Any) -> Any:
    return Kyvvu(**kwargs)._settings


def register_agent(settings: Any) -> Any:
    return Kyvvu(settings=settings, framework="crewai").register_agent(name="Factory test")


class TestIntegration(IntegrationTests):
    package = Path(__file__).resolve().parents[1]
    conformance = staticmethod(host_conformance.crewai)
    replay = staticmethod(reference.crewai)
    config = staticmethod(config)
    register = staticmethod(register_agent)

    @pytest.fixture(autouse=True)
    def isolate_crewai_registrations(self) -> Iterator[None]:
        with reference.crewai_registrations():
            yield
