"""Bundled behaviour template."""
from importlib.resources import files

template = files(__package__) / "pydantic-ai.template.yaml"
