# Testing Strategy

## Test pyramid

1. **Unit tests:** Fast, deterministic tests for domain services, schemas, matching, budget math, authorization, and state transitions.
2. **Integration tests:** API/database behavior against disposable containers.
3. **Agent tests:** Fake LLM provider, fixed tool calls, malformed calls, timeouts, limit handling, prompt-injection resistance, and safe escalation.
4. **RAG tests:** Known policy questions with relevant source IDs, retrieval recall@k, citation coverage, and abstention tests.
5. **ML tests:** Dataset schema, fixed split/seed, baseline comparison, metric sanity, artifact loading, and prediction schema.
6. **End-to-end tests:** Upload a synthetic invoice and verify a final human-review request and audit trail.

## Critical financial scenarios

| Scenario | Expected result |
|---|---|
| Invoice, PO, and GRN agree | Eligible for human review if all other checks pass |
| Duplicate invoice fingerprint | Block or route to duplicate review |
| Invoice amount differs from PO | Exception; never silently pass |
| Received quantity is lower than billed quantity | Exception |
| Budget insufficient | Block/escalate under configured demo rules |
| Grant/fund restriction violated | Block/escalate with source/rule evidence |
| Vendor inactive/unverified | Needs further review or blocked |
| Required policy source missing | Abstain/escalate; do not invent a rule |
| Unauthorized user tries to approve | 403/authorization failure and audit event |
| Agent requests unknown or forbidden tool | Harness rejects it |
| Tool times out | Bounded retry if safe; otherwise workflow error state |
| Same idempotency key is retried | No duplicate invoice/approval request |

## Metrics

- Invoice extraction: field-level exact match, precision/recall for required fields.
- Matching: accuracy, precision, recall, and exception-class confusion matrix.
- RAG: retrieval recall@k, MRR where appropriate, citation coverage, groundedness.
- Agent: task success, valid tool-call rate, forbidden-tool rejection, escalation correctness, latency, token/cost.
- ML: precision, recall, PR-AUC, confusion matrix, calibration if probabilities are exposed.
- Platform: API error rate, latency, test coverage, container startup/health.

Do not report a metric without specifying the test set, denominator, and evaluation method. Synthetic-data performance does not establish production performance.
