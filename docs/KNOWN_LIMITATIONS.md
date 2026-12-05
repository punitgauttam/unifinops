# Known limitations

UniFinOps is an academic prototype on SYNTHETIC data. It is not production accounting, payment
or procurement software. This page lists what is not done, not verified, or deliberately
simplified, so nobody has to infer it. Measurements are in `docs/PERFORMANCE_REPORT.md`.

## Scale and performance

- **5,000 and 10,000 concurrent users are NOT VERIFIED.** The largest measured run is the
  1,000-VU think-time profile on one laptop. The k6 load generator alone needs about 0.6 MiB per
  VU (measured), so 5k-10k VUs plus the stack do not fit in this machine's 7.6 GiB Docker VM.
  The scripts exist (`loadtests/k6/capacity.js`, `PROFILE=5k|10k`); running them needs a
  separate load-generator host and a sized staging environment.
- **Read throughput is CPU-bound in Python.** Two API containers on this laptop served about
  200-240 requests/s on the approvals/knowledge/summary mix before latency rose; past that,
  requests queue (no errors up to 500 VUs, p95 2-3 s). `GET /approvals` returns full evidence
  packets (up to 50 per page), which makes it the most expensive read; a summary list endpoint
  would be the next optimization.
- **Workflow throughput is bounded by workers.** Two workers (4 threads each) completed about
  3.3-3.9 workflows/s with the mocked LLM. Each worker is one Python process, about one core.
  With a live LLM, throughput is bound by provider latency and rate limits instead.
- **The per-user queue cap is a soft cap.** The check-then-insert is not atomic, so concurrent
  submissions by one user can exceed `QUEUE_MAX_PER_USER` by a few (measured: 22 accepted against
  a cap of 20). The global depth cap has the same property. Both still bound the queue.
- **Live LLM performance is not validated.** CI and every load test use the mocked LLM. No hosted
  provider credentials were available. A local `deepseek-r1:8b` on a 4 GB laptop GPU produced
  about 0.8 completion tokens/s with only hidden reasoning tokens, which is unusable for the
  agents. `scripts/llm_benchmark.py` measures a real provider when one is configured.
- **Streamlit is a single-process demo UI.** It is measured separately
  (`reports/performance/ui_perf.json`) and is not part of the API capacity numbers. Each browser
  session reruns the page script on interaction. It is not designed for hundreds of concurrent
  dashboard users.

## Security

- **Authentication is static bearer tokens** for SYNTHETIC demo users (`data/synthetic/users.json`,
  stored as SHA-256 in the database). No SSO, expiry, rotation or revocation endpoint. A real
  deployment needs an identity provider.
- **Read endpoints need authentication but not a specific role.** Any authenticated user can list
  runs, approvals, the operations summary and knowledge search. Decisions, workflow starts,
  job status and audit trails are role-checked. Narrowing reads per role (for example, fund owners
  see only their funds) is a product decision that has not been made.
- **`/metrics` is unauthenticated.** It contains no identifiers, but it must stay on the internal
  network. Compose binds all ports to 127.0.0.1; Kubernetes needs a NetworkPolicy.
- **One database role** runs migrations and serves traffic. Production should use a migration role
  and a least-privilege runtime role (the audit table's trigger already blocks updates and
  deletes for every role).
- **No TLS** in the local stack. The nginx balancer (`deploy/lb/nginx.conf`) is a local test fixture,
  not a hardened edge proxy.
- **No CORS headers** are sent. That is deliberate: the dashboard calls the API server-side, so
  browsers on other origins are refused by default.

## Functionality

- **Cancellation of queued jobs is not supported.** A job runs, retries with backoff, or is
  dead-lettered.
- **Default embeddings are a hashing vectorizer** (no model download). Retrieval is lexical-
  semantic at best; `EMBEDDING_MODEL` switches to a LiteLLM embedding model (not validated here).
- **Policy thresholds are illustrative** (`config/policy_thresholds.yaml`) and are not current UC
  policy unless verified against the source.
- **No OCR.** A scanned PDF without a text layer yields no text. The grounding guard then
  rejects any extracted value that does not appear in the text, so the run should fail closed.
  There is no dedicated test for image-only PDFs.
- **The anomaly score is a review signal** trained on SYNTHETIC data. It is not a fraud finding and
  has no real-world validation.
- **The dashboard's Monitoring page reads one API container's `/metrics`.** It covers all processes
  in that container, but not other replicas. Prometheus and Grafana cover every replica.

## Operations

- **Docker health checks that time out are not killed by Docker.** The worker check was moved to a
  standard-library module (`workflows/healthcheck.py`) because a check that imported the whole worker
  took more than the 10 s timeout under load. The timed-out checks piled up, exhausted the VM's memory,
  crashed PostgreSQL and hung Docker during this pass. Keep health checks import-free.
- **Kubernetes manifests (`deploy/k8s/`) are schema-validated only.** They have not been applied to a
  cluster. The KEDA `ScaledObject` needs KEDA installed, and the HPA needs metrics-server.
- **Single PostgreSQL instance.** There is no replica, failover or backup automation. PostgreSQL is
  the queue as well as the source of truth, so its availability bounds the whole system.
