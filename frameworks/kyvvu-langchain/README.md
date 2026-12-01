# kyvvu-langchain

The offline example in `examples/` runs with the packaged manifest and
shows an allowed step and a blocked step. `integration.yaml` declares supported
versions. `docs/index.md` documents the integration and its generated event
coverage; `events/` holds the test evidence. `skill/` reserves the coding-agent skill.


LangChain callback handler for Kyvvu.

Releases use `LANGCHAIN_VERSION` in the repository's `VERSIONS` file and
`langchain-v*` tags. Changes are recorded in [CHANGELOG.md](https://docs.kyvvu.com/reference/changelog).

```sh
pip install kyvvu-langchain
```

```python
from kyvvu import Kyvvu
from kyvvu_langchain import KyvvuLangChainHandler

kv = Kyvvu(api_url="https://platform.kyvvu.com", api_key="...", agent_key="bot")
handler = KyvvuLangChainHandler(kv)
# Pass handler through config={"callbacks": [handler]} when invoking a chain.
```

For LangGraph, install [kyvvu-langgraph](https://docs.kyvvu.com/integrations/langgraph/)
and use `from kyvvu_langgraph import KyvvuLangGraphHandler`.
