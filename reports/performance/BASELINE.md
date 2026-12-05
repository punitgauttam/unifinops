# Performance Baseline (before any change)

SYNTHETIC data only. Mocked LLM (`mock-llm-v1`); **no live model was called**. Every number below
was measured on one developer laptop where k6, the API and PostgreSQL share the host, so absolute
values are environment-specific. Machine-readable copy: `BASELINE.json`. Raw k6 summaries and
per-step CSV/JSON: `loadtest_results/baseline/`.

## Environment

| Item | Value |
|---|---|
| Commit | `ce9c1c5b97196047cbae4cd448660c7b4fbc050d` (main, unchanged) |
| Host | Intel Core i5-1240P (16 logical CPUs), 15.7 GiB RAM, Windows 11 + Docker Desktop (Linux VM 16 vCPU / 7.6 GiB) |
| API | `uvicorn backend.main:app`, **one process**, sync FastAPI endpoints (AnyIO thread pool, 40 threads); container limited to 2 CPUs / 2 GiB |
| DB pool | SQLAlchemy defaults: `pool_size` 5, `max_overflow` 10 (15 connections), `pool_timeout` 30 s |
| PostgreSQL | pgvector/pgvector:pg16 (16.16), `max_connections` 100, `shared_buffers` 128 MB |
| Load generator | grafana/k6 v2.4.0 in Docker on the compose network (`--cpus 4`) |
| Dataset | seed 42, sha256 `cc6c4aa0...`, as-of 2026-03-31; 160 invoices, 183 POs, 30 vendors, 12 funds, 44 policy chunks |
| Workflows | inline (the HTTP request runs the whole workflow) |

## Gates before any change

`make check` 259 passed (coverage 83.98%), `make test-integration` 53 passed, `make eval` 7 passed
with EVAL GATE PASS, `make drift` PASS, `make reproduce` PASS, `make security` clean.

## How it was measured

`scripts/perf_steps.py` runs one k6 script per step (30 s, no think time), and samples:
- container CPU and memory (`docker stats`, CPU % is of one core, so 200% = the 2-CPU limit);
- PostgreSQL connections by state (`pg_stat_activity`).

Each step's raw k6 summary is kept. "k6 exit 99" in the raw files means a k6 threshold (the
provisional SLO) was crossed. It does not mean the run failed.

- `read_mix.js`: `/health`, `/me`, `/runs`, `/runs/{id}`, `/approvals`, `/audit/{id}` in rotation
  with the four SYNTHETIC demo roles.
- `workflow_submit.js`: new WF1, WF2 or WF3 submissions with unique idempotency keys (inline: the
  HTTP latency *is* the workflow latency). `MODE=replay` re-sends existing keys (a separate test).

## Results

### Read mix (requests/s; latency in ms)

| VUs | req/s | errors | p50 | p95 | p99 | max | API CPU avg | DB conns (idle in tx) |
|---|---|---|---|---|---|---|---|---|
| 1 | 207 | 0% | 4 | 7 | 10 | 189 | 73% | 3 (1) |
| 5 | 232 | 0% | 22 | 32 | 42 | 146 | 102% | 8 (5) |
| 10 | 213 | 0% | 48 | 72 | 157 | 240 | 115% | 14 (8) |
| 25 | 187 | 0% | 127 | 253 | 352 | 528 | 103% | 16 (13) |
| 50 | 207 | 0% | 257 | 456 | 612 | 1,114 | 116% | 16 (14) |
| 100 | **7.7** | **12%** | 437 | **30,311** | 30,381 | 30,414 | **1%** | 16 (15) |
| 250 | not run (collapse at 100) | | | | | | | |

### Inline workflow submissions (workflows/s = completed runs/s; latency in ms)

| Workflow | VUs | runs/s | errors | p50 | p95 | p99 | server workflow p95 |
|---|---|---|---|---|---|---|---|
| WF1 | 1 | 6.9 | 0% | 139 | 172 | 182 | 158 |
| WF1 | 10 | 5.7 | 0% | 1,757 | 1,954 | 2,036 | 1,812 |
| WF1 | 50 | 5.8 | 0% | 8,640 | 9,959 | 13,261 | 2,508 |
| WF2 | 1 | 11.9 | 0% | 81 | 103 | 117 | 93 |
| WF2 | 10 | 9.1 | 0% | 1,035 | 1,443 | 1,564 | 1,285 |
| WF2 | 50 | 9.6 | 0% | 5,180 | 6,391 | 8,950 | 1,386 |
| WF3 | 1 | 1.66 | 0% | 596 | 709 | 715 | 694 |
| WF3 | 10 | 1.18 | 0% | 8,427 | 8,599 | 8,627 | 8,470 |
| WF3 | 25 | 1.16 | 0% | 20,654 | 26,379 | 26,424 | 13,188 |

All steps (1, 5, 10, 25, 50): `loadtest_results/baseline/workflow_submit_wf*_steps.csv`. With more
VUs, the throughput stays flat and the latency grows linearly. The API process sits at about 115%
CPU (one Python process, so one core plus I/O threads).

### Idempotent replay (10 VUs)

89 req/s, p50 65 ms, p95 110 ms. Replays return the stored run, so no new rows are written.

### Grown dataset (3,145 runs, 2,953 pending approvals, after the load above)

| VUs | req/s | p50 | p95 | p99 | API memory max |
|---|---|---|---|---|---|
| 10 | 11.1 | 62 | 4,928 | 6,516 | 572 MiB |
| 25 | 10.3 | 334 | 10,870 | 14,899 | 853 MiB |

`GET /approvals` returned every pending packet: median 4.4 s, p95 6.6 s, **12.7 MB** per response.

### SQL and code profile

| Item | Observation |
|---|---|
| SQL statements per run | WF1 132, WF2 93, WF3 342 (vendor, fund, PO and budget rows re-read by several agents) |
| `EXPLAIN` hot queries | runs and approvals lists: sequential scan + top-N sort, 2-3 ms at about 3,000 rows. Audit by correlation id and token lookup: index scans. `raw/explain_before.txt` |
| Tool registry build | 0.012 ms per request |
| Embedder build / one embedding | 0.002 ms / 0.35 ms |
| Anomaly model | already loaded once per version (`lru_cache`, SHA-256 checked) |

## Bottlenecks identified

1. **Thread-pool vs connection-pool deadlock (100 VUs).** Up to 40 requests ran in parallel
   threads but only 15 DB connections existed. Sync dependencies keep a connection while waiting
   for a thread to clean up. At 100 VUs the API dropped to 1% CPU, all 15 connections sat
   "idle in transaction", and the log showed "QueuePool limit of size 5 overflow 10 reached" 28
   times. Requests waited out the 30 s pool timeout.
2. **One process per container.** Throughput was flat at about 200 req/s and the API never used
   more than about 1.2 of its 2 CPUs.
3. **Unbounded `/approvals`.** Response size grows with every run (12.7 MB at about 3,000 pending).
   This collapsed the read mix to 11 req/s.
4. **Inline workflows hold a request slot for the whole run.** Latency grows linearly with
   concurrency, and the API's capacity for reads is consumed by workflows. With a real model, each
   run would hold a thread and a DB connection for many seconds.
5. **Repeated reference reads** inside one workflow (about 25% of SQL statements).

Fixes and their measured effect: `OPTIMIZATION_RESULTS.md`.
