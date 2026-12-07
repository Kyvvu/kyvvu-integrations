"""Local-first configuration and explicit platform registration."""
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
from typing import Any

from kyvvu_engine import AgentProfile, KyvvuSettings, PlatformClient


def _agent_key() -> str:
    digest = hashlib.sha256(str(Path.home()).encode()).hexdigest()[:16]
    return os.environ.get('KV_AGENT_KEY') or f'pydantic-ai-{digest}'


@dataclass(frozen=True)
class Config:
    api_key: str | None = field(default_factory=lambda: os.environ.get('KV_API_KEY'))
    api_url: str = 'https://platform.kyvvu.com'
    agent_key: str = field(default_factory=_agent_key)


def register(config: Config) -> Any:
    if not config.api_key:
        raise ValueError('Registration requires an API key; local execution does not.')
    client = PlatformClient(KyvvuSettings(
        api_key=config.api_key, api_url=config.api_url, agent_key=config.agent_key,
    ))
    return client.register_agent(AgentProfile(metadata={'integration': 'pydantic-ai'}))
