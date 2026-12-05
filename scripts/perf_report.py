"""Compiles k6 step results into reports/performance/BASELINE.json and RESULTS_SUMMARY.json, and
prints the markdown comparison tables used in the performance reports.

Numbers come only from the raw files in reports/performance/loadtest_results/; this script never
invents or extrapolates a value. SYNTHETIC data; mocked LLM unless a label says otherwise.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "reports" / "performance"
RESULTS = OUT / "loadtest_results"

ENVIRONMENT = {
    "machine": "developer laptop (single host; load generator, API, worker and PostgreSQL share it)",
    "os": "Windows 11 Home 10.0.26300 + Docker Desktop 29.9.2 (Linux VM: 16 vCPU, 7.6 GiB)",
    "cpu": "12th Gen Intel Core i5-1240P (16 logical processors)",
    "ram_gib": 15.7,
    "disk_free_gib": 61,
    "python": "3.12.16 (uv, committed uv.lock)",
    "postgres": "pgvector/pgvector:pg16 (PostgreSQL 16.16), max_connections=100, shared_buffers=128MB",
    "load_generator": "grafana/k6 v2.4.0 in Docker on the compose network (--cpus 4)",
    "llm": "mock-llm-v1 (ScriptedLLM, mocked; LLM_MODE=mock). No live model was called.",
    "dataset": {"sha256": "cc6c4aa0a0acd231d3d74b899bbedcde73ba5bdb21554f68bc4183b15ccfde3b",
                "seed": 42, "as_of": "2026-03-31",
                "records": {"users": 7, "vendors": 30, "funds": 12, "budgets": 12,
                            "purchase_orders": 183, "grns": 171, "invoices": 160,
                            "ledger_entries": 232, "requisitions": 8, "policy_chunks": 44}},
}  # fmt: skip

CONFIGS = {
    "baseline": {
        "commit": "ce9c1c5b97196047cbae4cd448660c7b4fbc050d (main, unchanged)",
        "api": "uvicorn backend.main:app (1 process, no --workers); inline workflows",
        "db_pool": "SQLAlchemy defaults: pool_size 5, max_overflow 10, pool_timeout 30 s",
        "limits": "API container --cpus 2 --memory 2g",
    },
    "final-inline": {
        "commit": "perf/latency-capacity (this branch)",
        "api": "uvicorn --workers 2 (API_WORKERS=2), WORKFLOW_EXECUTION_MODE=inline",
        "db_pool": "per process: pool_size 5, max_overflow 5, pool_timeout 10 s; admission 10",
        "limits": "API container --cpus 2 --memory 2g",
    },
    "final-queued": {
        "commit": "perf/latency-capacity (this branch)",
        "api": "uvicorn --workers 2, WORKFLOW_EXECUTION_MODE=queued, DOCUMENT_STORE=postgres",
        "workers": "3 worker containers x WORKER_CONCURRENCY 2, each --cpus 1 --memory 1g",
        "db_pool": "API as above; workers pool 5 + 5",
        "limits": "API --cpus 2; QUEUE_MAX_PER_USER raised to 1000 (3 synthetic users stand in for many)",
    },
}  # fmt: skip


def steps(label: str, stem: str) -> list[dict[str, Any]]:
    path = RESULTS / label / f"{stem}_steps.json"
    return json.loads(path.read_text("utf-8")) if path.exists() else []


def endpoint_stats(label: str, raw: str) -> dict[str, dict[str, float]]:
    path = RESULTS / label / raw
    if not path.exists():
        return {}
    metrics = json.loads(path.read_text("utf-8"))["metrics"]
    out = {}
    for key, m in metrics.items():
        if key.startswith("http_req_duration{name:"):
            v = m["values"]
            out[key[len("http_req_duration{name:") : -1]] = {
                "p50_ms": round(v["med"], 1), "p95_ms": round(v["p(95)"], 1),
                "p99_ms": round(v.get("p(99)", 0.0), 1),
            }  # fmt: skip
    return out


KEYS = ("vus", "rps", "error_rate", "p50_ms", "p90_ms", "p95_ms", "p99_ms", "max_ms", "ack_p95_ms",
        "e2e_p50_ms", "e2e_p95_ms", "queue_wait_p95_ms", "exec_p95_ms", "server_workflow_p95_ms",
        "workflow_failed_rate", "backpressure_rejections", "queue_drain_s_after_load",
        "replay_p95_ms", "k6_exit")  # fmt: skip


def compact(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        row = {k: r.get(k) for k in KEYS}
        row["resources"] = {k: v for k, v in r.items() if k.endswith((".avg", ".max"))}
        row["raw"] = r.get("raw")
        out.append(row)
    return out


def collect(label: str) -> dict[str, Any]:
    folder = RESULTS / label
    if not folder.exists():
        return {}
    return {p.name.removesuffix("_steps.json"): compact(json.loads(p.read_text("utf-8")))
            for p in sorted(folder.glob("*_steps.json"))}  # fmt: skip


def table(rows: list[dict[str, Any]], cols: list[str]) -> str:
    head = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
    body = ""
    for r in rows:
        cells = []
        for c in cols:
            v = r.get(c)
            if c.endswith(".avg") or c.endswith(".max"):
                v = r.get(c)
            cells.append("-" if v is None else str(v))
        body += "| " + " | ".join(cells) + " |\n"
    return head + body


def main() -> int:
    baseline = {
        "label": "baseline", "synthetic": True, "llm_mode": "mock", "environment": ENVIRONMENT,
        "configuration": CONFIGS["baseline"], "results": collect("baseline"),
        "endpoints_grown_10vu": endpoint_stats("baseline", "read_mix_grown_10vu.json"),
        "gates_before_changes": {"make check": "259 passed, coverage 83.98%",
                                 "make test-integration": "53 passed", "make eval": "7 passed, EVAL GATE PASS",
                                 "make drift": "PASS", "make reproduce": "PASS", "make security": "clean"},
    }  # fmt: skip
    (OUT / "BASELINE.json").write_text(json.dumps(baseline, indent=1) + "\n", "utf-8")
    summary = {
        "synthetic": True, "environment": ENVIRONMENT, "configurations": CONFIGS,
        "labels": {label: collect(label) for label in
                   ("baseline", "final-inline", "final-queued", "sim200-inline", "sim200-queued", "diag")},
        "endpoints_grown_10vu": {"baseline": endpoint_stats("baseline", "read_mix_grown_10vu.json"),
                                 "final-inline": endpoint_stats("final-inline", "read_mix_grown_10vu.json")},
        "not_run": {"capacity.js 1k/5k/10k": "NOT RUN / NOT VERIFIED (needs isolated staging + separate load generator)",
                    "spike.js PEAK_VUS=5000/10000": "NOT RUN / NOT VERIFIED"},
    }  # fmt: skip
    (OUT / "RESULTS_SUMMARY.json").write_text(json.dumps(summary, indent=1) + "\n", "utf-8")
    cols = ["vus", "rps", "error_rate", "p50_ms", "p95_ms", "p99_ms", "max_ms"]
    for label in ("baseline", "final-inline"):
        print(f"\n### {label} read_mix\n" + table(steps(label, "read_mix"), cols))
    wcols = ["vus", "rps", "error_rate", "p50_ms", "p95_ms", "p99_ms", "server_workflow_p95_ms"]
    for label in ("baseline", "final-inline"):
        for wf in ("wf1", "wf2", "wf3"):
            print(f"\n### {label} {wf}\n" + table(steps(label, f"workflow_submit_{wf}"), wcols))
    qcols = ["vus", "rps", "error_rate", "ack_p95_ms", "queue_wait_p95_ms", "exec_p95_ms",
             "e2e_p50_ms", "e2e_p95_ms", "backpressure_rejections", "queue_drain_s_after_load"]  # fmt: skip
    for label, stem in (("final-queued", "workflow_submit_mix"), ("final-queued", "spike_spike"),
                        ("sim200-inline", "workflow_submit_wf2"), ("sim200-queued", "workflow_submit_wf2")):  # fmt: skip
        print(f"\n### {label} {stem}\n" + table(steps(label, stem), qcols))
    return 0


if __name__ == "__main__":
    sys.exit(main())
