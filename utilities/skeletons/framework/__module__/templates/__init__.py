"""Bundled behaviour template."""
from importlib.resources import files

template = files(__package__) / "__name__.template.yaml"
