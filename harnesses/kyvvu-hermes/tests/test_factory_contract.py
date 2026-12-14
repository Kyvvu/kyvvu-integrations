"""Run the shared factory contract against this integration."""
from pathlib import Path

from kyvvu_integration_tests.suite import IntegrationTests

from kyvvu_hermes.agent import register_agent
from kyvvu_hermes.config import Config
from tests.hermes_conformance import conformance
from tests.support import replay


class TestIntegration(IntegrationTests):
    package = Path(__file__).resolve().parents[1]
    conformance = staticmethod(conformance)
    replay = staticmethod(replay)
    config = staticmethod(Config)
    register = staticmethod(register_agent)
