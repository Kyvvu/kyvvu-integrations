# Changelog

## [2.0.0] - Unreleased

- Preserve checkpointed approval answers across node replay and fresh handler instances; bind each answer to its next captured call.

- Add integration metadata, the standard documentation and skill placeholders, and an offline example using the packaged manifest.

- LangGraph is its own package, with its handler, behavior template and example manifest.
- **Breaking:** install `kyvvu-langgraph` and use `from kyvvu_langgraph import KyvvuLangGraphHandler`.
  The handler is no longer exported by `kyvvu_langchain`.
- Add an offline graph example that allows a read and blocks a write before execution.
