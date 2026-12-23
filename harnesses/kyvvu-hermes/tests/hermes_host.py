"""Drive a real Hermes Agent from the tests. Runs under Hermes' own interpreter.

Reads one JSON command per line and answers with one JSON line. ``agent`` runs
a conversation through Hermes' agent loop, against a local model endpoint that
plays back a list of tool calls. ``call`` goes through Hermes' tool dispatcher
``handle_function_call``, which serves the calls a script makes from
``execute_code``. Both use the plugins of the Hermes home, loaded by Hermes'
plugin manager.
"""
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PLAN = re.compile(r"PLAN(\[.*\])ENDPLAN", re.DOTALL)


class Model(BaseHTTPRequestHandler):
    """An OpenAI-compatible model that makes the tool calls named in the user message, one per turn."""

    def log_message(self, *args):
        pass

    def _send(self, body, kind="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(json.dumps({"object": "list", "data": [
            {"id": "scripted", "object": "model", "context_length": 200000}]}).encode())

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages, plan, start = request.get("messages", []), [], 0
        for index, message in enumerate(messages):
            content = message.get("content")
            text = content if isinstance(content, str) else "".join(part.get("text", "") for part in content or [])
            found = PLAN.search(text) if message["role"] == "user" else None
            if found:
                plan, start = json.loads(found.group(1)), index
        done = sum(message["role"] == "tool" for message in messages[start:])
        message, finish = {"role": "assistant", "content": "All done."}, "stop"
        if done < len(plan) and request.get("tools"):
            name, args = plan[done]
            message, finish = {"role": "assistant", "content": None, "tool_calls": [{
                "index": 0, "id": f"call_{done}", "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)}}]}, "tool_calls"
        base = {"id": "local", "created": 1, "model": "scripted"}
        usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
        if not request.get("stream"):
            self._send(json.dumps({**base, "object": "chat.completion", "usage": usage, "choices": [
                {"index": 0, "message": message, "finish_reason": finish}]}).encode())
            return
        chunk = {**base, "object": "chat.completion.chunk"}
        chunks = [{**chunk, "choices": [{"index": 0, "delta": message, "finish_reason": None}]},
                  {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]},
                  {**chunk, "choices": [], "usage": usage}]
        body = "".join(f"data: {json.dumps(item)}\n\n" for item in chunks) + "data: [DONE]\n\n"
        self._send(body.encode(), "text/event-stream")


def main() -> None:
    answers, sys.stdout = sys.stdout, sys.stderr  # Hermes prints to stdout while it works
    from hermes_cli import plugins
    from tools import calls, terminal_tool

    plugins.discover_plugins()
    manager = plugins.get_plugin_manager()
    loaded = sorted(name for name, plugin in manager._plugins.items() if plugin.enabled)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(json.dumps({"ready": True, "plugins": loaded}), file=answers, flush=True)

    def answer_with(spec: dict, prompts: list) -> None:
        if "answer" in spec:
            def approval(command, description, **kwargs):
                prompts.append(description)
                return spec["answer"]
            terminal_tool.set_approval_callback(approval)

    def call(spec: dict, prompts: list) -> str:
        answer_with(spec, prompts)
        return calls.handle_function_call(
            spec["tool"], spec["args"], task_id=spec.get("task", "host-task"), tool_call_id=spec.get("call"),
            session_id=spec.get("session", "host-session"), turn_id=spec.get("turn", "turn-1"),
            api_request_id=spec.get("request", "request-1"),
        )

    def agent(spec: dict, prompts: list) -> list:
        from run_agent import AIAgent

        answer_with(spec, prompts)
        runner = AIAgent(
            base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="local", model="scripted",
            session_id=spec.get("session", "host-session"), quiet_mode=True, skip_context_files=True,
            skip_memory=True, platform="cli", enabled_toolsets=spec["toolsets"],
        )
        outcome = runner.run_conversation(f"PLAN{json.dumps(spec['plan'])}ENDPLAN")
        return [message["content"] for message in outcome["messages"] if message["role"] == "tool"]

    background: list = []
    for line in sys.stdin:
        command = json.loads(line)
        prompts: list = []
        if command["op"] == "call":
            answer = {"result": call(command, prompts), "prompts": prompts}
        elif command["op"] == "agent":
            answer = {"results": agent(command, prompts), "prompts": prompts}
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
        print(json.dumps(answer), file=answers, flush=True)


if __name__ == "__main__":
    main()
