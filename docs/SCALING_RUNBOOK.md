# Scaling Runbook (traffic spikes and degradation)

UniFinOps is an academic prototype on SYNTHETIC data. This runbook describes how an operator would
handle a spike on the reference topology in `docs/PERFORMANCE_AND_SCALING.md`. The local measured
spike was 10 -> 200 VUs. The 5,000 and 10,000 VU spikes are **NOT RUN / NOT VERIFIED**. The
Kubernetes templates in `deploy/k8s/` are illustrative and were never deployed.

## Signals to watch (Grafana "UniFinOps performance", or `/metrics` directly)

| Signal | Metric | Normal | Act when |
|---|---|---|---|
| API latency | p95 of `unifinops_http_request_duration_seconds` by route | reads < 300 ms | p95 > 300 ms for 5 min |
| Admission refusals | `rate(unifinops_http_rejected_total[1m])` | 0 | > 1% of requests |
| DB pool pressure | `unifinops_db_pool_wait_seconds` p95, pool `timeout` events | < 10 ms, 0 | p95 > 100 ms or any timeout |
| Queue depth | `unifinops_queue_jobs{status="queued"}` | < 20 per worker | growing for 5 min |
| Queue age | `unifinops_queue_oldest_queued_age_seconds` | < 60 s | > 300 s |
| Dead letters | `unifinops_queue_jobs{status="dead"}` | 0 | any increase |
| Provider | `unifinops_llm_events_total{event=~"rate_limited|circuit_open|concurrency_timeout"}` | 0 | any sustained rate |
| Database | CPU, connections (`pg_stat_activity`), lock waits | < 70% CPU, < 80% of the connection budget | above either |

## Before an expected spike (for example, month-end close)

1. Check the connection budget (`backend.config.connection_budget`) for the planned maximum number
   of replicas, and confirm it stays below 80% of PostgreSQL or PgBouncer capacity.
2. Raise the API minimum replicas (warm capacity) one hour before. Do not raise the worker maximum
   above the provider quota: `worker replicas x LLM_MAX_CONCURRENCY <= the provider's concurrent
   request quota`.
3. Confirm `/health/ready` passes on every replica, and that the queue is empty with 0 dead jobs.
4. Review `QUEUE_MAX_DEPTH` and `QUEUE_MAX_PER_USER`. Do not raise them just to avoid 429/503;
   these limits protect the database and the model provider.

## During a spike

1. **Reads slow, CPU high on the API:** let the API autoscaler add replicas (CPU target 60%). If it
   is already at its maximum, accept 503 + `Retry-After` from admission control. Do not raise
   `API_MAX_INFLIGHT` above the DB pool capacity, which brings back the pool deadlock.
2. **Queue growing:** let workers scale on depth and age. If workers are at their maximum and the
   provider is the limit (`llm_inflight` at the cap, `concurrency_timeout` events), the queue is
   doing its job: submissions are acknowledged and processed in order. Tell reviewers about the
   expected delay, and do not add workers beyond the provider quota.
3. **Pool timeouts or DB CPU > 80%:** scale **down** API or worker maximums, not up. Look for a slow
   query in `pg_stat_statements`. Readiness removes replicas that cannot reach the database.
4. **Provider rate limits or circuit open:** workflows end as `needs_more_information` (fail
   closed). Do not raise retry counts. Wait for `LLM_CIRCUIT_RESET_S`, then watch the half-open
   trial. Affected runs can be resubmitted later with a **new** idempotency key. Reusing the old key
   returns the stored outcome.
5. **Never** disable authentication, audit logging, idempotency, tool allowlists, workflow limits
   or human approval to recover throughput.

## After the spike (cooldown)

1. The scale-down stabilization window (5 min for the API; KEDA cooldown for workers) avoids
   flapping. Workers stop claiming on SIGTERM and finish running jobs (grace period > workflow
   budget).
2. Confirm the queue drained (`queued` = 0, oldest age = 0) and check `dead`. A dead job keeps only
   the exception type in `last_error`. Investigate through the audit trail, then resubmit
   deliberately. There is no automatic resurrection of dead jobs.
3. Record the peak request rate, the queue peak and the drain time, and compare them with
   `reports/performance/OPTIMIZATION_RESULTS.md`.

## Failure modes and what the system does

| Failure | Behaviour |
|---|---|
| Worker crashes mid-job | Its transaction rolls back; the lease expires; the reaper requeues the job (or dead-letters it after `JOB_MAX_ATTEMPTS`). No partial run, approval or audit rows. |
| Two workers run the same job (lease lost) | Fenced completion plus unique idempotency keys: one commits, the other rolls back. |
| API replica dies after commit, before responding | The job or run is committed; the client retries with the same idempotency key and gets the same job or run. |
| Database unavailable | `/health/ready` returns 503, replicas leave rotation, workers log and retry polling. |
| Queue full | 503 with `Retry-After: 5`; per-user limit gives 429. |
| Model provider slow | The concurrency cap and acquire deadline bound waiting; the job fails closed when exceeded. |
| Uploads on a replica that died | Queued mode stores the PDF in PostgreSQL with the job, so any worker can read it. |

## Commands

```bash
make stack-queued                    # API + PostgreSQL + one worker (compose profile "queue")
docker compose --profile queue up -d --scale worker=3 --no-build
make observability                   # Prometheus 127.0.0.1:9091, Grafana 127.0.0.1:3001
make perf-smoke                      # 5-VU k6 smoke against the local stack
```

Run k6 spike or capacity profiles only against an isolated stack you control, with
`CONFIRM_ISOLATED_STAGING=yes`, from a separate load-generator machine.
