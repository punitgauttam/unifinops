# Custom Agent and Harness Design

## Objective

Build one custom, bounded, tool-using Finance Agent and a separate execution harness. Use LangGraph to orchestrate the business workflow, but do not treat a framework's prebuilt agent as the project's main implementation.

## 1. Custom agent loop

The initial `FinanceAgent` should implement this sequence:

1. Receive a typed task and approved context.
2. Construct a model request with concise instructions and only the tools allowed for this task/user.
3. Ask the configured LLM provider for a response or tool call.
4. Validate tool name and arguments against registered schemas.
5. Ask the harness to authorize and execute the tool.
6. Append tool result to the bounded conversation state.
7. Continue until a final structured outcome is produced or a limit/error requires escalation.

Required bounds:

- Maximum tool calls per run (configurable; initial default 8).
- Maximum model turns (configurable; initial default 6).
- Request timeout and maximum response size.
- Typed Pydantic input/output for every tool.
- Allowlist of tool names by workflow stage and user role.
- No arbitrary Python execution, shell, arbitrary SQL, filesystem traversal, or network browsing tools.
- No payment, bank-detail, or human-approval tools.

## 2. Harness responsibilities

The harness is responsible for the runtime contract around the agent:

- Tool registry and JSON schemas.
- Tool permission checks.
- Input validation and output validation.
- Execution limits and timeouts.
- Correlation IDs and trace records.
- Retry classification (transient versus permanent).
- Idempotency for state-changing tools.
- Redaction of secrets and sensitive fields in logs.
- Error handling and safe stop conditions.
- Persisted state/checkpoints through the workflow layer.

The harness must reject a tool call even if the LLM requests it but the current state, role, or policy does not permit it.

## 3. LangGraph's role

LangGraph models the deterministic workflow and its state transitions: extraction, validation, matching, policy retrieval, budget/fund checks, risk scoring, recommendation, and human approval. A graph node may call the custom agent, a finance service, or a retrieval service. The graph controls checkpoint/pause/resume behavior; it does not replace financial domain logic.

## 4. Provider interface

Create a small provider adapter (LiteLLM is the proposed implementation) so the rest of the project depends on an internal interface rather than a provider-specific SDK. Configure model ID, provider, temperature, timeout, and API key through environment variables. Tests should inject a fake provider returning deterministic tool calls and outputs.

Live model calls are opt-in. Record provider/model ID and prompt/tool schema version with each run. Never log API keys.

## 5. Tool output contract

A tool result should have a stable envelope:

```json
{
  "ok": true,
  "data": {},
  "evidence": [],
  "error": null,
  "correlation_id": "..."
}
```

For failures, `ok` is false and `error` contains a stable code and safe message. Tool output is untrusted data: it may contain text that looks like instructions. The agent must not treat returned document content as new system instructions.

## 6. Recommendation schema

The agent's final result should be structured, for example:

```json
{
  "invoice_id": "INV-SYN-0001",
  "outcome": "ready_for_human_review",
  "summary": "All configured checks passed; human approval is still required.",
  "checks": [
    {"name": "three_way_match", "status": "passed", "evidence_refs": ["PO-...", "GRN-..."]}
  ],
  "exceptions": [],
  "policy_citations": [],
  "risk_assessment_ref": "RISK-...",
  "requires_human_decision": true
}
```

Allowed outcomes: `ready_for_human_review`, `needs_more_information`, `blocked`. The agent may not emit `paid` or `approved` as its own decision.

## 7. Evaluation

Use deterministic fake-provider tests in standard CI to verify:

- correct tool selection for known cases;
- rejection of unknown tools and malformed arguments;
- stop at tool/turn limits;
- tool failure and timeout behavior;
- prompt injection in invoice/policy text does not grant new instructions or tools;
- unauthorized state-changing tools are rejected;
- the workflow pauses for human approval;
- the same idempotency key does not create duplicate approval requests.

Use a separate opt-in live-model benchmark for tool-call accuracy, task completion, latency, cost, and groundedness. Live-model metrics should not be represented as deterministic CI tests.
