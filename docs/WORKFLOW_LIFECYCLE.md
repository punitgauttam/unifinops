# Workflow lifecycle

How one workflow request moves through UniFinOps, traced through the code. SYNTHETIC data only.
The trace uses WF2 (requisition check) in queued mode; WF1 and WF3 follow the same path with their
own state machines (see `docs/ARCHITECTURE.md`).

## 1. Submission (API process)

`POST /wf2/requisitions/SYN-REQ-0101/check`

1. `ObservabilityMiddleware` (`backend/observability.py`) rejects bodies larger than
   `MAX_REQUEST_BYTES` and waits up to `API_ADMISSION_TIMEOUT_S` for one of `API_MAX_INFLIGHT`
   slots (503 + `Retry-After` otherwise). It times the request and records
   `unifinops_http_request_duration_seconds{method,route}` with the route *template*.
2. `get_session` opens one SQLAlchemy session. `current_user` hashes the bearer token and looks up
   the user (401 if unknown).
3. `check_requisition` (`backend/api/routes.py`): `require_role` (403), path pattern (422),
   requisition exists (404).
4. Idempotency: key = `Idempotency-Key` header or `wf2:<requisition id>`. If a run with that key
   already has a result, the stored result is returned with `reused: true`.
5. `jobs.enqueue` (`backend/jobs.py`) checks backpressure (queue depth: 503; per-user active jobs:
   429) and inserts a `workflow_jobs` row (`status=queued`, unique idempotency key). For WF1 the
   PDF goes to `stored_documents` (by SHA-256) in the same transaction.
6. The session commits **before** the response is sent (`Depends(..., scope="function")`), then
   the API returns 202 with `status_url=/jobs/<id>`.

In inline mode, step 5 is replaced by running the workflow in the request (`_inline`); the
response is 200 with the full `WorkflowResult`.

## 2. Claim (worker process)

`python -m workflows.worker` runs `WORKER_CONCURRENCY` claim threads, a heartbeat file and a
reaper.

1. `jobs.claim` runs `UPDATE … WHERE id = (SELECT … FOR UPDATE SKIP LOCKED LIMIT 1)`: the job
   becomes `running` with `locked_by=<worker id>`, a lease until `now() + JOB_LEASE_S`, and
   `attempts + 1`. SKIP LOCKED lets many workers on many hosts claim without blocking each other
   or taking the same job.
2. Queue wait (`started_at - created_at`) goes to `unifinops_job_queue_wait_seconds{workflow}`.

## 3. Execution

`workflows/execution.execute` dispatches to `run_wf1/2/3` with fresh `Deps` built on the job's
own session (no session is shared between threads).

WF2 states: `RECEIVED -> INTAKE -> CHECKING -> BUDGET_REVIEW -> POLICY_REVIEW -> BRIEFING ->
AWAITING_HUMAN`.

- Each agent runs on the hand-written loop in `agents/base.py`: only its allowlisted tools, a
  bounded number of iterations and tool calls, Pydantic-validated output with bounded retries.
  Every tool call is counted in `unifinops_tool_calls_total{tool,outcome}`; refused calls
  (unregistered or not allowlisted) are `rejected`.
- Deterministic services (`backend/services/checks.py`, `budget.py`, `split_purchase.py`, `thresholds.py`, …)
  produce the findings, in `Decimal`. Agents explain; they cannot change a finding.
- Policy retrieval (`rag/retriever.py`) is timed as stage `rag_retrieve`; citations count only if
  the retriever returned that chunk in the same run.
- Every transition, tool call and agent result is written to `audit_events` with the run's
  `correlation_id`.
- The outcome is computed by code: any blocking finding gives `blocked`; else any
  needs-information finding gives `needs_more_information`; else `ready_for_human_review`. Any
  agent that fails or exceeds its budget adds a needs-information finding (fail closed).
- The approval request (`approvals`, `status=pending`) carries the evidence packet, the
  recommendation and the `required_role` (`procurement_reviewer` for WF2).

## 4. Completion

1. The run, approval, audit rows and the fenced completion (`UPDATE workflow_jobs SET
   status='succeeded' … WHERE id=:id AND locked_by=:worker`) commit in **one** transaction. If the
   lease was lost to another worker, the fence matches no row and the whole transaction is rolled
   back (`LeaseLost`), so nothing is written twice.
2. Metrics: `unifinops_job_execution_seconds`, `unifinops_job_end_to_end_seconds` (created to
   finished), `unifinops_workflow_runs_total{workflow,mode="queued",outcome}`,
   `unifinops_jobs_total{workflow,event}`.
3. If another delivery already produced the run (unique idempotency key), the worker adopts that
   run instead of creating a second one (`outcome="reused"`).

## 5. Failure paths

| Situation | What happens |
|---|---|
| Transient error (DB, provider timeout, rate limit) | `jobs.fail`: back to `queued` after exponential backoff with full jitter, until `JOB_MAX_ATTEMPTS` |
| Permanent error (`PermanentJobError`, e.g. a missing stored document) | `dead` immediately |
| Attempts used up | `dead`; `last_error` holds only the exception type (messages can contain document text) |
| Worker killed mid-job | Its lease expires; the reaper (every `max(5, JOB_LEASE_S/4)` s) requeues the job; measured recovery in `reports/performance/replica_check.json` |
| SIGTERM (deploy, scale-in) | Stops claiming, lets running jobs finish (up to the lease), exits; compose `stop_grace_period: 60s` |
| Live LLM unavailable | Per-process concurrency cap, bounded retries, circuit breaker; refusal makes the agent fail, which fails closed to `needs_more_information` |

## 6. Polling and results

The client polls `GET /jobs/<id>` (the dashboard does this every 2 s inside a Streamlit fragment,
without blocking the page). When `status=succeeded`, `result_url` is `/runs/<run_id>`, which
returns the stored result plus `execution` (mode, queue wait, execution time).

## 7. Human decision

The approval appears in `GET /approvals?status=pending`. Only a user with `required_role` (and, for
WF3, the assigned owner) can decide; `approve` is refused with 409 unless the recommendation is
`ready_for_human_review`. The decision is audited as a user action (`human_decision`) separately
from the agent's recommendation. Nothing is paid or transferred.

## 8. Observing one request end to end

- Logs: every line is JSON with `correlation_id` (`backend/logging_setup.py`).
- Audit trail: `GET /audit/<correlation_id>` or the dashboard's *Audit trail* page.
- Timeline: the dashboard's run details page shows the transitions with offsets from the start.
- Metrics: see `docs/OBSERVABILITY.md`; metric labels never contain run ids or correlation ids.
