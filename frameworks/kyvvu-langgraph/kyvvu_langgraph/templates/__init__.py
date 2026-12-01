"""Bundled LangGraph behavior template."""

from importlib import resources

_langgraph_template = resources.files(__package__) / "langgraph.template.yaml"
