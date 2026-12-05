# Optimization Results

SYNTHETIC data. **Mocked LLM** (`mock-llm-v1`) unless a section says "simulated delay". No live
model was called and no live latency was measured. Same laptop and limits as `BASELINE.md`: the
API container is capped at 2 CPUs and 2 GiB, and k6 runs on the same host. The numbers show what
changed on this machine; they are not capacity claims. Raw data: `loadtest_results/`
(`baseline/`, `final-inline/`, `final-queued/`, `sim200-inline/`, `sim200-queued/`, `diag/`).
Summary: `RESULTS_SUMMARY.json` (rebuild with `uv run python scripts/perf_report.py`).

**Not run / not verified:** the 1k, 5k and 10k VU `capacity.js` profiles and the 5,000 VU
`spike.js` profile. They need an isolated staging stack and a separate load generator.

Run-to-run variance on this laptop: 7 repeated 25-VU read-mix runs ranged from 191 to 299 req/s at
similar p95 (`diag/`). Differences under about 20% are noise.

## Bottleneck table

| Component | Observed (baseline) | Root cause | Fix | Result (after) | Remaining constraint |
|---|---|---|---|---|---|
| API thread pool vs DB pool | 100 VUs read mix: 7.7 req/s, 12% errors, p95 30.3 s, API CPU 1%, 15 conns idle in transaction | 40 request threads, 15 connections; sync dependencies hold the connection while waiting for a thread | Admission control per process (limit = pool capacity, 503 + `Retry-After` after 5 s), thread pool > limit, pool timeout 10 s | 100 VUs: 225 req/s, 0 errors, p95 838 ms. 250 VUs: 228 req/s, 0 errors, p95 1.84 s | Above about 25 VUs the API is CPU-bound, so latency grows with load. Needs more replicas |
| API process count | about 115% CPU of a 2-CPU limit; reads flat at about 210 req/s | One Uvicorn process | `API_WORKERS=2`, Prometheus multiprocess metrics on tmpfs | API uses about 195% CPU. Peak 329 req/s at 5 VUs; 207-228 req/s at 25-250 VUs | About 100-120 read req/s per core on this laptop |
| `GET /approvals` | 12.7 MB per response; read mix on the grown dataset 11 req/s, p95 4.9 s (10 VUs) | Unbounded list | `limit` (default 50, max 200) + `offset`; index on (status, requested_at) | Grown dataset (5,280 runs, 4,940 pending): 235 req/s, p95 88 ms (10 VUs) | Offset paging gets slower deep in the list (keyset paging is future work) |
| Repeated reference reads | SQL statements per run: WF1 132, WF2 93, WF3 342 | Several agents re-read the same vendor, fund, PO and budget rows | Memoize immutable reference reads for one workflow (deep copies; never invoices) | WF1 99, WF2 71, WF3 296 | Audit events are still flushed one by one (about 39 per WF1) |
| Inline workflows | WF1 throughput flat at 5.4-6.9 runs/s; p95 at 50 VUs 10 s; reads share the same slots | The HTTP request runs the whole workflow | (a) more processes + memoization; (b) optional queued mode (202 + worker) | (a) WF1 peak 14.1/s, WF2 26.7/s, WF3 3.0/s. (b) see the queued section | Inline latency still grows with concurrency. Use queued mode under load |
| Commit after response | 4 polling 404s observed in a queued test | FastAPI runs a yield dependency's exit after the response is sent | `Depends(get_session, scope="function")` | Commit, or a 500 on failure, happens before any 2xx. Regression test | none |
| Slow model (simulated 200 ms/call) | (not in the baseline: mock only) | Inline holds a slot, thread and connection for the whole run | Queued mode; provider concurrency cap, retries, circuit breaker | WF2 at 50 VUs: inline 55% refused (503), ack p95 8.7 s; queued 0 errors, ack p95 524 ms | End-to-end time is bounded by worker × provider concurrency |
| DB connections | up to 16 used of 100 | | Validated pool settings; connection budget formula | Peak observed 31 (queued: 2 API processes + 3 workers + sampler) | Pool overflow connections are opened and closed under bursts (613 connects in the 5-min spike); raising `DB_POOL_SIZE` trades this for idle connections |

