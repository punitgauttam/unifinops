# Performance report (final readiness pass)

Measured on 2026-12-06 on one laptop. SYNTHETIC data, **mocked LLM** unless stated. These numbers
describe this machine and this configuration. They are not production capacity claims. Earlier
baseline and optimization work: `reports/performance/OPTIMIZATION_RESULTS.md`; design and
connection budget: `docs/PERFORMANCE_AND_SCALING.md`.

## Environment

| Item | Value |
|---|---|
| Host | Windows 11 laptop, 16 logical CPUs, 16 GB RAM (about 1-3 GB free during the runs) |
| Docker | Docker Desktop (WSL2 VM: 16 CPUs, 7.6 GiB) |
| Stack | `make stack-replicas`: 2 API containers × 2 Uvicorn processes (pool 5+5 each), nginx balancer, 2 queued workers × 4 threads, PostgreSQL 16 + pgvector. Load tests ran with the default `JOB_LEASE_S=300` (it only affects crash recovery); the replica check with 20 s |
| Load generator | k6 (`grafana/k6` container) on the compose network, through the balancer unless stated |
| Raw results | `reports/performance/loadtest_results/final/` (k6 summaries, per-step JSON/CSV with resource samples) |

`k6_exit 99` in the raw files means a latency threshold (p95 < 300 ms) was crossed. That is recorded,
not hidden; it is not an error.

## 1. Approvals, knowledge and summary reads (`ops_mix.js`)

The mix: 35% pending-approvals list (50 packets), 15% approval detail, 10% real approve/reject decisions by
the finance approver (409 when another VU decided first is expected), 20% knowledge search, 10%
`/ops/summary`, 10% run detail. 30 s per step, no think time.

| VUs | req/s | errors | p50 | p95 | p99 | API CPU (each container, avg) | PostgreSQL CPU | DB conns (max) |
|---|---|---|---|---|---|---|---|---|
| 5 | 162 | 0 | 21 ms | 53 ms | 77 ms | 114-118% | 32% | 20 |
| 25 | 168 | 0 | 119 ms | 368 ms | 474 ms | 229% | 65% | 41 |
| 50 | 204 | 0 | 250 ms | 425 ms | 522 ms | 233-255% | 71% | 50 |
| 100 | 192 | 0 | 502 ms | 767 ms | 901 ms | 239-263% | 74% | 51 |
| 250 | 240 | 0 | 844 ms | 1,951 ms | 2,103 ms | about 260% | 83% | 51 |
| 500 | 206 | 0 | 2,351 ms | 3,145 ms | 3,318 ms | about 260% | n/a | 51 |

- **Saturation point:** about 200-240 req/s for this mix. Each API container is CPU-bound (each of its two Python
  processes is near one core) while DB pool wait p95 stays under 100 ms. Past saturation, requests queue: latency rises
  with load, but there were 0 errors up to 500 VUs.
- **Found and fixed during the run:** at 250 VUs the first run had 67% errors. They were nginx-generated 500s from
  nginx's default `worker_connections 512` (each proxied request uses two connections), not API errors.
  `deploy/lb/nginx.conf` now sets 8192. The rerun had 0 errors. The first run's raw files are kept (`ops_mix_lb_*`);
  the rerun is `ops_mix_lb_fixed_*`.

## 2. Queued workflow submission (`workflow_submit.js`, mix of WF1, WF2, WF3)

Each VU submits with a unique key and polls `/jobs/{id}` until the job finishes. 30 s steps; the queue drain is
timed after each step.

| VUs | completed workflows/s | ack p95 | queue wait p95 | execution p95 | end-to-end p95 | failed workflows | backpressure (429) | drain after step |
|---|---|---|---|---|---|---|---|---|
| 5 | 3.9 | 55 ms | 344 ms | 2.4 s | 2.6 s | 0 | 0 | 0 s |
| 25 | 3.4 | 198 ms | 6.3 s | 5.3 s | 10.6 s | 0 | 0 | 0.1 s |
| 50 | 3.3 | 423 ms | 16.3 s | 6.1 s | 20.2 s | 0 | 15 | 0 s |
| 100 | 2.4 | 806 ms | 31.0 s | 10.2 s | 33.4 s | 0 | 2,393 | 0 s |

- **Throughput is bound by the workers.** Both run at about one core each (Python), so more submitters only add
  queue wait. The ack stays fast because the API only writes the outbox row.
