# Performance and Scaling

UniFinOps is an academic prototype on SYNTHETIC data. This guide explains how its performance is
measured, what was changed, how it would scale out, and what has **not** been verified.
Measured numbers live in `reports/performance/` (`BASELINE.md`, `OPTIMIZATION_RESULTS.md`, and the
raw k6 files in `loadtest_results/`). Nothing here certifies capacity for 5,000-10,000 users.

## 1. Terms (they are not interchangeable)

| Term | Meaning here |
|---|---|
| Virtual users (VUs) | Concurrent k6 sessions. With think time, a VU is mostly idle. |
| Request rate (RPS) | HTTP requests per second actually served. |
| Workflow submissions/s | New WF1-WF3 runs accepted per second (unique idempotency keys). |
| Queue depth | `workflow_jobs` rows in `queued` (and `running`). |
| Concurrent LLM requests | Model calls in flight; capped per process by `LLM_MAX_CONCURRENCY`. |
| Acknowledgement latency | Time for the API to accept a submission (inline: the whole workflow; queued: a 202). |
| End-to-end workflow latency | Submission to finished run: ack + queue wait + execution. |

Mocked-LLM numbers measure the system around the model (HTTP, DB, rules, agents' tool loop). They
say nothing about a real model's latency. A **simulated** provider delay (`LLM_MOCK_LATENCY_MS`) is
used only to show how the system behaves when the model is slow; it is not a measurement of any
model.

## 2. Measuring

| Command | What it does |
|---|---|
| `make perf-smoke` | k6 `smoke.js` (5 VUs, 30 s) against the local compose API; fails on errors or failed checks. Also runs in CI. |
| `make perf-local` | Opt-in stepped load: `read_mix.js` at 1-250 VUs, then `workflow_submit.js` at 1-50 VUs. Stops increasing when errors exceed 5% or p95 exceeds 15 s. |
| `uv run python scripts/perf_steps.py --script <x.js> --label <name> --steps 1,5,10 [--wait-drain]` | Any script, stepped, with container CPU/memory, PostgreSQL connection sampling, `/metrics` deltas and queue-drain timing. |
| `uv run python scripts/perf_report.py` | Rebuilds `BASELINE.json` / `RESULTS_SUMMARY.json` and prints the comparison tables. |
| `make observability` | Prometheus (127.0.0.1:9091) and Grafana (127.0.0.1:3001) with the "UniFinOps performance" dashboard. |

k6 scripts (`loadtests/k6/`): `smoke.js`, `read_mix.js`, `workflow_submit.js` (`WORKFLOW=wf1|wf2|wf3|mix`,
`MODE=new|replay`), `spike.js`, `capacity.js`. All take `BASE_URL` and the SYNTHETIC demo tokens
`TOKEN_AP`, `TOKEN_DA`, `TOKEN_FA`, `TOKEN_AU` from the environment (`perf_steps.py` reads them from
`data/synthetic/users.json` and never prints them). New submissions always use unique
`Idempotency-Key` values; replays are measured separately (`MODE=replay`).

**Only run these against an isolated UniFinOps stack you control.** Never against a shared,
university, public or production endpoint, and never against a third-party LLM API.

### Profiles

| Profile | Script | Where | Status |
|---|---|---|---|
| Smoke 5 VUs | `smoke.js` | CI and local | Run (CI job "Performance smoke (k6, mocked LLM)") |
| Baseline 10/25/50/100 VUs | `read_mix.js`, `workflow_submit.js` | laptop | Run |
| Intermediate 250 VUs | `read_mix.js` | laptop | Run (reads). 500 and 1,000 VUs: NOT RUN on the laptop (load generator and target share one host) |
| Spike 10 -> 200 VUs, hold, recover | `spike.js` (queued mode, fire-and-forget) | laptop | Run |
| Spike 10 -> 5,000 VUs over 60 s, hold 5 min | `spike.js PEAK_VUS=5000 CONFIRM_ISOLATED_STAGING=yes` | staging only | **NOT RUN / NOT VERIFIED** |
| Capacity 1k / 5k / 10k VUs, 10-30 s think time | `capacity.js PROFILE=1k|5k|10k CONFIRM_ISOLATED_STAGING=yes` | staging only | **NOT RUN / NOT VERIFIED** |
| Constant arrival rate (explicit RPS) | `capacity.js EXECUTOR=arrival RATE=250` | staging only | **NOT RUN / NOT VERIFIED** |

`capacity.js` request mix per iteration: 98% reads (`/me`, `/runs`, `/approvals`, `/runs/{id}`,
`/audit/{id}` in rotation) and 2% workflow submissions (WF1 50%, WF2 35%, WF3 15%). With 10-30 s
think time (mean 20 s), 5,000 VUs offer about 250 requests/s and 10,000 VUs about 500 requests/s,
plus job polling. `spike.js` and `capacity.js` refuse more than 500 VUs without
`CONFIRM_ISOLATED_STAGING=yes`.

### Provisional SLOs (targets, not claims)

| Path | Target at the declared rated load |
|---|---|
| Light reads (`/health`, `/me`, list/status reads) | p95 <= 300 ms, p99 <= 1,000 ms |
| Queued submission acknowledgement (202) | p95 <= 500 ms, p99 <= 1,500 ms |
| HTTP 5xx + timeouts | <= 0.1% |
| Queue | drains to normal within the documented recovery window after a spike; no job lost |
| End-to-end workflow | provider-specific; no number is set until a live provider is measured |

Admission refusals (503 with `Retry-After`) and per-user limits (429) are deliberate backpressure.
They are reported separately from failures, but k6 counts them in `http_req_failed`.

## 3. What was changed and why (details and numbers: `reports/performance/OPTIMIZATION_RESULTS.md`)

1. **Thread-pool / connection-pool deadlock (measured).** Sync endpoints run in AnyIO's 40-thread
   pool while the default SQLAlchemy pool held 15 connections, so at 100 VUs requests that held a
   connection could not get a thread back to finish: the API fell to about 1% CPU, all connections
   sat "idle in transaction", and requests failed after the 30 s pool timeout. Fix: per-process
   **admission control** (`API_MAX_INFLIGHT`, default = pool capacity) in an ASGI middleware that
   waits in the event loop (no thread, no connection) and returns 503 + `Retry-After` after
   `API_ADMISSION_TIMEOUT_S`; the thread pool is sized above the admission limit; pool timeout 10 s.
   Health and metrics are exempt.
2. **Unbounded approvals list (measured).** `GET /approvals` returned every pending packet (12.7 MB
   at about 3,000 approvals). Now paged: `limit` (default 50, max 200) and `offset`, newest first.
   The dashboard asks for the newest 200 and says so on screen.
3. **Configurable server processes and pools.** `API_WORKERS` (default 2) with Prometheus
   multi-process metrics on tmpfs; `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_S`,
   `DB_POOL_RECYCLE_S`, `DB_POOL_PRE_PING`, `DB_STATEMENT_TIMEOUT_MS` (30 s),
   `DB_IDLE_IN_TRANSACTION_TIMEOUT_MS` (off by default, see section 4) are validated settings. One engine
   per URL per process (a duplicate cache key previously allowed two pools).
4. **Workflow-scoped memoization (measured).** Reference reads that no workflow writes (vendors,
   funds, POs, GRNs, budgets, ledger, requisitions) are memoized for one request or job and returned
   as deep copies; invoice reads are never memoized. SQL statements per run: WF1 132 -> 99,
   WF2 93 -> 71, WF3 342 -> 296; outcomes unchanged.
5. **Durable queued execution (measured need).** Inline workflows hold a request slot, a thread and
   a DB connection for the whole run. With a slow model (simulated) this turns into 503s and
   multi-second acknowledgements. `WORKFLOW_EXECUTION_MODE=queued` stores a job and returns 202
   (section 4). Inline stays the default for development, tests and the demo.
6. **Commit before respond (found under load).** FastAPI 0.165 runs a yield dependency's exit after
   the response is sent, so a client could get 200/202 before the commit (and poll a job that was
   not committed yet; 4 such 404s were observed). The session dependency now uses
   `scope="function"`: the commit happens, or fails with 500, before the response.
7. **Provider protection.** Every live model call goes through a per-process, per-model guard:
   bounded concurrency (`LLM_MAX_CONCURRENCY`, acquire deadline `LLM_ACQUIRE_TIMEOUT_S`), bounded
   retries with exponential backoff and full jitter for retryable errors only (`LLM_MAX_RETRIES`,
   default 1), and a circuit breaker (`LLM_CIRCUIT_FAILURES`, `LLM_CIRCUIT_RESET_S`). Every refusal
   raises, the agent loop records `llm_error`, and the workflow fails closed
   (`needs_more_information`); nothing becomes more permissive.
8. **Instrumentation.** Prometheus metrics (section 6) and `/health/live` and `/health/ready`.

Measured and deliberately **not** changed: the tool registry and embedder are built per request,
but cost 0.012 ms and 0.002 ms; the anomaly model is already cached per version with its SHA-256
verified at load; all hot SQL already uses an index or runs in 1-3 ms (two list indexes were added
for growth, see `reports/performance/raw/`). Audit events are still flushed one by one, about 39 per
WF1 run, to keep their order guarantee simple; batching them is a possible next step. Agent stages
are not parallelized (section 7).

## 4. Queued execution (transactional outbox on PostgreSQL)

```
POST /wf1/invoices --> validate role + PDF --> one transaction:
        stored_documents (PDF by SHA-256) + workflow_jobs (status queued) --> commit --> 202 + /jobs/{id}
worker --> claim: UPDATE ... WHERE id = (SELECT ... FOR UPDATE SKIP LOCKED) (short transaction)
       --> one transaction: run WF1-WF3 (runs, approvals, audit rows)
                            + fenced completion (status running AND locked_by = me) --> commit
GET /jobs/{id} --> queued | running | succeeded (+ result_url /runs/{run_id}) | dead
```

- **Why PostgreSQL, not Redis/Celery:** PostgreSQL is already the source of truth, and CLAUDE.md
  excludes Redis. A job row commits atomically with the request and its document, so a run cannot
  be lost between commit and publish (there is no separate publish).
- **At-least-once, no duplicate side effects:** the run's `idempotency_key` and the approval's
  `idempotency_key` are unique, and completion is fenced by the lease holder. A worker that lost its
  lease, or that races another worker, rolls back its whole transaction (integration-tested).
- **Retries:** bounded (`JOB_MAX_ATTEMPTS`, default 3) with exponential backoff and full jitter;
  permanent errors (missing document, unknown requisition, as-of mismatch) are dead-lettered at once.
  Only the exception type is stored.
- **Crash recovery:** a job whose lease (`JOB_LEASE_S`, default 300 s, longer than the 120 s
  workflow budget) expires is requeued or dead-lettered by any worker's reaper.
- **Backpressure:** 503 when `QUEUE_MAX_DEPTH` active jobs exist; 429 when one user has
  `QUEUE_MAX_PER_USER` active jobs (fairness: one user cannot take all worker or model capacity).
- **Workers:** `python -m workflows.worker` (`make worker`, compose profile `queue`). Each job
  thread opens its own sessions; no Session crosses threads or the queue. SIGTERM stops new claims
  and lets running jobs finish (`--check` heartbeat for health checks). Cancellation is not supported.
- **Known trade-off:** the worker keeps one DB connection and transaction open for the whole
  workflow, including model calls. This keeps a run all-or-nothing (no half-written audit trail).
  It is bounded by worker concurrency and counted in the connection budget. Splitting workflows
  into per-stage transactions is future work. If `DB_IDLE_IN_TRANSACTION_TIMEOUT_MS` is set, it
  must exceed the workflow time budget.
- **Shared documents:** queued mode requires `DOCUMENT_STORE=postgres` (settings refuse otherwise),
  so every API replica and worker reads the same uploads. For production, an S3-compatible store
  (MinIO locally) with the DB holding only the SHA-256 reference is the next step; it was not built
  here.

## 5. Connection budget

```
total = API replicas x API_WORKERS x (DB_POOL_SIZE + DB_MAX_OVERFLOW)
      + worker replicas x min(WORKER_CONCURRENCY + 1, worker pool capacity)
      + admin reserve (migrations, psql, readiness probes, metrics scrapes)
```

`backend.config.connection_budget()` implements it (unit-tested). Examples:

| Deployment | Calculation | Total | Fits |
|---|---|---|---|
| Compose default (1 API container, 2 processes) | 1 x 2 x 10 + 0 + 5 | 25 | PostgreSQL default 100 |
| Compose queued, measured (2 processes, 3 workers x 2 threads) | 1 x 2 x 10 + 3 x 3 + 5 | 34 | 100 |
| Kubernetes template at max scale (12 API pods x 1 process, 10 workers x 4) | 12 x 1 x 10 + 10 x 5 + 5 | 175 | needs PgBouncer or max_connections >= 250 |

Uvicorn worker sizing: start with `API_WORKERS` = CPU cores available to the container (measured:
two processes in a 2-CPU container kept the CPU busy). Then cap it so that the total above stays
below about 80% of the database or pooler limit. Do not set workers to the host's core count.

**PgBouncer (evaluated, not added).** It becomes necessary when the total above exceeds what one
PostgreSQL server should hold (a few hundred connections). Caveats for transaction pooling with
this code:
- psycopg 3 server-side prepared statements must be disabled (`prepare_threshold=None` in
  `connect_args`, or PgBouncer >= 1.21 with `max_prepared_statements`);
- startup `options` such as `-c statement_timeout` are not forwarded, so set it with
  `ALTER ROLE ... SET statement_timeout`;
- `SET LOCAL`, `FOR UPDATE SKIP LOCKED` and the transaction-per-request pattern are compatible;
- session-level state (advisory locks, `SET` without `LOCAL`, `LISTEN`) must not be used.

It was not added locally because the measured stack needs about 34 connections, and adding it
without a multi-replica test would be untested infrastructure.

**One PostgreSQL primary is a hard limit for writes.** Each WF1 run writes about 60 rows (run,
invoice, approval, about 39 audit events) in one transaction. Read replicas help only reporting and
list reads, not the write path. Beyond one primary: managed PostgreSQL with more CPU/IOPS, audit
table partitioning by month, and eventually splitting the audit store.

## 6. Observability

| Metric | Labels | Use |
|---|---|---|
| `unifinops_http_requests_total`, `unifinops_http_request_duration_seconds` | method, route template, status class | API RPS, p95 by route |
| `unifinops_http_inflight_requests`, `unifinops_http_admission_wait_seconds`, `unifinops_http_rejected_total` | reason | saturation, admission backpressure |
| `unifinops_db_pool_checked_out`, `unifinops_db_pool_wait_seconds`, `unifinops_db_pool_events_total` | event (connect, checkout, checkin, invalidate, timeout) | pool pressure and leaks |
| `unifinops_stage_duration_seconds` | stage (auth, pdf_parse, rag_embed, rag_vector_query, rag_fulltext_query, llm_call, tool_call, agent, workflow_state, workflow_total, approval_persist), detail (code-defined name) | API vs workflow vs model vs tool time |
| `unifinops_llm_call_duration_seconds`, `unifinops_llm_inflight_calls`, `unifinops_llm_events_total`, `unifinops_llm_tokens_total` | model, outcome or event | provider latency, retries, rate limits, circuit, concurrency refusals |
| `unifinops_queue_jobs`, `unifinops_queue_oldest_queued_age_seconds` | status | queue depth and age (read from PostgreSQL at scrape time) |
| `unifinops_jobs_total`, `unifinops_job_queue_wait_seconds`, `unifinops_job_execution_seconds` | workflow, event | throughput, queue wait vs execution |

Labels never contain user, run, invoice or correlation ids, tokens, prompts, amounts or document
text. Route labels are templates, details must match a short identifier pattern and come from a
capped set (`tests/unit/perf_tests/test_observability.py`). `/metrics` belongs on the internal
network; set `METRICS_ENABLED=false` to turn it off. Liveness never touches the database;
readiness opens one unpooled connection with a 2 s timeout.

## 7. Agent latency on the critical path

WF1 runs six agents in series (Intake, Reconciliation, Budget, Risk, Policy, Briefing); in the mock
run there are about 20 model calls per WF1. With a live model, the critical path is roughly
`20 x model latency`. Independent stages exist: Reconciliation, Budget, Risk and Policy depend only
on the extracted invoice and the deterministic findings. Running them in parallel would need one
session per task, immutable pre-collected evidence, and deterministic ordering of their audit
events. That is a larger change to the audit and transaction design, so it was **not** done here.
No agent was removed or skipped, and no LLM output or financial decision is cached.

## 8. Frontend capacity

The Streamlit dashboard is a reviewer demo. Each browser session keeps a Python session and a
websocket on the Streamlit server. Single-session page times and API calls per page are measured
(`make ui-perf`, `docs/PERFORMANCE_REPORT.md` §6); multi-user dashboard load has **not** been
tested, and the 5k-10k targets in this document apply only to the API and worker architecture. For production, the recommended path is a
stateless Next.js/React frontend served from a CDN, calling the same FastAPI endpoints and polling
`/jobs/{id}`, with server-side sessions in the identity provider rather than in the UI process.
This was not built in this pass.

## 9. Scale-out reference topology (not deployed)

```
CDN / WAF / load balancer
        |
Stateless FastAPI replicas (1 process per pod, bounded pools, admission control)
        |                                  \
PgBouncer -> PostgreSQL primary             workflow_jobs (outbox + queue in PostgreSQL)
        ^                                          |
stored_documents (or S3-compatible store)   worker replicas (bounded threads, provider guard)
                                                   |
                                    LLM provider (RPM/TPM/concurrency quota)
Prometheus / Grafana scrape the API (/metrics) and workers (:9101)
```

- **API replicas** scale on CPU (target 60%) and on admitted in-flight requests per pod (needs a
  metrics adapter). Minimum 3 for warm capacity, maximum set by the connection budget, scale-down
  stabilization 5 min, `preStop` drain 10 s, graceful shutdown 30 s.
- **Workers** scale on queue depth (about 20 queued jobs per replica) and oldest-job age
  (> 60 s). The maximum is the smaller of:
  - the provider quota: `max replicas x LLM_MAX_CONCURRENCY <= the provider's concurrent-request
    quota`, and requests per minute below RPM with headroom;
  - the database connection budget.
- **Per-user and per-endpoint limits:** 429 for per-user active jobs in the app. Request-rate
  limits per user or tenant belong at the edge (WAF or ingress), keyed by the authenticated subject.
- **Degradation:**
  - Model provider down: the circuit opens and workflows end as `needs_more_information`.
  - Database down: readiness fails, replicas leave rotation, workers back off.
  - Queue full: 503 with `Retry-After`.
  - Object storage (if added): fail closed on submit.
- Templates: `deploy/k8s/` (ILLUSTRATIVE, not deployed). Runbook: `docs/SCALING_RUNBOOK.md`.

## 10. Capacity assumptions (estimates; none of these were measured at scale)

| Item | Estimate | Basis |
|---|---|---|
| API reads per CPU core | about 100-120 req/s for the read mix | measured on the laptop (2 processes, 2 CPUs) |
| 5,000 VUs, 20 s mean think time | about 250 req/s plus polling, so about 3-4 API pods of 1 CPU at 60% target, with 2x headroom: 6-8 | extrapolated, NOT VERIFIED |
| 10,000 VUs | about 500 req/s, so 6-8 pods, with headroom: 12 | extrapolated, NOT VERIFIED |
| Workers (mock LLM) | about 0.7-1.5 mixed jobs/s per 1-CPU worker | measured (laptop, 3 workers, 2 threads each) |
| Workers (live LLM) | concurrency-bound: jobs/s ~ (replicas x LLM_MAX_CONCURRENCY) / (calls per job x call latency) | formula only; no live provider measured |
| PostgreSQL | 4 vCPU / 16 GB managed instance behind PgBouncer (max_client_conn 200, pool 60) | estimate |
| Load generator | separate machine, about 1 vCPU per 1,000-2,000 VUs with think time | k6 guidance, estimate |
| Provider quotas | must cover the worker fleet's concurrency x calls per job; unknown | to be set per provider |