## Read mix (requests/s; latency ms)

| VUs | baseline req/s | baseline p95 | baseline errors | after req/s | after p95 | after p99 | after errors |
|---|---|---|---|---|---|---|---|
| 1 | 207 | 7 | 0% | 198 | 7 | 9 | 0% |
| 5 | 232 | 32 | 0% | 329 | 30 | 54 | 0% |
| 10 | 213 | 72 | 0% | 274 | 76 | 116 | 0% |
| 25 | 187 | 253 | 0% | 207 | 225 | 305 | 0% |
| 50 | 207 | 456 | 0% | 220 | 410 | 566 | 0% |
| 100 | **7.7** | **30,311** | **12%** | 225 | 838 | 1,093 | 0% |
| 250 | not run | | | 228 | 1,845 | 2,009 | 0% |

The read SLO target (p95 ≤ 300 ms) holds up to 25 VUs with no think time on 2 CPUs. With 10-30 s
of think time, one VU sends far fewer requests: about 0.05 req/s instead of about 9 req/s.

## Inline workflows (completed runs/s; latency ms; HTTP latency = workflow latency)

| Workflow | VUs | baseline runs/s | baseline p95 | after runs/s | after p95 | after errors |
|---|---|---|---|---|---|---|
| WF1 | 1 | 6.9 | 172 | 8.1 | 153 | 0% |
| WF1 | 5 | 6.2 | 933 | 14.1 | 565 | 0% |
| WF1 | 50 | 5.8 | 9,959 | 9.1 | 6,638 | 0% |
| WF2 | 1 | 11.9 | 103 | 13.5 | 97 | 0% |
| WF2 | 5 | 10.3 | 622 | 26.7 | 273 | 0% |
| WF2 | 50 | 9.6 | 6,391 | 15.2 | 4,201 | 0% |
| WF3 | 1 | 1.66 | 709 | 2.31 | 503 | 0% |
| WF3 | 5 | 1.17 | 4,970 | 2.99 | 2,378 | 0% |
| WF3 | 25 | 1.16 | 26,379 | 2.3 ok (2.89 incl. 503) | 11,741 | 20% (503 admission refusals) |

All steps are in `final-inline/workflow_submit_wf*_steps.csv`. Throughput peaks at 5 VUs, when
both processes are busy. Above that, extra requests queue for CPU or are refused with 503 rather
than deadlocking. WF3 scans all 12 funds; the WF3 load stopped at 25 VUs because the 5% error
safety limit was crossed by admission refusals, as designed.

**Idempotent replay (10 VUs):** 89 → 159 req/s, p95 110 → 87 ms. Replays add no rows.

## Queued mode (`WORKFLOW_EXECUTION_MODE=queued`, 3 worker containers × 2 threads, 1 CPU each)

Mixed submissions (WF1 50%, WF2 35%, WF3 15%). Each VU submits, then polls `/jobs/{id}` every second
until the job finishes. Request rate includes polling.

| VUs | jobs done/s | ack p95 | queue wait p95 | exec p95 | e2e p50 | e2e p95 | errors | failed jobs |
|---|---|---|---|---|---|---|---|---|
| 1 | 0.39 | 63 | 2,381 | 4,689 | 2,044 | 6,596 | 0% | 0 |
| 5 | 2.88 | 40 | 245 | 2,865 | 1,050 | 3,625 | 0% | 0 |
| 10 | 4.35 | 80 | 320 | 5,933 | 2,036 | 6,458 | 0% | 0 |
| 25 | 2.16 | 324 | 7,058 | 13,933 | 8,253 | 19,781 | 0% | 0 |
| 50 | 3.13 | 605 | 20,007 | 13,710 | 9,267 | 26,633 | 0% | 0 |
| 100 | 2.52 | 1,322 | 34,839 | 10,853 | 29,208 | 42,209 | 0% | 0 |

