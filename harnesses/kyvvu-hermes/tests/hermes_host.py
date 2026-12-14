"""Drive a real Hermes Agent from the tests. Runs under Hermes' own interpreter.

Reads one JSON command per line and answers with one JSON line. Tool calls go
through ``model_tools.handle_function_call``, Hermes' own dispatcher, with the
plugins of the Hermes home loaded by Hermes' plugin manager.
"""
import json
import sys
import threading


def main() -> None:
    from hermes_cli import plugins
    import model_tools
    from tools import terminal_tool

    plugins.discover_plugins()
    manager = plugins.get_plugin_manager()
    loaded = sorted(name for name, plugin in manager._plugins.items() if plugin.enabled)
    print(json.dumps({"ready": True, "plugins": loaded}), flush=True)

    def call(spec: dict, prompts: list) -> str:
        if "answer" in spec:
            def approval(command, description, **kwargs):
                prompts.append(description)
                return spec["answer"]
            terminal_tool.set_approval_callback(approval)
        return model_tools.handle_function_call(
            spec["tool"], spec["args"], task_id=spec.get("task", "host-task"), tool_call_id=spec.get("call"),
            session_id=spec.get("session", "host-session"), turn_id=spec.get("turn", "turn-1"),
            api_request_id=spec.get("request", "request-1"),
        )

    background: list = []
    for line in sys.stdin:
        command = json.loads(line)
        prompts: list = []
        if command["op"] == "call":
            answer = {"result": call(command, prompts), "prompts": prompts}
        elif command["op"] == "parallel":
            results: dict = {}

            def run(index: int, spec: dict) -> None:
                results[index] = call(spec, prompts)

            threads = [threading.Thread(target=run, args=item) for item in enumerate(command["calls"])]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            answer = {"results": [results[index] for index in range(len(threads))], "prompts": prompts}
        elif command["op"] == "start":
            thread = threading.Thread(target=call, args=(command, prompts))
            thread.start()
            background.append(thread)
            answer = {"started": True}
        elif command["op"] == "join":
            for thread in background:
                thread.join()
            background.clear()
            answer = {"joined": True}
        elif command["op"] == "hook":
            plugins.invoke_hook(command["name"], **command["kwargs"])
            answer = {"ok": True}
        else:
            answer = {"error": "unknown op"}
        print(json.dumps(answer), flush=True)


if __name__ == "__main__":
    main()
