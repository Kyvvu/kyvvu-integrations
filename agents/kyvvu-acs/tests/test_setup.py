"""Standalone setup accepts a key without the host CLI."""
from typer.testing import CliRunner

from kyvvu_acs.cli import app


def test_setup_saves_argument_for_serve(tmp_path, monkeypatch):
    monkeypatch.setattr("kyvvu_acs.settings.CONFIG_FILE", tmp_path / "config.json", raising=False)
    result = CliRunner().invoke(app, ["setup", "--api-key", "test-agent-key", "--api-url", "https://test"])
    assert result.exit_code == 0, result.output
    from kyvvu_acs.settings import Settings
    settings = Settings.from_env()
    assert settings.api_key == "test-agent-key" and settings.api_url == "https://test"
    assert "test-agent-key" not in result.output
    assert (tmp_path / "config.json").stat().st_mode & 0o777 == 0o600


def test_setup_uses_environment(tmp_path, monkeypatch):
    monkeypatch.setattr("kyvvu_acs.settings.CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setenv("KV_API_KEY", "env-agent-key")
    result = CliRunner().invoke(app, ["setup"])
    assert result.exit_code == 0, result.output
    assert "env-agent-key" not in result.output
    assert "env-agent-key" in (tmp_path / "config.json").read_text()


def test_setup_prompts_standalone(tmp_path, monkeypatch):
    monkeypatch.setattr("kyvvu_acs.settings.CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.delenv("KV_API_KEY", raising=False)
    result = CliRunner().invoke(app, ["setup"], input="pasted-agent-key\n")
    assert result.exit_code == 0, result.output
    assert "kyvvu connect" in result.output and "pasted-agent-key" not in result.output
    assert "pasted-agent-key" in (tmp_path / "config.json").read_text()


def test_host_setup_uses_provider_and_selected_platform(tmp_path, monkeypatch):
    import typer
    from unittest.mock import Mock
    monkeypatch.setattr("kyvvu_acs.settings.CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.delenv("KV_API_KEY", raising=False)
    monkeypatch.delenv("KV_API_URL", raising=False)
    host = typer.Typer()
    provider = Mock(return_value="provided-agent-key")
    @host.callback()
    def root(ctx: typer.Context):
        ctx.meta["kyvvu.connect"] = provider
        ctx.meta["kyvvu.api_url"] = lambda: "https://other.example.test"
    host.add_typer(app, name="acs")
    result = CliRunner().invoke(host, ["acs", "setup"])
    assert result.exit_code == 0, result.output
    from kyvvu_acs.settings import Settings
    provider.assert_called_once_with(api_url="https://other.example.test", agent_key=Settings.from_env().agent_key)
    from kyvvu_acs.settings import Settings
    assert Settings.from_env().api_url == "https://other.example.test"


def test_setup_binds_and_persists_agent_identity(tmp_path, monkeypatch):
    from unittest.mock import Mock
    import typer
    from kyvvu_acs.settings import Settings
    monkeypatch.setattr("kyvvu_acs.settings.CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setenv("KV_AGENT_KEY", "my-guardian")
    monkeypatch.delenv("KV_API_KEY", raising=False)
    host = typer.Typer()
    provider = Mock(return_value="provided-agent-key")
    @host.callback()
    def root(ctx: typer.Context):
        ctx.meta["kyvvu.connect"] = provider
    host.add_typer(app, name="acs")
    result = CliRunner().invoke(host, ["acs", "setup"])
    assert result.exit_code == 0, result.output
    assert provider.call_args.kwargs["agent_key"] == "my-guardian"
    monkeypatch.delenv("KV_AGENT_KEY")
    assert Settings.from_env().agent_key == "my-guardian"