- **At 100 VUs, the 41% "HTTP errors" are the per-user cap (429) working as designed.** All VUs share a few
  SYNTHETIC users, so each user quickly reaches 20 active jobs. No accepted workflow failed, and the queue drained to
  zero after every step.
- **Scaling:** add worker replicas (KEDA `ScaledObject` on queue depth in `deploy/k8s/worker.yaml`). With a live LLM,
  provider latency and rate limits dominate instead.

## 3. Reviewer sessions with think time (`capacity.js`, PROFILE=1k)

1,000 VUs, 2 min ramp, 5 min hold, 30 s ramp-down, 10-30 s think time, 2% of iterations submit a workflow. Run
with `CONFIRM_ISOLATED_STAGING=yes` against this isolated local stack.

| Metric | Result |
|---|---|
| Requests | 20,132 at 42 req/s, **0 errors**, all checks passed |
| HTTP p50 / p95 / p99 / max | 18 / 39 / 64 / 1,407 ms |
| Per route p95 | `/me` 22 ms, `/runs` 35 ms, `/runs/{id}` 36 ms, `/approvals?status=pending` 48 ms |
| Workflow ack p95 / p99 | 55 / 87 ms |
| Queue wait p95 | 256 ms |
| Workflow end-to-end p50 / p95 / p99 | 0.57 / 1.69 / 2.82 s |
| Failed workflows | 0 |
| All thresholds | passed (k6 exit 0) |
| Resources (avg) | API about 36% each, PostgreSQL 21%, workers 14-17%, 31 DB connections |
| k6 memory | peak 547 MiB (about 0.55 MiB per VU) |

## 4. 5,000 and 10,000 VUs: NOT RUN (environment limit)

- **Estimate from the measured k6 memory per VU:** 5k VUs need about 2.8 GiB and 10k VUs about 5.5 GiB for the
  load generator alone, on top of about 3 GiB for the stack.
- **Why that is not possible here:** the Docker VM has 7.6 GiB and the host had 1-3 GB free. Earlier in this pass
  the VM ran out of memory and Docker hung (see §8), so these profiles were not attempted.
- **Arrival-rate estimate:** at 10-30 s think time, 5k VUs is about 210 req/s and 10k about 420 req/s. That is
  near or above the read saturation measured in §1 for two API containers on this laptop, so more API replicas would
  be needed regardless.

To run on a sized staging environment, with a separate load-generator host:

```bash
CONFIRM_ISOLATED_STAGING=yes PROFILE=5k BASE_URL=https://staging.example.invalid \
  TOKEN_AP=… TOKEN_DA=… TOKEN_FA=… TOKEN_AU=… k6 run loadtests/k6/capacity.js
```

## 5. Multi-replica validation (`scripts/replica_check.py`, `make replica-check`)

Run against two API replicas behind nginx and two workers. Result: `reports/performance/replica_check.json`
(**PASS**).

| Check | Result |
|---|---|
| Shared state | 18 jobs, all accepted and succeeded across the replicas (18 runs, 18 distinct keys); every job's status readable through both replicas |
| Per-user limit | 30 concurrent submissions by one user: 22 accepted, 8 refused (429), 0 server errors. A soft cap: 22 against a cap of 20 (documented) |
| Concurrent duplicates | 12 copies of one idempotency key across both replicas: 1 job, 1 run |
| Worker crash (SIGKILL with 4 jobs in flight, 20 s lease) | Those 4 jobs were re-run after lease expiry (2 attempts each); 16/16 succeeded, no duplicate runs; all finished 22 s after the kill |
| Graceful stop (SIGTERM with 4 jobs in flight) | The stopping worker finished all 4 on their first attempt; `docker stop` took 2.1 s |
| Replica loss during load | 9,376 requests, 1 non-200 (0.01%) while one API replica was stopped. An earlier run in this pass had 0 of 10,251 |
| Connections | Peak 27 against a budget of 55 (2 replicas × 2 processes × (5+5) + workers × min(4+1, 10) + 5) |

The check reads the workers' `JOB_LEASE_S` and waits for lease expiry plus 120 s. An earlier rerun on a stack with
the default 300 s lease timed out at a fixed 240 s. Its 4 jobs then did recover after the lease, on their second
attempt, but that rerun was a false failure of the check itself. `make stack-replicas` now sets a 20 s lease.

Kubernetes manifests (`deploy/k8s/`): kubeconform (strict, Kubernetes and CRD catalog schemas) found 7 resources
valid, including the HPA, both PDBs and the KEDA `ScaledObject`. They were not applied to a cluster.

