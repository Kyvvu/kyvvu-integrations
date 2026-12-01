"""Pin the shell contract independently of sibling packages."""
import pytest
from kyvvu_claude import exit_codes


def test_exit_codes():
    assert {name: value for name, value in vars(exit_codes).items() if name.isupper()} == {
        "SUCCESS": 0, "ERROR": 1, "USAGE": 2, "BLOCKED": 3, "APPROVAL_REQUIRED": 4, "AUTH_REQUIRED": 5,
    }


@pytest.mark.parametrize("status,expected", [(401, 5), (403, 5), (500, 1), (None, 1)])
def test_setup_registration_failure(monkeypatch, status, expected):
    from unittest.mock import Mock
    from typer.testing import CliRunner
    from kyvvu_engine import PlatformClient
    from kyvvu_claude import config
    from kyvvu_claude.cli import app

    monkeypatch.setattr(config, "load", lambda: config.Config())
    client = Mock()
    client.register_agent.side_effect = PlatformClient.APIError("registration refused", status_code=status)
    monkeypatch.setattr("kyvvu_claude.agent.platform_client", lambda *args: client)
    result = CliRunner().invoke(app, ["setup", "--api-key", "test-key", "--api-url", "https://example.test"])
    assert result.exit_code == expected, result.output
    assert "Registration failed" in result.output
