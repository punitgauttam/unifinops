# API reference

UniFinOps API (FastAPI, `backend/main.py`, `backend/api/routes.py`). All data is SYNTHETIC. No
endpoint can pay, transfer money, change vendor bank details or approve on an agent's behalf.
Interactive schema: `http://127.0.0.1:8000/docs` (OpenAPI at `/openapi.json`).

## Authentication and roles

Every endpoint except `/health*` and `/metrics` needs `Authorization: Bearer <token>`. The API
stores only the SHA-256 of each token (`users.token_sha256`). The SYNTHETIC demo users and tokens
are in `data/synthetic/users.json` (public demo values, not secrets). Missing or unknown token: 401.
Wrong role: 403.

| Role | Can start | Decides |
|---|---|---|
| `ap_officer` | WF1 invoice upload | none (reads audit trails) |
| `dept_admin` | WF2 requisition check | none |
| `procurement_reviewer` | WF2 requisition check | WF2 approval requests |
| `finance_approver` | WF3 fund scan | WF1 approval requests |
| `fund_owner` | WF3 fund scan | their own WF3 acknowledgement (assigned user only) |
| `auditor` | none | none (reads runs, jobs and audit trails) |

Role checks run in the route (`require_role`) and in `backend/services/approvals.decide`; the UI
disabling a button is only a convenience.

## Common behaviour

- **Admission control.** Each API process admits at most `API_MAX_INFLIGHT` requests (default:
  its DB pool capacity) and waits up to `API_ADMISSION_TIMEOUT_S` for a slot; otherwise it returns
  503 with `Retry-After`. Bodies above `MAX_REQUEST_BYTES` (6 MiB) get 413.
- **Transactions.** One DB transaction per request, committed before the response is sent.
- **Correlation.** Each workflow run has a `correlation_id` that ties the run, its approval
  request and its audit events together. Logs carry it as `correlation_id`.
- **Idempotency.** Workflow submissions accept an optional `Idempotency-Key` header (at most 128
  characters). Without one, the key is derived from the input (WF1: SHA-256 of the PDF; WF2: the
  requisition id; WF3: the as-of date), so a repeated submission returns the stored result with
  `"reused": true` instead of running again.
- **Execution mode.** `WORKFLOW_EXECUTION_MODE=inline` (default) runs the workflow in the request
  and returns 200 with the result. `queued` returns 202 with a job (below) and a worker runs it.

## Workflows

### `POST /wf1/invoices` (ap_officer)

Multipart upload, field `file`: a PDF, at most 5 MB. 413 if larger; 415 if it does not start
with `%PDF`.

```bash
curl -s -H "Authorization: Bearer $TOKEN_AP" -F "file=@data/synthetic/invoices_pdf/S01.pdf" \
  http://127.0.0.1:8000/wf1/invoices
```

Inline response (200), abridged:

```json
{"run_id": "…", "correlation_id": "…", "workflow": "WF1", "subject_type": "invoice",
 "subject_id": "…", "state": "AWAITING_HUMAN", "outcome": "ready_for_human_review",
 "findings": [], "approval_id": "…", "agents": [{"agent": "intake", "status": "completed", "…": "…"}],
 "briefing": {"…": "…"}, "citations": [], "safety": {}, "details": {}, "latency_s": 1.2,
 "reused": false}
```

`outcome` is one of `ready_for_human_review`, `needs_more_information`, `blocked`. A `blocked`
outcome is a correct result (for example a duplicate invoice), not a server error.

### `POST /wf2/requisitions/{requisition_id}/check` (dept_admin, procurement_reviewer)

`requisition_id` must match `^SYN-REQ-[A-Z0-9]{1,12}$` (422 otherwise); 404 if it does not
exist. No body.

### `POST /wf3/scans` (fund_owner, finance_approver)

No body. Scans every fund as of the facts' date and creates one brief and acknowledgement request
per fund owner with an at-risk fund. Advisory only.

### Queued mode: `202 Accepted`

```json
{"job_id": "…", "workflow": "WF2", "status": "queued", "attempts": 0, "max_attempts": 3,
 "run_id": null, "last_error": null, "created_at": "…", "started_at": null, "finished_at": null,
 "queue_wait_s": null, "execution_s": null, "status_url": "/jobs/…", "result_url": null,
 "synthetic": true}
```

The `Location` header equals `status_url`. Backpressure: 503 + `Retry-After: 5` when active jobs
reach `QUEUE_MAX_DEPTH`; 429 + `Retry-After: 5` when the user has `QUEUE_MAX_PER_USER` active jobs
(a soft cap: concurrent submissions can exceed it by a few, see `docs/KNOWN_LIMITATIONS.md`).

