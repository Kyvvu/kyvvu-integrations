# kyvvu-langgraph

<!-- BEGIN GENERATED STATUS -->
Status: **contributed** ([suite results](../../STATUS.md)).
<!-- END GENERATED STATUS -->

The offline example in `examples/` runs with the packaged manifest and
shows an allowed step and a blocked step. `integration.yaml` declares supported
versions. `docs/index.md` documents the integration and its generated event
coverage; `events/` holds the test evidence. `skill/` reserves the coding-agent skill.


Govern LangGraph tool and model calls with Kyvvu. The handler extends
`KyvvuLangChainHandler` with node metadata, checkpointer thread identifiers and
`GraphInterrupt` recording as `step.gate`.

```sh
pip install kyvvu-langgraph
```

```python
from kyvvu_langgraph import KyvvuLangGraphHandler

# kv is a configured Kyvvu client; app is a compiled LangGraph graph.
handler = KyvvuLangGraphHandler(kv)
# app.invoke(input_data, config={"callbacks": [handler]})
```

From a checkout, run the offline example without an account or model key:

```sh
uv run --all-extras --directory frameworks/kyvvu-langgraph python examples/offline.py
```

It loads the manifest bundled in the wheel, allows `read_record`, and blocks
`write_record` before its body runs. Install `kyvvu-langgraph` to run a copied
`examples/offline.py` outside this repository.

A block raises `KyvvuBlockedError`; warnings continue with a Python warning.
An interrupt records a denied gate and closes the root task normally. Resuming
creates a new task, related by `properties.langgraph.thread_id`.

Releases use `LANGGRAPH_VERSION` in `VERSIONS` and `langgraph-v*` tags.
See the [integration guide](https://docs.kyvvu.com/integrations/langgraph/) and
[changelog](https://docs.kyvvu.com/reference/changelog/).


For checkpointed human approval, call `handler.approval("Perform this operation?")`
inside an agent node before its protected operation. The host interrupts first;
resume with `Command(resume=True)` or `Command(resume=False)` from
`langgraph.types`. Only that boolean answer records a completed human gate.
Other answers are refused. A denied gate cannot satisfy a policy that requires
approval, so the protected tool raises before its body runs.
