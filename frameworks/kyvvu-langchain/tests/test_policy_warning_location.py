"""A policy warning raised through the handler names the caller's line (#800).

The engine skips its own frames and the frameworks' when it picks the line a
``UserWarning`` names, but ``kyvvu_langchain`` is not a submodule of ``kyvvu``,
so the warning named ``kyvvu_langchain/langchain.py`` instead of the
``invoke()`` that started the run.
"""

from __future__ import annotations

import warnings

from langchain_core.runnables import RunnableLambda

from kyvvu import Kyvvu
from importlib.resources import files
from kyvvu_engine import load_manifest_policies
from kyvvu_langchain import KyvvuLangChainHandler


def test_the_baseline_warning_on_agent_response_names_the_invoke_line() -> None:
    kv = Kyvvu(
        agent_id="warning-location-agent",
        policies=load_manifest_policies(str(files("kyvvu_langchain") / "manifests" / "example.yaml")),
        log_location="none",
    )
    handler = KyvvuLangChainHandler(kv)
    chain = RunnableLambda(lambda text: f"answer to {text}")
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            chain.invoke("a question", config={"callbacks": [handler]})
    finally:
        kv.runner.stop()

    [warning] = [w for w in caught if "Policy warning on 'agent_response'" in str(w.message)]
    assert warning.filename == __file__, warning.filename
