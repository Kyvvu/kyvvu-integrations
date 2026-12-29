"""Allow a read, then block deleting without an approval, before its body runs."""
from importlib.resources import files

from kyvvu import Kyvvu, KyvvuBlockedError


def run() -> list[str]:
    executed: list[str] = []
    client = Kyvvu(
        api_key="", agent_id="offline-decorator", log_location="none",
        policy_file=str(files("kyvvu") / "manifests/example.yaml"),
    )

    @client.step(kind="step.resource", verb="GET")
    def read_record() -> str:
        executed.append("read_record")
        return "local record"

    @client.step(kind="step.resource", verb="DELETE")
    def delete_record() -> str:
        executed.append("delete_record")
        return "deleted"

    try:
        client.start_task()
        read_record()
        try:
            delete_record()
        except KyvvuBlockedError as exc:
            client.error_task(error=exc)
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