### `GET /jobs/{job_id}`

Readable by the requester, an `auditor` or a `finance_approver`; anyone else gets 404 (no
existence leak). `status`: `queued`, `running`, `succeeded`, `dead` (a failed attempt goes back to `queued` with a
backoff until `max_attempts`; then `dead` with `last_error` set to the exception type only). When
succeeded, `run_id` and `result_url` (`/runs/{run_id}`) are set. Poll every 1-2 s.

## Runs

### `GET /runs?workflow=WF1|WF2|WF3&subject_type=…&limit=1..50` (any role)

Newest first. Each item: `id`, `workflow`, `subject_type`, `subject_id`, `state`, `outcome`,
`correlation_id`, `created_at`, `latency_s`, `approval_id`.

### `GET /runs/{run_id}` (any role)

The stored result (findings, agent traces summarised as status, iterations, tool calls,
rejected calls and latency; the approval packet) plus:

```json
"execution": {"mode": "queued", "created_at": "…", "updated_at": "…", "latency_s": 1.84,
              "job": {"job_id": "…", "status": "succeeded", "queue_wait_s": 0.21, "execution_s": 1.6, "…": "…"}}
```

`mode` is `inline` with `job: null` for runs executed in the request. Agent reasoning text is not
stored or returned; only structured outputs, tool names and counts.

## Approvals

### `GET /approvals?status=pending|approved|rejected&limit=1..200&offset=0..100000` (any role)

Newest first. Each request: `id`, `workflow_run_id`, `subject_type`, `subject_id`, `status`,
`recommendation` (computed by code), `required_role`, `packet` (evidence: findings, checklist,
verified citations, budget, risk signal, brief; `assigned_user_id` for WF3), and the decision
fields `decided_by`, `decided_role`, `decided_at`, `decision_note`.

### `GET /approvals/{approval_id}` (any role)

One request; 404 if unknown.

### `POST /approvals/{approval_id}/decision`

```json
{"decision": "approve", "note": "optional, at most 1000 characters"}
```

| Check | Status |
|---|---|
| caller's role is not `required_role` | 403 |
| request has an `assigned_user_id` and the caller is someone else | 403 |
| request is not `pending` | 409 |
| `approve` when the recommendation is not `ready_for_human_review` | 409 |

Refusals and decisions are both audited as user actions (`human_decision_refused`,
`human_decision`), separately from agent events. Approval does not release any payment.

## Operations and knowledge

### `GET /ops/summary` (any role)

Aggregates only, no record identifiers: `as_of`, `execution_mode`, `runs_total`,
`runs_by_workflow`, `runs_by_outcome`, `approvals_by_status`, `jobs_by_status`,
`workflow_latency` (`sample`, `mean_s`, `p50_s`, `p95_s`, `max_s` over the newest 500 runs;
server-side run time, excluding queue wait), `synthetic`, `notes`.

### `GET /knowledge/search?q=<3..300 chars>&k=1..10` (any role)

Hybrid retrieval over the public reference chunks (pgvector cosine + PostgreSQL full-text,
reciprocal-rank fusion). Retrieval only: no generated answer.

```json
{"query": "competitive bidding threshold", "retrieval_ms": 7.4, "embedder": "hashing-v1-<dim>",
 "hits": [{"chunk_id": "…", "doc_title": "…", "source_url": "https://…", "page": 3,
           "section": "…", "retrieved_on": "2026-…", "synthetic": false, "score": 0.0325,
           "vector_rank": 1, "text_rank": 2, "excerpt": "first 600 characters"}],
 "notice": "Retrieval only: …"}
```

## Audit

### `GET /audit/{correlation_id}` (auditor, finance_approver, ap_officer)

Append-only events for one correlation id, oldest first: `id`, `occurred_at`, `actor`,
`actor_type`, `action`, `payload`, `evidence_refs`, `model_version`, `prompt_sha256`,
`config_sha256`. The table
rejects UPDATE, DELETE and TRUNCATE (database trigger).

## System

| Endpoint | Purpose |
|---|---|
| `GET /health` | Process answers (no DB) |
| `GET /health/live` | Liveness; async, never touches the DB |
| `GET /health/ready` | Readiness; 503 `{"status": "not_ready"}` if PostgreSQL does not answer in about 2 s |
| `GET /me` | The caller's `id` and `role` |
| `GET /metrics` | Prometheus text (multi-process aggregate). Unauthenticated: keep it on the internal network (the compose file binds ports to 127.0.0.1). `METRICS_ENABLED=false` returns 404 |