## 6. Dashboard (Streamlit) performance

Measured separately (`make ui-perf`, `reports/performance/ui_perf.json`) with Playwright and the system Chrome
(headless), one session, no other load, 3 repeats per page.
- **Page time:** sidebar click until the last DOM change of the rerun.
- **Cold:** the 5 s data cache has expired.
- **Warm:** away to another page and back inside the cache window.
- **API calls:** delta of the API's request counter.

| Page | cold (median) | warm (median) | API requests (cold) |
|---|---|---|---|
| Initial load | 3.29 s | n/a | 2 (`/ops/summary`, `/runs`) |
| Overview | 0.58 s | 0.52 s | 2 |
| Run a workflow | 0.16 s | 0.17 s | 0 |
| Runs (with details of the newest run) | 0.64 s | 0.59 s | 4 |
| Approvals | 0.49 s | 0.49 s | 2 |
| Fund risk | 0.17 s | 0.18 s | 1 |
| Knowledge (no query yet) | 0.19 s | 0.18 s | 0 |
| Monitoring (with Prometheus) | 0.74 s | 0.68 s | 0 counted (reads `/metrics`, exempt) plus 17 PromQL queries (+1 reachability probe) |
| Audit trail (no selection) | 0.14 s | 0.14 s | 0 |

- **Change made from this measurement:** the Monitoring page ran its 17 PromQL queries one after another (1.29 s). They now
  run in parallel (0.74 s).
- **Limits of this measurement:** warm and cold are close because most of the time is Streamlit's rerun and render,
  not API calls. Multi-user dashboard load was not tested (see `docs/KNOWN_LIMITATIONS.md`).

## 7. Live LLM benchmark (`scripts/llm_benchmark.py`, opt-in)

- **Hosted provider:** **pending**. No credentials were available (`LLM_API_KEY` empty), and nothing paid was called.
- **Local model:** `ollama/deepseek-r1:8b` on a laptop RTX 2050 (4 GB VRAM, about 61% of the model offloaded to CPU).
  3 requests, `max_tokens=200`, temperature 0.
  - 1 failed with `InternalServerError` while the model was loading; 2 succeeded.
  - Total latency 161 s and 351 s; 400 completion tokens (provider-reported), about **0.78 tokens/s**.
  - All completion tokens were hidden reasoning: no visible answer text arrived within 200 tokens.
  - Cost 0.0 (local; hardware and energy not counted). No retries, timeouts or rate limits.
  - This run used an earlier script version that timed only the first *visible* token. Its `ttft_s` is
    therefore null and is not a measurement of time to first token. The current script records both
    `ttft_s` (any token, including reasoning) and `first_visible_token_s` (unit-tested); it has not been re-run
    against a live model.
- **Conclusion:** this local setup is far too slow for agent tool loops. Live-provider latency, tokens and cost
  remain to be measured:

```bash
LLM_BENCH_MODEL=<provider/model> LLM_API_KEY=… uv run python scripts/llm_benchmark.py --confirm-paid --requests 10
```

## 8. Reliability incident found during this pass

During the replica tests the worker containers turned unhealthy. The sequence:

1. The healthcheck (`uv run python -m workflows.worker --check`) imported the whole worker: agents, LiteLLM and
   SQLAlchemy.
2. Under CPU load that import took longer than the 10 s check timeout.
3. Docker does not kill a timed-out check process. Seven such processes accumulated in each worker (about
   1.85 GiB per container).
4. Memory pressure crashed PostgreSQL three times, and the Docker engine stopped responding. Recovering needed
   `wsl --shutdown`.

**Fix:** `workflows/healthcheck.py` checks the heartbeat using only the standard library. It takes 219 ms per check
inside the container, including interpreter start-up. Workers now use about 222-262 MiB. A regression test asserts
the check imports nothing heavy.

## Reproduce

```bash
make stack-replicas && make observability
make perf-ops                                   # §1
PERF_BASE_URL=http://unifinops-lb:8080 make perf-local   # read and submit steps
uv run python scripts/perf_steps.py --script capacity.js --label final --tag capacity_1k --steps 1000 \
  --base-url http://unifinops-lb:8080 --wait-drain \
  --env CONFIRM_ISOLATED_STAGING=yes RAMP=2m HOLD=5m RAMP_DOWN=30s   # §3
make replica-check                              # §5 (kills and restarts this project's containers)
make ui-perf                                    # §6
```
