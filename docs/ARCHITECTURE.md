# Architecture

UniFinOps is an academic prototype on SYNTHETIC data. The University of California is a public
reference institution only. Diagram source: `reports/architecture.mmd`.

## Layers

| Layer | Package | Responsibility |
|---|---|---|
| API | `backend/api` | Bearer-token users with roles; role checks at the boundary; one DB transaction per request |
| Orchestrator | `workflows/` | Hand-written state machines (WF1-WF3); routing, budgets, guards, approval checkpoint |
| Runtime agents | `agents/` | Six agents on one hand-written loop (`agents/base.py`); per-agent allowlist and budgets |
| Tools | `agents/toolbox.py` | Read-only or prepare-only; the registry refuses approve/pay/transfer/bank tool names |
| Finance services | `backend/services` | Deterministic `Decimal` rules; they decide pass/fail |
| Repositories | `backend/repository` | `SqlRepository` (PostgreSQL, runtime) and `JsonRepository` (tests/evals), parity-tested |
| RAG | `rag/` | Public UC documents, hybrid pgvector + full-text, RRF fusion, citations with provenance |
| ML | `ml/` | Seeded data generator, anomaly model (review signal), drift check |
| Audit | `backend/audit.py` | Append-only `audit_events` (DB trigger rejects UPDATE/DELETE/TRUNCATE) |

## WF1 state machine

`RECEIVED -> EXTRACTING -> CHECKING -> RECONCILING -> POLICY_REVIEW -> BRIEFING -> AWAITING_HUMAN`

- Intake extracts fields; a grounding guard requires each value to appear in the PDF text.
- Deterministic checks (`backend/services/checks.py`) produce findings and the outcome.
- Reconciliation and Policy agents explain; their claims cannot change findings.
- Policy citations count only if `search_policy` returned that chunk in the same run.
- Briefing writes the packet; the approval request's recommendation comes from code.
- Any agent that does not complete adds a needs-information finding (fail closed).

Outcome rule: any blocking finding gives `blocked`; else any needs-information finding gives
`needs_more_information`; else `ready_for_human_review`. Unknown finding codes need information.

## Human decision

`POST /approvals/{id}/decision` requires the request's role, a pending status, and for "approve" a
deterministic recommendation of `ready_for_human_review`. It is audited as a user action, separate
from agent events. Approval does not release any payment.
