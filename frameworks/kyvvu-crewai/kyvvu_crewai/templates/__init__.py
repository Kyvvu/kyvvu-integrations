"""Packaged CrewAI behavior template."""

from importlib import resources

_crewai_template = resources.files(__package__) / "crewai.template.yaml"
