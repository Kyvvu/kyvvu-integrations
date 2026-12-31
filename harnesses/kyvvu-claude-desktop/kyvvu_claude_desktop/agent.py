"""Register the Claude app as an agent on the Kyvvu platform."""
from __future__ import annotations

from kyvvu_engine import AgentProfile, KyvvuSettings, PlatformClient, register_client

from kyvvu_claude_desktop.__version__ import __version__
from kyvvu_claude_desktop.config import Config
from kyvvu_claude_desktop.mapper import template_tool_names


class RegistrationError(Exception):
    """The platform refused or could not complete the registration."""


def register_agent(config: Config) -> str:
    """Register through the engine's platform client and return the agent id.

    Registration assigns no manifest; manifests are assigned on the platform.
    """
    register_client("kyvvu-claude-desktop", __version__)
    profile = AgentProfile(
        name="Claude app",
        purpose="General-purpose assistant in the Claude app on desktop, web and phone",
        declared_tools=template_tool_names(config.template_file or None),
        metadata={"integration": "claude-desktop"},
        store_metadata=True,
    )
    client = PlatformClient(KyvvuSettings(
        api_url=config.api_url, api_key=config.api_key, agent_key=config.agent_key,
        environment=config.environment,
    ))
    try:
        agent_id = client.register_agent(profile).agent_id
    except (PlatformClient.APIError, ValueError) as exc:
        raise RegistrationError(str(exc)) from exc
    if not isinstance(agent_id, str) or not agent_id:
        raise RegistrationError("the platform returned no agent_id")
    return agent_id
