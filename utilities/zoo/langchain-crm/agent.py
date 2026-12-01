"""LangChain CRM agent — original example (no Kyvvu).

A customer service agent with two data tools (customer lookup, product
catalog) and an LLM that composes a personalized response.

Usage:
    export OPENAI_API_KEY=sk-...
    python agent.py
"""
from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langchain.agents import create_agent as create_react_agent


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
        "P-100": {"name": "Pro Plan", "price": 49.99, "features": ["SSO", "audit logs", "priority support"]},
        "P-200": {"name": "Enterprise Plan", "price": 199.99, "features": ["SSO", "audit logs", "priority support", "SLA", "dedicated CSM"]},
    }
    return products.get(product_id, {"error": f"Product {product_id} not found"})


model = ChatOpenAI(model="gpt-4o-mini", temperature=0)
agent = create_react_agent(
    model,
    [get_customer, get_product],
    system_prompt="You are a helpful CRM assistant. Look up customer and product data to answer questions. Be concise.",
)

if __name__ == "__main__":
    queries = [
        "Customer C-1001 wants to know about the Pro Plan (P-100). Give them a personalized pitch.",
        "What products would you recommend for customer C-1002?",
    ]
    for query in queries:
        print(f"\n{'='*60}")
        print(f"Query: {query}")
        print("=" * 60)
        result = agent.invoke(
            {"messages": [{"role": "user", "content": query}]},
        )
        print(f"Answer: {result['messages'][-1].content}")
