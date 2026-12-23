"""One middleware on a real agent, no model or network: block an email by its recipient."""
from typing import Any

from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_langchain.middleware import KyvvuMiddleware

ONLY_OUR_DOMAIN = {
    "name": "Email only our own domain",
    "rule_type": "not",
    "params": {"condition": {"rule_type": "all_of", "params": {"conditions": [
        {"rule_type": "field_matches_regex", "params": {"field": "step_name", "pattern": "^send_email$"}},
        {"rule_type": "not", "params": {"condition": {
            "rule_type": "field_matches_regex",
            "params": {"field": "input.recipient", "pattern": "@example\\.com$"},
        }}},
    ]}}},
    "severity": "critical",
    "enforcement_point": "step_execution",
}


class ScriptedModel(GenericFakeChatModel):
    """Replays scripted messages; stands in for a real chat model."""

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedModel":
        return self


def run() -> list[str]:
    sent: list[str] = []

    @tool
    def send_email(recipient: str) -> str:
        """Send an email."""
        sent.append(recipient)
        return "sent"

    model = ScriptedModel(messages=iter([
        AIMessage("", tool_calls=[{"name": "send_email", "args": {"recipient": recipient}, "id": recipient}])
        for recipient in ("orders@example.com", "someone@elsewhere.test")
    ]))
    client = Kyvvu(agent_id="offline-middleware", policies=[ONLY_OUR_DOMAIN], log_location="none")
    agent = create_agent(model, [send_email], middleware=[KyvvuMiddleware(client)])

    try:
        try:
            agent.invoke({"messages": [("user", "Email both addresses.")]})
        except KyvvuBlockedError as exc:
            print("ALLOWED: send_email to orders@example.com")
            print(f"BLOCKED: {exc.step_name} to someone@elsewhere.test (body did not run)")
        else:
            raise AssertionError("the policy must block the second email")
        if sent != ["orders@example.com"]:
            raise AssertionError(f"unexpected tool execution: {sent}")
    finally:
        client.runner.stop()
    return sent


if __name__ == "__main__":
    run()
