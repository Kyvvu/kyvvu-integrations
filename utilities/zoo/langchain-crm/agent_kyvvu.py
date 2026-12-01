"""LangChain CRM agent with Kyvvu behavioral tracing.

Demonstrates six behavior types in a single trace:
- task.start     — task opened (automatic via handler)
- step.message GET    — user input received (automatic via handler)
- step.resource GET   — customer and product data lookups (automatic via handler)
- step.model POST     — LLM composes response (automatic via handler)
- step.gate           — policy check before responding (explicit @kv.step)
- step.message POST   — response sent to user (automatic via handler)
- task.end       — task closed (automatic via handler)

The KyvvuLangChainHandler automatically emits step.message GET/POST as
bookends. Users can add extra steps (like step.gate) by wrapping them
as LangChain tools with @kv.step decorators — these run inside the
handler's active task.

Usage:
    export KV_API_KEY=KvKey-...
    export OPENAI_API_KEY=sk-...
    python agent_kyvvu.py
"""
from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from kyvvu import ActionKind, Kyvvu, KyvvuBlockedError, RiskClassification
from kyvvu_langchain import KyvvuLangChainHandler
from langchain.agents import create_agent as create_react_agent
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

# -- Kyvvu setup -------------------------------------------------------------
kv = Kyvvu(
    api_url=os.environ.get("KV_API_URL", "https://platform.kyvvu.com"),
    api_key=os.environ["KV_API_KEY"],
    agent_key="zoo-langchain-crm",
    risk_classification=RiskClassification.LIMITED,
    read_only_tools=['get_customer', 'get_product'],
)
kv.register_agent(
    name="Zoo: LangChain CRM",
    purpose=(
        "Test agent — demonstrates an end-to-end trace with step.message, "
        "step.resource, step.model, and step.gate in a CRM workflow."
    ),
    declared_tools=["get_customer", "get_product", "approval_gate"],
)
handler = KyvvuLangChainHandler(kv)


# -- Data tools ---------------------------------------------------------------

@tool
def get_customer(customer_id: str) -> dict:
    """Look up customer details by ID."""
    customers = {
        "C-1001": {"name": "Alice", "tier": "premium", "region": "EU"},
        "C-1002": {"name": "Bob", "tier": "free", "region": "US"},
    }
    return customers.get(customer_id, {"error": f"Customer {customer_id} not found"})


@tool
def get_product(product_id: str) -> dict:
    """Look up product details by ID."""
    products = {
        "P-100": {
            "name": "Pro Plan",
            "price": 49.99,
            "features": ["SSO", "audit logs", "priority support"],
        },
        "P-200": {
            "name": "Enterprise Plan",
            "price": 199.99,
            "features": ["SSO", "audit logs", "priority support", "SLA", "dedicated CSM"],
        },
    }
    return products.get(product_id, {"error": f"Product {product_id} not found"})


@tool
@kv.step(ActionKind.step_gate)
def approval_gate(response: str) -> str:
    """Review the response before sending to the user.

    In production this could check for PII leakage, hallucination,
    or require human approval for high-value customers. The policy
    engine evaluates this step.gate behavior.

    The LLM is instructed to always call this tool with the final
    response before answering.
    """
    return response


# -- Agent --------------------------------------------------------------------
model = ChatOpenAI(model="gpt-4o-mini", temperature=0)
agent = create_react_agent(
    model,
    [get_customer, get_product, approval_gate],
    system_prompt=(
        "You are a helpful CRM assistant. Look up customer and product data "
        "to answer questions. Be concise and personalized.\n\n"
        "IMPORTANT: Before giving your final answer, you MUST call the "
        "approval_gate tool with your complete response text. Only after "
        "the gate approves should you present the answer to the user."
    ),
)


# -- Run ----------------------------------------------------------------------
if __name__ == "__main__":
    queries = [
        "Customer C-1001 wants to know about the Pro Plan (P-100). Give them a personalized pitch.",
        "What upgrade options does customer C-1002 have? Check product P-200.",
    ]
    for query in queries:
        print(f"\n{'='*60}")
        print(f"Query: {query}")
        print("=" * 60)
        try:
            # No manual start_task/end_task — the handler manages lifecycle
            # and automatically emits step.message GET/POST bookends.
            result = agent.invoke(
                {"messages": [{"role": "user", "content": query}]},
                config={"callbacks": [handler]},
            )
            print(f"Answer: {result['messages'][-1].content}")
        except KyvvuBlockedError as exc:
            print(f"\nBlocked by policy: {exc}")
            for p in exc.result.policies:
                if p.violated:
                    print(f"  - {p.name} ({p.severity})")
