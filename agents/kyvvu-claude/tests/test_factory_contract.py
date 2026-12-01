"""Run the installable factory contract against this integration."""
from pathlib import Path

from kyvvu_integration_tests.suite import IntegrationTests
from kyvvu_integration_tests import reference
from kyvvu_claude.config import Config
from kyvvu_claude.agent import register_agent


class TestIntegration(IntegrationTests):
    package = Path(__file__).resolve().parents[1]
    replay = staticmethod(reference.claude)
    config = staticmethod(Config)
    register = staticmethod(register_agent)
