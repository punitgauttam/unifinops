# Kubernetes profile (ILLUSTRATIVE TEMPLATE, NOT DEPLOYED)

These manifests show how UniFinOps would run behind a load balancer with horizontal autoscaling.
They have **not** been deployed or load-tested anywhere. `tests/unit/perf_tests/test_k8s_template.py`
only checks that they parse and keep the safety properties below. SYNTHETIC data only.

- `api.yaml`: stateless API (1 Uvicorn process per pod), readiness `/health/ready`, liveness
  `/health/live`, preStop drain, HPA on CPU (plus in-flight requests through a metrics adapter, as
  a comment), PodDisruptionBudget.
- `worker.yaml`: workflow workers, KEDA `ScaledObject` on queue depth and oldest queued job age
  (Prometheus), capped at `maxReplicaCount` so DB connections and model-provider concurrency stay
  within budget, long termination grace for draining, PodDisruptionBudget.

Before using them:
- Put PgBouncer (transaction pooling) or a managed pooler in front of PostgreSQL. See
  `docs/PERFORMANCE_AND_SCALING.md` (connection budget and PgBouncer caveats).
- Provide `DATABASE_URL` through a Secret (`unifinops-db`); nothing secret is in these files.
- Keep `/metrics` on the internal network: the Service is ClusterIP. Do not route `/metrics` through
  the public ingress.
