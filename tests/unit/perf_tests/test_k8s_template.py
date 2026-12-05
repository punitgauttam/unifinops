"""The illustrative Kubernetes profile parses and keeps its safety properties (it is not deployed)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from backend.config import connection_budget

K8S = Path(__file__).resolve().parents[3] / "deploy" / "k8s"


def docs(name: str) -> dict[str, dict[str, Any]]:
    return {d["kind"]: d for d in yaml.safe_load_all((K8S / name).read_text("utf-8")) if d}


def env(container: dict[str, Any]) -> dict[str, str]:
    return {e["name"]: e.get("value", "<from secret>") for e in container["env"]}


def test_templates_are_labelled_illustrative_and_hold_no_secrets() -> None:
    for name in ("api.yaml", "worker.yaml"):
        text = (K8S / name).read_text("utf-8")
        assert text.startswith("# ILLUSTRATIVE TEMPLATE - not deployed")
        assert "unifinops_dev" not in text and "password" not in text.lower()


def test_api_is_probed_bounded_and_drained() -> None:
    d = docs("api.yaml")
    pod = d["Deployment"]["spec"]["template"]["spec"]
    c = pod["containers"][0]
    assert c["readinessProbe"]["httpGet"]["path"] == "/health/ready"
    assert c["livenessProbe"]["httpGet"]["path"] == "/health/live"
    assert c["resources"]["limits"] and c["lifecycle"]["preStop"]
    assert env(c)["WORKFLOW_EXECUTION_MODE"] == "queued" and env(c)["DOCUMENT_STORE"] == "postgres"
    assert env(c)["DATABASE_URL"] == "<from secret>"
    assert d["Service"]["spec"]["type"] == "ClusterIP"
    assert d["PodDisruptionBudget"]["spec"]["minAvailable"] >= 1
    assert (
        d["HorizontalPodAutoscaler"]["spec"]["behavior"]["scaleDown"]["stabilizationWindowSeconds"]
        >= 120
    )


def test_worker_drains_longer_than_the_workflow_budget_and_scales_within_caps() -> None:
    d = docs("worker.yaml")
    pod = d["Deployment"]["spec"]["template"]["spec"]
    assert pod["terminationGracePeriodSeconds"] > 120  # WORKFLOW_TIME_BUDGET_S
    assert d["ScaledObject"]["spec"]["maxReplicaCount"] <= 10
    queries = [t["metadata"]["query"] for t in d["ScaledObject"]["spec"]["triggers"]]
    assert any("unifinops_queue_jobs" in q for q in queries)
    assert any("oldest_queued_age" in q for q in queries)


def test_maximum_scale_fits_the_documented_pooler_budget() -> None:
    api = docs("api.yaml")
    worker = docs("worker.yaml")
    api_env = env(api["Deployment"]["spec"]["template"]["spec"]["containers"][0])
    w_env = env(worker["Deployment"]["spec"]["template"]["spec"]["containers"][0])
    total = connection_budget(
        api_replicas=api["HorizontalPodAutoscaler"]["spec"]["maxReplicas"],
        api_workers=int(api_env["API_WORKERS"]),
        api_pool_capacity=int(api_env["DB_POOL_SIZE"]) + int(api_env["DB_MAX_OVERFLOW"]),
        worker_replicas=worker["ScaledObject"]["spec"]["maxReplicaCount"],
        worker_concurrency=int(w_env["WORKER_CONCURRENCY"]),
        worker_pool_capacity=int(w_env["DB_POOL_SIZE"]) + int(w_env["DB_MAX_OVERFLOW"]),
    )
    assert total == 120 + 50 + 5
    assert total <= 200  # PgBouncer max_client_conn in docs/PERFORMANCE_AND_SCALING.md
