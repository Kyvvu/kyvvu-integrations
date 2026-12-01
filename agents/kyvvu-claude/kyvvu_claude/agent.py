"""Agent registration with the Kyvvu platform client."""

from __future__ import annotations

import getpass
import platform
from pathlib import Path

import yaml
from kyvvu_engine import AgentProfile, KyvvuClientUpgradeRequired, KyvvuConfigError, KyvvuSettings, PlatformClient

from kyvvu_claude import config as config_mod
from kyvvu_claude import policy_cache
from kyvvu_claude.config import Config
from kyvvu_claude.mapper import template_tool_names

#: The tools the built-in template declares: what an install with no
#: ``template_file`` declares.
DECLARED_TOOLS: list[str] = template_tool_names(None)


def declared_tools(config: Config) -> list[str]:
    """Return the tools *config*'s install declares: its template's literal names.

    Registration, local policy evaluation and the step allowlist share these,
    so a configured ``template_file`` that declares extra literal tool names
    reaches the allowlist. Resolved per call, as the configuration is: the
    serve process outlives any one configuration, and resolving it at import
    stopped the runner from starting at all when the configuration or the
    template could not be read.

    Args:
        config: The configuration in effect.

    Returns:
        The declared tool names.

    Raises:
        ConfigLoadError: The configured ``template_file`` cannot be loaded. A
            template that cannot be read is a configuration that cannot be
            read, refused like a corrupt ``config.json``.
    """
    template_file = config.template_file.strip()
    if not template_file:
        return list(DECLARED_TOOLS)
    try:
        return template_tool_names(template_file)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise config_mod.ConfigLoadError(f"cannot load template_file {template_file}: {exc}") from exc


class RegistrationError(Exception):
    """Raised when agent registration fails, retaining an HTTP refusal status."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def platform_client(config: Config, config_dir: Path | None = None) -> PlatformClient:
    """Build the shared client for Claude's registration and policy fetches."""
    from kyvvu_claude import __version__
    from kyvvu_engine import register_client

    register_client("kyvvu-claude", __version__)
    return PlatformClient(KyvvuSettings(
        api_url=config.api_url,
        api_key=config.api_key,
        agent_key=config.agent_key,
        environment=config.environment,
        policy_cache_path=str(policy_cache.cache_path(config_dir)),
    ))


def register_agent(config: Config, config_dir: Path | None = None) -> str:
    """Register this Claude Code instance and return its platform agent ID."""
    hostname = platform.node().split(".")[0]
    profile = AgentProfile(
        name=f"Claude Code ({hostname})",
        purpose="AI-assisted software development via Claude Code",
        owner_id=config.owner_id or None,
        declared_tools=declared_tools(config),
        metadata={
            "integration": "kyvvu-claude",
            "hostname": hostname,
            "username": getpass.getuser(),
        },
        store_metadata=True,
    )
    try:
        registration = platform_client(config, config_dir).register_agent(
            profile, risk_classification=config.risk_classification,
        )
    except (PlatformClient.APIError, KyvvuClientUpgradeRequired, KyvvuConfigError) as exc:
        raise RegistrationError(str(exc), getattr(exc, "status_code", None)) from exc
    agent_id = registration.agent_id
    if not isinstance(agent_id, str) or not agent_id:
        raise RegistrationError("Platform registration did not return an agent_id")
    return agent_id


def registered_owner_id(config: Config, config_dir: Path | None = None) -> str | None:
    """Return the configured owner or the owner in this client's registration."""
    if config.owner_id:
        return config.owner_id
    if not config.api_key:
        return None
    response = platform_client(config, config_dir).cached_registration_response()
    if response is None or (config.agent_id and response.get("agent_id") != config.agent_id):
        return None
    owner = response.get("owner_id")
    if isinstance(owner, str) and owner:
        return owner
    return None
