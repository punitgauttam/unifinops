# Observability

Metrics, logs, the audit trail and the dashboard pages that show them. SYNTHETIC data only. Code:
`backend/observability.py`, `backend/logging_setup.py`, `backend/audit.py`.

## Three sources, three questions

| Source | Answers | Where |
|---|---|---|
| Prometheus metrics | How is the system behaving in aggregate (rates, latency, saturation)? | `GET /metrics` on each API process (port 8000) and worker (port 9101) |
| JSON logs | What happened around one request or job, and why did it fail? | Container stdout |
| Audit events | What did each actor (agent, orchestrator, human) do to one record? | `audit_events` table, `GET /audit/{correlation_id}`, dashboard *Audit trail* |

## Metrics

All names start with `unifinops_`. Labels are bounded by construction: route templates (never
raw paths), status classes, fixed stage and outcome sets, and code-defined identifiers (workflow,
agent, tool, model) that must match a short pattern; anything else becomes `other`. User ids,
run, job, invoice and correlation ids, tokens, prompts, document text and amounts are never labels
(tested in `tests/unit/perf_tests/test_observability.py` and
`tests/integration/test_ops_and_knowledge.py`).

| Area | Metric | Labels |
|---|---|---|
| HTTP | `http_requests_total` | method, route, status_class |
| | `http_request_duration_seconds` (histogram) | method, route |
| | `http_inflight_requests`, `http_admission_wait_seconds` | none |
| | `http_rejected_total` | reason (`busy`, `too_large`) |
| Workflow | `workflow_runs_total` | workflow, mode (`inline`/`queued`), outcome (`ready_for_human_review`, `needs_more_information`, `blocked`, `reused`, `error`) |
| | `stage_duration_seconds` (histogram) | stage, detail: stages `auth`, `db_session_acquire`, `pdf_parse`, `rag_embed`, `rag_vector_query`, `rag_fulltext_query`, `rag_retrieve`, `llm_call`, `tool_call`, `agent`, `workflow_state`, `workflow_total`, `queue_wait`, `job_execution`, `approval_persist` |
| Queue | `jobs_total` | workflow, event (`enqueued`, `started`, `succeeded`, `retried`, `dead`, `lease_lost`, `rejected_queue_full`, `rejected_user_limit`, `duplicate_*`, `reaped_requeued`, `reaped_dead`) |
| | `job_queue_wait_seconds`, `job_execution_seconds`, `job_end_to_end_seconds` (histograms) | workflow |
| | `queue_jobs` (gauge, read from PostgreSQL at scrape time), `queue_oldest_queued_age_seconds` | status |
| Agents | `tool_calls_total` | tool, outcome (`ok`, `error`, `rejected`, `invalid_arguments`) |
| RAG | `rag_retrieved_chunks` (histogram) | none |
| LLM | `llm_call_duration_seconds` | model, outcome |
| | `llm_inflight_calls` | model |
| | `llm_events_total` | model, event (`retry`, `circuit_open`, `concurrency_refused`, and the error category: `timeout`, `rate_limited`, …) |
| | `llm_tokens_total` | model, kind (`prompt`, `completion`) |
| Database | `db_pool_checked_out`, `db_pool_wait_seconds` | none |
| | `db_pool_events_total` | event (`connect`, `checkout`, `checkin`, `timeout`, `invalidate`, `queue_metrics_error`) |
| | `db_query_duration_seconds` (histogram, every SQL statement) | none |

The mocked LLM records no provider latency or tokens, so those panels stay empty in CI and in the
demo. The dashboard shows "unavailable", never zero, for a metric that has no samples.

Multi-process API servers (`uvicorn --workers N`) need `PROMETHEUS_MULTIPROC_DIR` (the compose
file mounts a tmpfs there); `/metrics` then aggregates every process. Workers are single-process
and expose the default registry on `WORKER_METRICS_PORT`.

`/metrics` is unauthenticated. Keep it on the internal network: compose binds every port to
127.0.0.1, and a real deployment should restrict it with a network policy (see
`docs/KNOWN_LIMITATIONS.md`).

