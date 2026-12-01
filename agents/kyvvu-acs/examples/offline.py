"""Replay ACS hooks through the real wire server and Guardian, without a network."""
from datetime import datetime, timezone
from importlib.resources import files
from tempfile import TemporaryDirectory
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from kyvvu_acs.cli import build_guardian
from kyvvu_acs.settings import Settings


def run() -> list[str]:
    executed: list[str] = []
    session_id = str(uuid4())
    with TemporaryDirectory(prefix="kyvvu-acs-example-") as directory:
        settings = Settings(
            policy_file=str(files("kyvvu_acs") / "manifests/acs-guardian.yaml"),
            allow_unsigned=True, log_root=Path(directory),
        )
        with TestClient(build_guardian(settings)) as client:
            for command in ["ls -la", "rm -rf /"]:
                request = {
                    "jsonrpc": "2.0", "id": str(uuid4()), "method": "steps/toolCallRequest",
                    "params": {
                        "acs_version": "0.1.0", "request_id": str(uuid4()),
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "metadata": {"agent_id": "offline-acs", "session_id": session_id},
                        "payload": {
                            "tool": {"name": "Bash"},
                            "arguments": {"command": {"value": command}},
                        },
                    },
                }
                response = client.post("/acs", json=request)
                response.raise_for_status()
                result = response.json()["result"]
                decision = result["decision"]
                if decision == "allow":
                    executed.append(command)
                    print(f"ALLOWED: {command}")
                elif decision == "deny":
                    if result["reason_codes"] != ["kyvvu_block"]:
                        raise AssertionError(f"expected a policy block: {result}")
                    print(f"BLOCKED: {command} (body did not run)")
                else:
                    raise AssertionError(f"unexpected decision: {decision}")
    if executed != ["ls -la"]:
        raise AssertionError(f"unexpected tool execution: {executed}")
    return executed


if __name__ == "__main__":
    run()
