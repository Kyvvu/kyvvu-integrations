"""Bundled behavior template."""
from importlib.resources import files

template = files(__package__) / "claude-desktop.template.yaml"
