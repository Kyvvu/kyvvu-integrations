"""Register this Hermes install as an agent on the Kyvvu platform."""
from __future__ import annotations

import getpass
import platform

from kyvvu_engine import AgentProfile, KyvvuSettings, PlatformClient, register_client

from kyvvu_hermes.__version__ import __version__
from kyvvu_hermes.config import Config
from kyvvu_hermes.mapper import template_tool_names


class RegistrationError(Exception):
    """The platform refused or could not complete the registration."""


def register_agent(config: Config) -> str:
    """Register through the engine's platform client and return the agent id.

    Registration assigns no manifest; manifests are assigned on the platform.
    """
    register_client("kyvvu-hermes", __version__)
    hostname = platform.node().split(".")[0]
    profile = AgentProfile(
        name=f"Hermes Agent ({hostname})",
        purpose="General-purpose assistant running in Hermes Agent",
        declared_tools=template_tool_names(config.template_file or None),
        metadata={"integration": "hermes", "hostname": hostname, "username": getpass.getuser()},
        store_metadata=True,
    )
    client = PlatformClient(KyvvuSettings(
        api_url=config.api_url, api_key=config.api_key, agent_key=config.agent_key,
        environment=config.environment,
    ))
    try:
        registration = client.register_agent(profile)
    except (PlatformClient.APIError, ValueError) as exc:
        raise RegistrationError(str(exc)) from exc
    agent_id = registration.agent_id
    if not isinstance(agent_id, str) or not agent_id:
        raise RegistrationError("the platform returned no agent_id")
    return agent_id
