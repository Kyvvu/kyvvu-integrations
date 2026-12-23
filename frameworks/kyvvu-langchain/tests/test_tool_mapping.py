"""What the example manifest does with LangChain's tools."""
from __future__ import annotations

from contextlib import nullcontext
from importlib.resources import files
from uuid import uuid4

import pytest
from langchain_core.callbacks import CallbackManager
from langchain_core.tools import StructuredTool

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler

EXAMPLE = files("kyvvu_langchain") / "manifests" / "example.yaml"


@pytest.mark.parametrize(("name", "arguments", "policy"), [
    ("lookup_customer", {"id": "1"}, None),
    ("delete_customer", {"id": "1"}, "Destructive resource operations"),
])
def test_the_example_manifest_blocks_before_the_body_runs(name, arguments, policy):
    ran: list[dict[str, str]] = []
    governed = StructuredTool(
        name=name, description="Run.", func=lambda **values: ran.append(values),
        args_schema={"type": "object", "properties": {key: {"type": "string"} for key in arguments}},
    )
    kv = Kyvvu(api_key="", agent_id="mapping", log_location="none", declared_tools=[name], policy_file=str(EXAMPLE))
    handler, root = KyvvuLangChainHandler(kv), uuid4()
    try:
        handler.on_chain_start({}, {}, run_id=root)
        with nullcontext() if policy is None else pytest.raises(KyvvuBlockedError, match=policy):
            governed.invoke(arguments, {"callbacks": CallbackManager([handler], parent_run_id=root)})
    finally:
        kv.runner.stop()
    assert ran == ([arguments] if policy is None else [])
