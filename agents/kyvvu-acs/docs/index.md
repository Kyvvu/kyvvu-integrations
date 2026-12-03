# ACS

<!-- BEGIN GENERATED STATUS -->
Status: **contributed** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

## What it is

Governs Agent Control Standard JSON-RPC hooks with a Kyvvu Guardian. The ACS client must obey deny/ask decisions before executing the action.

## Install

```bash
pip install kyvvu-acs
```

For platform mode, pass only an API key to the integration configuration. The API URL defaults to `https://platform.kyvvu.com`; a stable machine/user agent key is derived and can be overridden. Registration uses PlatformClient.register_agent with integration metadata and assigns no manifest.

## Example

From this integration's source directory after installing its test extras:

```bash
python examples/offline.py
```

The example loads a manifest shipped inside the integration package. It runs offline with no account, allows `ls -la`, and blocks `rm -rf /` before its body runs. Only the allowed operation appears in the returned execution list.

## What Kyvvu sees

<!-- BEGIN GENERATED COVERAGE -->

| Event | AAG mapping or reason ignored | Capture |
| --- | --- | --- |
| protocols/MCP/tools/call | `mcp_tools_call` → step.resource {{ mcp_verb }} | Captured |
| protocols/MCP/resources/read | `mcp_resources_read` → step.resource GET | Captured |
| protocols/MCP/prompts/get | `mcp_other` → step.resource GET | Captured |
| steps/toolCallRequest | `cap_process_execute` → {{ exec_kind }} {{ exec_verb }}; `cap_credential` → step.credential {{ capability_verb }}; `cap_resource` → step.resource {{ capability_verb }}; `cap_network_egress` → step.resource POST; `tool_exec` → {{ exec_kind }} {{ exec_verb }}; `tool_read` → step.resource GET; `tool_write` → step.resource POST; `tool_edit` → step.resource PATCH; `tool_web` → step.resource GET; `argument_command` → {{ exec_kind }} {{ exec_verb }}; `argument_url` → step.resource GET; `argument_path` → step.resource GET; `unknown` → step.unknown | Captured |
| steps/userMessage | `user_message` → step.message GET | Captured |
| steps/agentResponse | `agent_response` → step.message POST | Captured |
| steps/agentTrigger | `agent_trigger_message` → step.message GET; `agent_trigger_activation` → step.message GET | Captured |
| steps/memoryContextRetrieval | `memory_context_retrieval` → step.self GET | Captured |
| steps/memoryStore | `memory_store_delete` → step.self DELETE; `memory_store_update` → step.self PATCH; `memory_store_create` → step.self POST | Captured |
| steps/knowledgeRetrieval | `knowledge_retrieval` → step.resource GET | Captured |
| steps/skillRegister | `skill_register` → step.self POST | Captured |
| steps/skillLoad | `skill_load` → step.self POST | Captured |
| steps/skillUnload | `skill_unload` → step.self DELETE | Captured |
| steps/postCompact | Ignored: AAG records the path outside the model's context (§5.4 Compaction), so compacting that context does not change the path. | AAG records the path outside the model's context (§5.4 Compaction), so compacting that context does not change the path. |
| steps/preCompact | Ignored: AAG records the path outside the model's context (§5.4 Compaction), so compacting that context does not change the path. ACS needs compaction hooks only to carry content provenance over a rewrite. | AAG records the path outside the model's context (§5.4 Compaction), so compacting that context does not change the path. ACS needs compaction hooks only to carry content provenance over a rewrite. |
| steps/sessionEnd | `task_boundary` → {{ boundary_kind }} | Captured |
| steps/sessionStart | `task_boundary` → {{ boundary_kind }} | Captured |
| steps/subagentStart | `task_boundary` → {{ boundary_kind }} | Captured |
| steps/subagentStop | `task_boundary` → {{ boundary_kind }} | Captured |
| steps/toolCallResult | Ignored: Settles the pending toolCallRequest action with outputs and exit status; it creates no separate governed action. | Settles the pending toolCallRequest action with outputs and exit status; it creates no separate governed action. |
| steps/turnEnd | Ignored: No AAG turn level (§5.4 Turns). AAG carries taint across the whole task, so 'deny consequential actions after an untrusted turn' already holds; what AAG cannot express is a per-turn count, because it does not group steps into turns. | No AAG turn level (§5.4 Turns). AAG carries taint across the whole task, so 'deny consequential actions after an untrusted turn' already holds; what AAG cannot express is a per-turn count, because it does not group steps into turns. |
| steps/turnStart | Ignored: AAG has no turn level between task and step (§5.4 Turns): a turn is one cycle of agent work inside a session, and AAG groups steps only into a task. A user-message turn is already visible as the step.message GET that received it; a per-turn boundary has no AAG type. | AAG has no turn level between task and step (§5.4 Turns): a turn is one cycle of agent work inside a session, and AAG groups steps only into a task. A user-message turn is already visible as the step.message GET that received it; a per-turn boundary has no AAG type. |
| native_gate | `native_gate` → step.gate | Captured |

Catalogue sources:
- [ACS 0.1.0; 19 steps methods plus protocols/MCP wrapper](https://github.com/GenAI-Security-Project/agent-control-standard)

<!-- END GENERATED COVERAGE -->

## Version support

- acs: `0.1.0`.

These are the declared supported ranges. The event catalogue pins the reference version and documentation snapshot used for its evidence; it does not certify every version in the range.

## Known limitations

### AAG action kinds and verbs never emitted

The default template emits no step.model. Explicit human answers use the Guardian gate path and its native_gate template rule. Resource and credential verbs depend on supplied capabilities and derived context; a missing capability cannot prove a semantic classification. Policies on absent kinds or verbs never fire under the default mapping.

### Captured but ignored events and reasons

The generated table above lists each event without a template mapping and its individual reason. Completion events may settle a pending action without emitting a new action. Unsubscribed events are explicitly marked as not capturable. Lifecycle boundaries use the same behaviour template as operation contexts.

### Operations with no event

An agent that bypasses ACS hooks is invisible. The Guardian cannot inspect model reasoning or direct work inside a tool unless the client sends another hook.

### Decisions that cannot be enforced and fallback behaviour

Template mapping budget failures deny before action dispatch, including with `on_decision_failure=proceed`.

Decision-eligible hooks can deny before execution. Audit-only hooks record completed effects and cannot undo them. Warnings are shown without denial; gate-only blocks ask when an approver is configured, and otherwise deny. ACS modify/defer are not emitted.

For per-call approval use `step_requires_gate` with `gate_kind: human` and
`bind: action`. Governed requests record their host request ID as
`properties.call_id`; the matching human gate records `properties.approves`.
The engine compares those values, so interleaved requests cannot borrow a gate.
The host remains responsible for obtaining a human decision before execution.

Policy evaluation requires the complete mapped input and properties within the shared 262,144-byte payload budget (UTF-8 bytes plus container entries). If mapping has truncated either field, dispatch is denied before execution; the bounded trace copy is never used as policy input. Mapping conditions still inspect the full event.
