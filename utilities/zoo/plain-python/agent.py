"""Plain Python agent — original example (no Kyvvu, no LLM).

A rule-based customer support ticket router. No external API keys needed.

Usage:
    python agent.py
"""
from __future__ import annotations


def classify_ticket(text: str) -> dict:
    """Classify a support ticket by keyword matching."""
    text_lower = text.lower()
    if any(w in text_lower for w in ["bill", "charge", "invoice", "payment"]):
        return {"category": "billing", "priority": "medium"}
    elif any(w in text_lower for w in ["bug", "error", "crash", "broken"]):
        return {"category": "technical", "priority": "high"}
    elif any(w in text_lower for w in ["cancel", "delete", "close"]):
        return {"category": "account", "priority": "medium"}
    return {"category": "general", "priority": "low"}


def lookup_customer(customer_id: str) -> dict:
    """Look up customer details (mocked database)."""
    customers = {
        "C-1001": {"name": "Alice", "tier": "premium", "open_tickets": 1},
        "C-1002": {"name": "Bob", "tier": "free", "open_tickets": 3},
        "C-1003": {"name": "Carol", "tier": "enterprise", "open_tickets": 0},
    }
    return customers.get(customer_id, {"name": "Unknown", "tier": "unknown"})


def route_ticket(category: str, priority: str, customer_tier: str) -> dict:
    """Route ticket to the appropriate team."""
    if customer_tier == "enterprise":
        team = "enterprise-support"
    elif priority == "high":
        team = "escalations"
    else:
        team = f"{category}-team"
    return {"team": team, "sla_hours": 4 if priority == "high" else 24}


def send_reply(customer_name: str, team: str, sla_hours: int) -> str:
    """Send auto-reply to customer (mocked)."""
    return (
        f"Hi {customer_name}, your ticket has been assigned to {team}. "
        f"Expected response within {sla_hours} hours."
    )


def handle_ticket(customer_id: str, message: str) -> str:
    classification = classify_ticket(message)
    customer = lookup_customer(customer_id)
    routing = route_ticket(
        classification["category"],
        classification["priority"],
        customer.get("tier", "free"),
    )
    return send_reply(customer["name"], routing["team"], routing["sla_hours"])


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
        reply = handle_ticket(customer_id, message)
        print(f"Reply: {reply}")
