"""Allow a declared read, then block an undeclared tool before its body runs."""
from importlib.resources import files

from kyvvu import Kyvvu, KyvvuBlockedError


def run() -> list[str]:
    executed: list[str] = []
    client = Kyvvu(
        api_key="", agent_id="offline-decorator", log_location="none",
        policy_file=str(files("kyvvu") / "manifests/example.yaml"),
        declared_tools=["read_record"],
    )

    @client.step(kind="step.resource", verb="GET")
    def read_record() -> str:
        executed.append("read_record")
        return "local record"

    @client.step(kind="step.resource", verb="GET")
    def read_payroll() -> str:
        executed.append("read_payroll")
        return "payroll"

    try:
        client.start_task()
        read_record()
        try:
            read_payroll()
        except KyvvuBlockedError as exc:
            client.error_task(error=exc)
            print("ALLOWED: read_record")
            print("BLOCKED: read_payroll (body did not run)")
        else:
            raise AssertionError("the example manifest must block the undeclared tool")
        if executed != ["read_record"]:
            raise AssertionError(f"unexpected tool execution: {executed}")
    finally:
        client.runner.stop()
    return executed


if __name__ == "__main__":
    run()
