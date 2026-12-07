"""Run the installable factory contract against this integration."""
from pathlib import Path

from kyvvu_integration_tests.suite import IntegrationTests
from kyvvu_integration_tests import reference, host_conformance
from kyvvu_acs.settings import Settings
from kyvvu_acs.cli import _self_register as register_agent


class TestIntegration(IntegrationTests):
    package = Path(__file__).resolve().parents[1]
    conformance = staticmethod(host_conformance.acs)
    replay = staticmethod(reference.acs)
    config = staticmethod(Settings)
    register = staticmethod(register_agent)
