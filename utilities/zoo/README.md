# Zoo — Test Agents

**These are testing agents for validating the decorator integration with popular frameworks.** For offline examples, see the integration packages under `frameworks/` and `harnesses/`.

Each agent is a standalone script adapted from the framework's official documentation, with Kyvvu instrumentation added. The goal is to verify that Kyvvu's behavioral tracing and policy enforcement works correctly across frameworks.

## Prerequisites

1. Install the decorator integration and the CLI, log in, and get an API key:
   ```bash
   pip install kyvvu kyvvu-cli
   kyvvu login
   # then: open the dashboard, go to Workspace → API Keys, and create one
   ```

2. Set your OpenAI key (needed for LLM-based agents):
   ```bash
   cp .env.example .env
   # Edit .env with your keys
   ```

## Agents

| Agent | Framework | Needs keys | Notes |
|-------|-----------|-----------|-------|
| [plain-python](plain-python/) | None (pure Python) | — | Rule-based ticket router, no LLM |
| [langchain-react](langchain-react/) | LangChain | OpenAI | ReAct tool agent |
| [langgraph-react](langgraph-react/) | LangGraph | OpenAI | ReAct via LangGraph |
| [langchain-crm](langchain-crm/) | LangChain | OpenAI | CRM lookup tools |
| [langgraph-multi-model](langgraph-multi-model/) | LangGraph | OpenAI (+ Anthropic optional) | Multi-model graph |
| [openai-agents](openai-agents/) | OpenAI Agents SDK | OpenAI | |
| [crewai-react](crewai-react/) | CrewAI | OpenAI | Single-agent ReAct crew |
| [crewai-delegation](crewai-delegation/) | CrewAI | OpenAI | Multi-agent delegation |
| [crewai-flow](crewai-flow/) | CrewAI | OpenAI | CrewAI Flow |
| [crewai-guardrails](crewai-guardrails/) | CrewAI | OpenAI | Task guardrails |

## Running

Each agent ships in **two variants**:

- **`agent.py`** — the original framework example, **without** Kyvvu (the baseline).
- **`agent_kyvvu.py`** — the same agent **with** Kyvvu instrumentation added.

To see traces in Kyvvu, run the **instrumented** variant:

```bash
cd utilities/zoo/<agent-name>
pip install -r requirements.txt
source ../.env   # or export vars manually
python agent_kyvvu.py
```

Each instrumented agent registers itself with Kyvvu, runs a task, and logs its
behavioral trace to the configured API (`KV_API_URL`). Check the Kyvvu dashboard
to see logged steps, policy evaluations, and any incidents. Run plain `agent.py`
to compare against the un-instrumented baseline.

