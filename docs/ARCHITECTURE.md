# Architecture

## 1. Design principle

Use an **agent-assisted deterministic workflow**, not an unrestricted collection of autonomous chatbots. The LLM interprets and coordinates within a bounded tool set. Backend services own financial truth, calculations, policy checks, permissions, and writes.

## 2. Logical components

```text
Streamlit UI
    |
    v
FastAPI application ---- Authentication / RBAC
    |
    v
Invoice workflow (LangGraph state machine)
    |                 |                    |
    |                 |                    +--> Human approval checkpoint
    |                 +--> Custom Finance Agent (LiteLLM adapter + tool loop)
    |                                  |
    |                                  +--> Registered, permission-checked tools
    |
    +--> Deterministic finance services
    |       +--> invoice validation
    |       +--> duplicate detection
    |       +--> three-way matching
    |       +--> budget / fund checks
    |       +--> approval policy
    |
    +--> RAG retrieval --> policy/document store (Postgres + pgvector)
    |
    +--> ML inference --> anomaly/risk signal (scikit-learn)
    |
    v
PostgreSQL (operational source of truth) + document storage
    |
    +--> audit events / workflow state / model metadata
```

## 3. Responsibility boundaries

| Component | Owns | Must not own |
|---|---|---|
| Streamlit | Presentation and user interactions | Authorization decisions or finance calculations |
| FastAPI | API boundary, auth context, request validation | LLM free-form business decisions |
| Finance services | Monetary arithmetic, matching, eligibility and rules | Natural-language policy explanation |
| RAG | Finding policy passages and references | Current balances or final financial truth |
| Custom agent | Selecting approved tools, collecting evidence, drafting explanation | Arbitrary SQL, payment execution, human approval |
| Agent harness | Tool schemas, limits, state, retries, permissions, telemetry | Replacing domain validation |
| LangGraph workflow | Explicit node transitions, pause/resume and checkpointing | Authoritative ledger calculations |
| ML service | Risk/anomaly score and model metadata | Declaring fraud or blocking a transaction without deterministic policy |
| PostgreSQL | Operational state and audit record | Storing secrets in plain text |

## 4. Invoice workflow state

Suggested states:

`received -> extracting -> extracted -> validating -> matched -> policy_checked -> risk_scored -> ready_for_human_review`

Exception states:

- `needs_more_information`
- `blocked_validation`
- `blocked_policy`
- `tool_error`
- `rejected_by_human`
- `approved_by_human`

State transitions must be validated by the backend. A workflow must not jump from `received` to `approved_by_human` based on an LLM response.

## 5. Core data entities

- `users`, `roles`, `user_roles`
- `departments`, `funds`, `grants`
- `vendors`
- `budgets`, `budget_adjustments`, `commitments`
- `purchase_orders`, `purchase_order_items`
- `goods_receipts`, `goods_receipt_items`
- `invoices`, `invoice_items`, `invoice_documents`
- `ledger_entries` (synthetic prototype ledger)
- `approval_requests`, `approval_decisions`
- `workflow_runs`, `tool_invocations`, `audit_events`
- `model_versions`, `risk_assessments`

Use normalized relational tables for transactional facts. Use pgvector only for unstructured policy/document retrieval. Do not vectorize the ledger and then treat retrieval as an authoritative balance query.

## 6. Tool contract examples

Read tools:

- `get_invoice(invoice_id)`
- `get_vendor(vendor_id)`
- `get_purchase_order(po_id)`
- `get_goods_receipt(grn_id)`
- `get_budget_position(department_id, fund_id, period)`
- `retrieve_policy(query, policy_scope)`
- `find_possible_duplicates(invoice_fingerprint)`

Prepare tools:

- `validate_invoice(invoice_id)`
- `run_three_way_match(invoice_id)`
- `run_budget_and_fund_checks(invoice_id)`
- `score_transaction_risk(invoice_id)`
- `create_approval_request(invoice_id, evidence_bundle)`
- `append_audit_event(event)`

Do **not** register tools for payment execution, bank-detail changes, or autonomous approval. Human approval is a separate authenticated API path.

## 7. RAG flow

1. Ingest official public policy documents and approved synthetic policy examples.
2. Preserve source name, URL, publication/version date, page/section, and ingestion timestamp.
3. Extract text, chunk by section, create embeddings, and index with pgvector plus PostgreSQL full-text search.
4. Retrieve relevant passages using a hybrid query.
5. Return text plus provenance metadata to the agent/workflow.
6. Cite only retrieved source IDs/page or section references; abstain when evidence is insufficient.

## 8. Failure handling

- Each workflow run has a correlation ID and idempotency key.
- Tool calls have timeouts, typed input/output schemas, explicit permission checks, and bounded retries.
- Retry only transient/idempotent operations. Never blindly retry a state-changing call without an idempotency key.
- On a critical validation or data-source failure, stop and move to an exception state.
- Persist checkpoints before waiting for human approval.
- Record a structured error code and safe explanation; do not expose secrets or stack traces to end users.

## 9. MVP simplification

One main invoice workflow and one bounded finance agent are sufficient. Specialized workers can be modules/functions first; do not create multiple independently looping LLM agents unless a measured requirement justifies them. The engineering value comes from reliable interfaces, orchestration, controls, evaluation, and observability.
