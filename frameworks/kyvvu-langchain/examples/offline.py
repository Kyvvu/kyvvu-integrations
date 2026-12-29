"""Real LangChain tools, no model or network: block deleting without an approval."""
from importlib.resources import files

from langchain_core.tools import tool
from langchain_core.runnables import RunnableConfig, RunnableLambda

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler


def run() -> list[str]:
    executed: list[str] = []

    @tool
    def read_record() -> str:
        """Read a local record."""
        executed.append("read_record")
        return "local record"

    @tool
    def delete_record() -> str:
        """Delete a local record."""
        executed.append("delete_record")
        return "deleted"

    client = Kyvvu(
        api_key="", agent_id="offline-langchain", log_location="none",
        policy_file=str(files("kyvvu_langchain") / "manifests/example.yaml"),
    )
    handler = KyvvuLangChainHandler(client)
    def workflow(value: None, config: RunnableConfig) -> str:
        read_record.invoke({}, config=config)
        return delete_record.invoke({}, config=config)

    try:
        try:
            RunnableLambda(workflow).invoke(None, config={"callbacks": [handler]})
        except KyvvuBlockedError:
            print("ALLOWED: read_record")
            print("BLOCKED: delete_record (body did not run)")
        else:
            raise AssertionError("the example manifest must block deleting without an approval")
        if executed != ["read_record"]:
            raise AssertionError(f"unexpected tool execution: {executed}")
    finally:
        client.runner.stop()
    return executed


if __name__ == "__main__":
    run()
