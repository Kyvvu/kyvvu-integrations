"""Bundled LangChain behavior templates."""

from importlib import resources

_langchain_template = resources.files(__package__) / "langchain.template.yaml"
