"""Bundled behavior template."""
from importlib.resources import files

template = files(__package__) / "hermes.template.yaml"
