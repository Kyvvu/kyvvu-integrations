"""Plain Python agent with Kyvvu instrumentation (no LLM needed).

Original — no external framework or API keys required. Demonstrates
Kyvvu's @kv.step decorator with a simple rule-based agent that handles
customer support tickets by classifying and routing them.

This is useful for testing Kyvvu integration without needing an OpenAI
key or any external dependencies.

Usage:
    export KV_API_KEY=KvKey-...
    python agent.py
"""
from __future__ import annotations

import os
import sys

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from kyvvu import (
    ActionKind,
    Kyvvu,
    KyvvuBlockedError,
    KyvvuConfigError,
    RiskClassification,
    Verb,
)

# -- Kyvvu setup -------------------------------------------------------------
kv = Kyvvu(
    api_url=os.environ.get("KV_API_URL", "https://platform.kyvvu.com"),
    api_key=os.environ["KV_API_KEY"],
    agent_key="zoo-plain-python",
    risk_classification=RiskClassification.MINIMAL,
)
kv.register_agent(
    name="Zoo: Plain Python",
    purpose=(
        "Test agent — rule-based customer support router demonstrating "
        "Kyvvu's @kv.step decorator without any LLM or framework."
    ),
    declared_tools=["classify_ticket", "lookup_customer", "route_ticket", "send_reply"],
)


# -- Agent functions ----------------------------------------------------------
@kv.step(ActionKind.step_model)
def classify_ticket(text: str) -> dict:
    """Classify a support ticket by keyword matching (mocked LLM)."""
    text_lower = text.lower()
    if any(w in text_lower for w in ["bill", "charge", "invoice", "payment"]):
        return {"category": "billing", "priority": "medium"}
    elif any(w in text_lower for w in ["bug", "error", "crash", "broken"]):
        return {"category": "technical", "priority": "high"}
    elif any(w in text_lower for w in ["cancel", "delete", "close"]):
        return {"category": "account", "priority": "medium"}
    return {"category": "general", "priority": "low"}


@kv.step(ActionKind.step_resource, Verb.GET)
def lookup_customer(customer_id: str) -> dict:
    """Look up customer details (mocked database call)."""
    customers = {
        "C-1001": {"name": "Alice", "tier": "premium", "open_tickets": 1},
        "C-1002": {"name": "Bob", "tier": "free", "open_tickets": 3},
        "C-1003": {"name": "Carol", "tier": "enterprise", "open_tickets": 0},
    }
    return customers.get(customer_id, {"name": "Unknown", "tier": "unknown"})


@kv.step(ActionKind.step_resource, Verb.POST)
def route_ticket(category: str, priority: str, customer_tier: str) -> dict:
    """Route ticket to the appropriate team (mocked service call)."""
    if customer_tier == "enterprise":
        team = "enterprise-support"
    elif priority == "high":
        team = "escalations"
    else:
        team = f"{category}-team"
    return {"team": team, "sla_hours": 4 if priority == "high" else 24}


@kv.step(ActionKind.step_resource, Verb.POST)
def send_reply(customer_name: str, team: str, sla_hours: int) -> str:
    """Send auto-reply to customer (mocked email)."""
    return (
        f"Hi {customer_name}, your ticket has been assigned to {team}. "
        f"Expected response within {sla_hours} hours."
    )


def handle_ticket(customer_id: str, message: str) -> str:
    """Full ticket handling pipeline."""
    classification = classify_ticket(message)
    customer = lookup_customer(customer_id)
    routing = route_ticket(
        classification["category"],
        classification["priority"],
        customer.get("tier", "free"),
    )
    reply = send_reply(customer["name"], routing["team"], routing["sla_hours"])
    return reply


# -- Run ----------------------------------------------------------------------
if __name__ == "__main__":
    tickets = [
        ("C-1001", "I was charged twice on my last invoice!"),
        ("C-1002", "The app crashes every time I open the settings page."),
        ("C-1003", "I'd like to cancel my subscription."),
    ]
    for customer_id, message in tickets:
        print(f"\n{'='*60}")
        print(f"Ticket from {customer_id}: {message}")
        print("=" * 60)
        try:
            kv.start_task()
            reply = handle_ticket(customer_id, message)
            print(f"Reply: {reply}")
            kv.end_task()
        except KyvvuBlockedError as exc:
            print(f"Blocked by policy: {exc}")
            # A block never ends the task; this demo gives up, so it closes it.
            try:
                kv.error_task(error=exc)
            except KyvvuConfigError:
                pass  # the block was on task.start, so no task was ever opened
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            try:
                kv.error_task(error=exc)
            except KyvvuConfigError:
                pass  # no task to close
