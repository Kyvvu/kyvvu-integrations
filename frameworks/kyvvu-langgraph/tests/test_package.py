"""The dedicated integration is importable and owns its installed resources."""
from importlib import resources


def test_langgraph_has_its_own_handler_and_template():
    from kyvvu_langchain import KyvvuLangChainHandler
    from kyvvu_langgraph import KyvvuLangGraphHandler

    assert issubclass(KyvvuLangGraphHandler, KyvvuLangChainHandler)
    assert KyvvuLangGraphHandler.__module__ == "kyvvu_langgraph.langgraph"
    assert KyvvuLangGraphHandler.template_package == "kyvvu_langgraph.templates"
    assert (resources.files("kyvvu_langgraph.templates") / "langgraph.template.yaml").is_file()
    assert (resources.files("kyvvu_langgraph") / "manifests/example.yaml").is_file()


def test_offline_example_blocks_before_the_tool_runs(monkeypatch, tmp_path):
    import runpy
    import socket
    from pathlib import Path

    def refuse_network(*args, **kwargs):
        raise AssertionError("offline example attempted network access")

    monkeypatch.setattr(socket.socket, "connect", refuse_network)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse_network)
    monkeypatch.setattr(socket, "create_connection", refuse_network)
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in ("KV_API_KEY", "KV_API_URL", "KV_POLICY_FILE", "KV_TEMPLATE_LOCATION"):
        monkeypatch.delenv(key, raising=False)
    namespace = runpy.run_path(str(Path(__file__).resolve().parents[1] / "examples/offline.py"))
    assert namespace["run"]() == ["read_record"]