- Acknowledgement p95 stays ≤ 605 ms up to 50 VUs (SLO target 500 ms is met to 25 VUs) because the
  API only validates and inserts. It is 1.3 s at 100 VUs, where the API shares the laptop's CPU
  with three saturated workers and k6.
- **End-to-end** time grows with queue wait: the three 1-CPU workers run at about 98% CPU. "Jobs
  done/s" counts jobs that finished inside each 30 s window. Total throughput is about 2-4 mixed
  jobs/s, so about 0.7-1.5 per 1-CPU worker. Execution p95 grows above 10 VUs because each worker
  runs 2 threads on 1 CPU.
- Every step drained (queue empty within 8 s of the 100-VU step ending); no dead letters.
- 1-VU step: queue wait p95 2.4 s from a few slow early jobs; the cause was not isolated (12 jobs only).

### Spike (queued, fire-and-forget): 10 → 200 VUs in 60 s, hold 120 s, down 30 s, recover 60 s

90% reads and 10% submissions, 1-3 s think time.
- 16,920 requests, **0 errors**, all checks passed.
- p50 20 ms, p95 139 ms, p99 285 ms. `/me` p95 105 ms, `/runs` p95 147 ms. Ack p95 199 ms.
- 1,657 jobs enqueued (WF1 809, WF2 598, WF3 250) and **1,657 succeeded, 0 dead**. The queue
  drained 257 s after the load ended.
- DB connections peaked at 31; 96% of pool checkouts waited under 5 ms and none over 250 ms.

## Simulated provider delay (`LLM_MOCK_LATENCY_MS=200`, WF2)

Each mocked model call sleeps 200 ms. Measured mean call time was 0.20 s, with about 12 calls per
WF2 run. This is not a measurement of any real model; it shows how the system behaves when calls
are slow.

| VUs | inline runs ok/s | inline p95 | inline errors (503) | queued jobs done/s | queued ack p95 | queued e2e p95 | queued errors |
|---|---|---|---|---|---|---|---|
| 5 | 1.88 | 2,925 | 0% | 1.40 | 152 | 6,262 | 0% |
| 25 | about 3.1 | 8,737 | 12% (14) | 4.19 | 312 | 7,102 | 0% |
| 50 | about 3.2 | 8,659 | 55% (149) | 4.32 | 524 | 12,271 | 0% |

Inline, the API's slots fill with waiting runs and further requests are refused. With 20 DB
connections, 18 sit idle in a transaction. Queued (3 workers × 4 threads), every submission is
acknowledged in about 0.5 s and completes. The worker fleet (12 concurrent runs) sets the end-to-end
time, and the queue absorbs the excess. "Inline runs ok/s" at 25 and 50 VUs is the k6 rate minus
the refused share.

## Changes with no measurable gain (kept for hygiene, not claimed)

- tmpfs for Prometheus multiprocess files: one run reached 299 req/s, but repeats gave 222-235,
  within noise.
- Two list indexes: the plans are 2-3 ms either way at this size. They keep the lists off
  sequential scans as runs grow.

## Correctness under load

- Expected financial outcomes were not changed. The eval gate and all safety and injection tests
  run unchanged.
- No authentication, idempotency, tool allowlist, workflow limit, audit or human-approval step was
  bypassed.
- Every new submission used a unique idempotency key; replays were measured separately.
- No job was lost or duplicated in any queued run: enqueued = succeeded, with 0 dead.

## What is still not verified

- Live-model latency, token cost and provider rate limits: no live model was called in this work.
- The 5k and 10k VU profiles, PgBouncer, multiple API replicas behind a load balancer, and the
  Kubernetes/KEDA templates.
- The Streamlit dashboard under load.
- A separate load-generator machine. k6 shared the CPU with the system under test, so all
  latencies here include that contention.
