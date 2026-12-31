"""Run the shared factory contract against this integration."""
from pathlib import Path
from typing import Any

import pytest
from kyvvu_integration_tests.suite import IntegrationTests

from kyvvu_claude_desktop.agent import register_agent
from kyvvu_claude_desktop.config import Config
from tests.support import replay


class TestIntegration(IntegrationTests):
    package = Path(__file__).resolve().parents[1]
    replay = staticmethod(replay)
    config = staticmethod(Config)
    register = staticmethod(register_agent)

    @pytest.mark.skip(reason="this version logs and does not block, so the example has no blocked step")
    def test_step_6_example_runs_offline(self, *args: Any) -> None: ...
