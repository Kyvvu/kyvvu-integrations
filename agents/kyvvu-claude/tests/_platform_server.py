"""Local platform endpoint for Claude integration tests."""

from __future__ import annotations

import http.server
import json
import threading
from typing import Any


class PlatformServer:
    """Serve replaceable replies and retain requests from the code under test."""

    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []
        self.post_authorizations: list[str | None] = []
        self.post_headers: list[dict[str, str | None]] = []
        self.gets: list[dict[str, str | None]] = []
        self.registration_replies: list[tuple[int, dict[str, Any]]] = [
            (201, {"agent_id": "agent_3f9c2a7b1d4e6f80"})
        ]
        self.policy_replies: list[tuple[int, object, dict[str, str]]] = [
            (200, [], {})
        ]
        platform = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - http.server handler API
                length = int(self.headers.get("Content-Length", "0"))
                platform.posts.append(json.loads(self.rfile.read(length)))
                platform.post_authorizations.append(self.headers.get("Authorization"))
                platform.post_headers.append({
                    "client": self.headers.get("X-Kyvvu-Client"),
                    "policy_schema": self.headers.get("X-Kyvvu-Policy-Schema"),
                    "engine_version": self.headers.get("X-Kyvvu-Engine-Version"),
                })
                index = min(len(platform.posts) - 1, len(platform.registration_replies) - 1)
                status, body = platform.registration_replies[index]
                self._reply(status, body)

            def do_GET(self) -> None:  # noqa: N802 - http.server handler API
                if self.path == "/ping":
                    self._reply(200, {"status": "ok"})
                    return
                platform.gets.append({
                    "path": self.path,
                    "if_none_match": self.headers.get("If-None-Match"),
                    "authorization": self.headers.get("Authorization"),
                    "client": self.headers.get("X-Kyvvu-Client"),
                })
                index = min(len(platform.gets) - 1, len(platform.policy_replies) - 1)
                status, body, headers = platform.policy_replies[index]
                self._reply(status, body, headers)

            def _reply(
                self, status: int, body: object, headers: dict[str, str] | None = None
            ) -> None:
                data = b"" if body is None else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
