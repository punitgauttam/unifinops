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
| Jobs | `backend/jobs.py`, `workflows/worker.py` | Optional queued execution: `workflow_jobs` outbox in PostgreSQL, workers claim with `FOR UPDATE SKIP LOCKED` |
| Observability | `backend/observability.py`, `backend/logging_setup.py` | Prometheus metrics (bounded labels), admission control, request ids, JSON logs with correlation ids, `/health/live`, `/health/ready` |
| Operations reads | `backend/services/ops.py` | Dashboard aggregates (`/ops/summary`), run execution details, knowledge search (`/knowledge/search`, retrieval only) |

## WF1 state machine

`RECEIVED -> EXTRACTING -> CHECKING -> RECONCILING -> BUDGET_REVIEW -> RISK_REVIEW -> POLICY_REVIEW ->
BRIEFING -> AWAITING_HUMAN`

- Intake extracts fields; a grounding guard requires each value to appear in the PDF text.
- Deterministic checks (`backend/services/checks.py`) produce findings and the outcome.
- Reconciliation, Budget, Risk, and Policy agents explain; their claims cannot change findings.
- Risk: the backend builds the features (amount, vendor tenure, 30-day vendor frequency, share of
  line value matching the PO, duplicate flag) and scores them with the versioned IsolationForest
  (`ml/models/<version>`, SHA-256 checked before loading). Each score is audited as `risk_scored`
  with model version, artifact hash, feature snapshot, and rule-baseline hits. The score is a
  review signal only; a missing score or an agent misreporting it adds a needs-information
  finding.
- Policy citations count only if `search_policy` returned that chunk in the same run.
- Briefing writes the packet; the approval request's recommendation comes from code.
- Any agent that does not complete adds a needs-information finding (fail closed).
- The outcome is recomputed after the Briefing agent; if a request was already created with a less
  strict recommendation, it is reset to the final outcome before it is shown (audited).

## WF2 purchase requisition check

`RECEIVED -> INTAKE -> CHECKING -> BUDGET_REVIEW -> POLICY_REVIEW -> BRIEFING -> AWAITING_HUMAN`

- Thin reuse: the Intake agent in requisition mode (`REQUISITION_SPEC`, read-only
  `get_requisition`; its copy must equal the database record), the deterministic
  `evaluate_requisition` (vendor, fund restriction, budget, bid threshold and quotes, federal cost
  analysis, split purchase, high value), then the Budget, Policy, and Briefing agents.
- `backend/services/requisition_checklist.py` builds the missing-documents checklist (provided /
  missing / not required / failed) from the record, the fund, findings, and illustrative thresholds.
- `POST /wf2/requisitions/{id}/check` (dept_admin, procurement_reviewer); the request is decided
  by a `procurement_reviewer`. Idempotent per requisition.

## WF3 fund monitoring

Scan run: `RECEIVED -> SCANNING -> BRIEFING_OWNERS -> AWAITING_HUMAN` (or `COMPLETED` when no fund
is at risk). One child run per fund owner: `ANALYZING -> BRIEFING -> AWAITING_HUMAN`.

- `backend/services/fund_monitor.py` computes, in Decimal, the burn rate (actual / days elapsed),
  linear year-end projection, open commitments, variance to date, and risk level from
  `fund_monitoring` thresholds in the illustrative config. At-risk funds are ranked by projected
  overrun percentage.
- The Budget agent explains each at-risk fund from ledger evidence. Every driver amount must equal
  a value the breakdown tool returned in that run, and its risk level must match the backend's;
  otherwise a needs-information finding is added and the driver is dropped.
- The Briefing agent drafts one brief per owner; each gets one pending acknowledgement request with
  role `fund_owner` and `assigned_user_id`; only that user can decide it. Advisory only.
- Triggers: `make wf3` (scheduled job against PostgreSQL) or `POST /wf3/scans`
  (fund_owner, finance_approver). Idempotent per as-of date; the scan refuses a date other than
  the facts' date.

Outcome rule: any blocking finding gives `blocked`; else any needs-information finding gives
`needs_more_information`; else `ready_for_human_review`. Unknown finding codes need information.

## Anomaly model and MLOps

- `make train` (immutable versions), `ml/anomaly.py`: IsolationForest vs a rule baseline on a
  stratified held-out split; MLflow run in `reports/mlruns` (local file store, no server);
  `reports/model_card.md`, `reports/anomaly_metrics.json`, `reports/pr_curve.svg`.
- `make reproduce` also retrains in memory and requires identical metrics and threshold.
- `make drift` (`ml/drift.py`): PSI per feature on a control batch (must not alert) and a shifted
  batch with new vendors and inflated amounts (must alert); `reports/drift.md`.

## Dashboard and deployment

- `frontend/streamlit_app.py` (Streamlit only) with pages in `frontend/views.py`: Overview
  (aggregates, readiness), Run a workflow (validated inputs; inline results or non-blocking job
  polling in queued mode), Runs and run details (execution mode, queue wait, per-agent latency,
  state timeline), Approvals (work queue with evidence and role-gated approve/reject; decision
  history), Fund risk, Knowledge (retrieval-only search with provenance), Monitoring (live
  `/metrics` and optional Prometheus), and Audit trail. Every screen carries the SYNTHETIC banner.
  `frontend/api_client.py` is a thin HTTP client and `frontend/ui_logic.py` holds pure
  presentation helpers; the UI holds no finance logic and the API enforces every role check.
- `make stack-replicas`: two API replicas behind nginx (`deploy/lb/nginx.conf`,
  127.0.0.1:8090) and two queued workers, for multi-replica validation
  (`scripts/replica_check.py`).
- `make stack`: PostgreSQL plus the API container (`scripts/docker_entrypoint.sh` migrates and, with
  `SEED_ON_START=true`, loads the SYNTHETIC dataset and fixture chunks; runs as a non-root user).
  `make ui` runs the dashboard locally against it.

## Execution modes and scaling

- **Inline** (default, `WORKFLOW_EXECUTION_MODE=inline`): the request runs the workflow in its own
  transaction and returns the result. Used for development, tests, evals and the demo.
- **Queued** (`WORKFLOW_EXECUTION_MODE=queued`, requires `DOCUMENT_STORE=postgres`): the request
  validates the role and the input, then stores the PDF (`stored_documents`, by SHA-256) and a
  `workflow_jobs` row in one transaction, and returns 202 with `/jobs/{id}`. A worker
  (`python -m workflows.worker`) runs the same orchestrator and writes the run, approval, audit
  rows and the fenced job completion in one transaction. Delivery is at-least-once; unique
  idempotency keys make duplicates harmless. Expired leases are requeued or dead-lettered.
- Each API process limits admitted requests to its DB pool capacity (503 + `Retry-After`
  otherwise), and the session commits before the response is sent.
- Live model calls go through a per-process concurrency cap, bounded retries with jitter and a
  circuit breaker. Every refusal fails closed.

Details, measurements and the connection budget: `docs/PERFORMANCE_AND_SCALING.md` and
`docs/PERFORMANCE_REPORT.md`; operations: `docs/SCALING_RUNBOOK.md`; one request traced through
the code: `docs/WORKFLOW_LIFECYCLE.md`; endpoints: `docs/API_REFERENCE.md`; metrics, logs and
dashboards: `docs/OBSERVABILITY.md`.

## Human decision

`POST /approvals/{id}/decision` requires the request's role, a pending status, and for "approve" a
deterministic recommendation of `ready_for_human_review`. It is audited as a user action, separate
from agent events. Approval does not release any payment.