## Prometheus and Grafana

`make observability` starts Prometheus (`127.0.0.1:9091`) and Grafana (`127.0.0.1:3001`,
anonymous read-only viewer, local only). Prometheus discovers targets through Docker DNS
(`deploy/observability/prometheus.yml`): job `unifinops-api` (`api`, `api-replica` on 8000) and
job `unifinops-worker` (every `worker` replica on 9101), so scaled replicas are scraped without
config changes.

Dashboard `deploy/observability/grafana/dashboards/unifinops.json` (provisioned):

| # | Panel |
|---|---|
| 1 | API latency p95 by route |
| 2 | Requests/s by status class |
| 3 | In-flight requests and admission refusals |
| 4 | DB pool: checked out, wait p95, timeouts |
| 5 | Queue depth and oldest queued job age |
| 6 | Queue wait vs execution p95 |
| 7 | LLM provider latency p95 and events |
| 8 | Stage p95 (workflow total, agent, model call, tool call, RAG) |
| 9 | Workflow outcomes/s |
| 10 | Queued job end-to-end p95 |
| 11 | Job events/s |
| 12 | Agent tool calls/s by outcome |
| 13 | RAG retrieval p95 and chunks returned |
| 14 | SQL statement duration p95/p99 and statements/s |
| 15 | LLM tokens/s by kind |
| 16 | Worker CPU and memory |

`tests/unit/perf_tests/test_grafana_dashboard.py` fails if a panel queries a metric the code does
not export.

## Logs

One JSON object per line:

```json
{"ts": "2026-12-06T10:15:02.114+00:00", "level": "INFO", "logger": "unifinops.worker",
 "message": "job_succeeded job_id=… workflow=WF2 run_id=…", "correlation_id": "…"}
```

`correlation_id` is:

1. the workflow run's correlation id while a run executes (the same value as its audit events and
   `GET /audit/{correlation_id}`);
2. `job:<job id>` while a worker handles a job, before the run starts;
3. otherwise the HTTP request id. The API reads `X-Request-ID` if it is 1-64 plain characters
   (letters, digits, `._:-`), otherwise generates one, and returns it in the `X-Request-ID`
   response header.

Rules: no tokens, no document or invoice text, no prompts, no exception messages (only the
exception type, as `error_type`), no amounts. Requests that fail with 5xx or take 2 s or longer are
logged with the route template, status and duration only.

## Audit trail

`audit_events` is append-only: a database trigger rejects UPDATE, DELETE and TRUNCATE. Events
cover state transitions, tool calls (name, argument summary, result status), agent results, risk
scores with model version, artifact hash and feature snapshot, and human decisions, recorded
separately from agent recommendations. Agent reasoning text is not stored.

## Dashboard pages

- **Overview**: `/ops/summary` aggregates (runs by workflow and outcome, approvals by status, jobs
  by status, workflow latency percentiles) and API readiness.
- **Run details**: execution mode, queue wait, execution time, per-agent latency share and the
  state timeline with offsets from the start (factual fields only).
- **Monitoring**: parsed directly from the API's `/metrics` (request count, 5xx ratio, latency
  percentiles, DB pool, queue, LLM, workflow outcomes). If Prometheus is reachable
  (`UNIFINOPS_PROMETHEUS_URL`, default `http://127.0.0.1:9091`; empty disables it; the reachability probe is cached for 30 s), it also shows the PromQL rates. A metric without samples is "unavailable".
  Note: the dashboard reads one API process's `/metrics`, which covers all of that container's
  processes but not other replicas; Prometheus covers all replicas.

## Health

| Probe | Meaning |
|---|---|
| `GET /health/live` | Event loop answers (no DB). Use for liveness. |
| `GET /health/ready` | PostgreSQL answers in about 2 s; 503 otherwise. Use for readiness and load-balancer rotation. |
| `python -m workflows.healthcheck` (worker) | Heartbeat file updated in the last 30 s. Standard library only, so it starts in milliseconds even under load. |
