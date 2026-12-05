"""Operational read endpoints (dashboard summary, run execution details, knowledge search) and the
end-to-end metrics they rely on. SYNTHETIC data and the mocked LLM only."""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from agents.testing import scenario_pdf
from backend.config import Settings, get_settings
from backend.db.seed import load_dataset
from backend.logging_setup import JsonFormatter
from backend.main import app
from rag.chunks import FIXTURE_CHUNKS, load_chunks
from rag.embedder import HashingEmbedder
from rag.ingest import ingest_chunks
from workflows.worker import Worker

pytestmark = pytest.mark.integration
DATA = get_settings().synthetic_data_dir
USERS = {u["role"]: u["demo_token"] for u in json.loads((DATA / "users.json").read_text("utf-8"))}


def auth(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {USERS[role]}"}


@pytest.fixture(scope="module")
def seeded(migrated_engine: Engine) -> Engine:
    with Session(migrated_engine) as session:
        load_dataset(session, DATA)
        ingest_chunks(session, load_chunks(FIXTURE_CHUNKS), HashingEmbedder())
        session.commit()
    with migrated_engine.begin() as conn:
        conn.execute(text("UPDATE workflow_jobs SET status = 'dead', locked_by = NULL "
                          "WHERE status IN ('queued', 'running')"))  # fmt: skip
    return migrated_engine


@pytest.fixture
def use_settings() -> Iterator[Any]:
    def apply(**kw: Any) -> Settings:
        s = Settings(**kw)
        app.dependency_overrides[get_settings] = lambda: s
        return s

    yield apply
    app.dependency_overrides.clear()


@pytest.fixture
def client(seeded: Engine) -> TestClient:
    return TestClient(app)


def test_summary_runs_and_execution_details_for_inline_and_queued_runs(
    client: TestClient, seeded: Engine, use_settings: Any
) -> None:
    use_settings()  # inline
    inline = client.post("/wf2/requisitions/SYN-REQ-0101/check", headers=auth("dept_admin"))
    assert inline.status_code == 200, inline.text
    inline_run = inline.json()["run_id"]

    s = use_settings(workflow_execution_mode="queued", document_store="postgres")
    queued = client.post("/wf1/invoices", headers=auth("ap_officer"),
                         files={"file": ("S02.pdf", scenario_pdf("S02"), "application/pdf")})  # fmt: skip
    assert queued.status_code == 202, queued.text
    w = Worker(s, worker_id="w-ops", session_factory=sessionmaker(bind=seeded,
                                                                  expire_on_commit=False))  # fmt: skip
    buf, worker_log = io.StringIO(), logging.getLogger("unifinops.worker")
    handler = logging.StreamHandler(buf)
    handler.setFormatter(JsonFormatter())
    level = worker_log.level
    worker_log.addHandler(handler)
    worker_log.setLevel(logging.INFO)
    try:
        assert w.run_once() == "succeeded"
    finally:
        worker_log.removeHandler(handler)
        worker_log.setLevel(level)
    job = client.get(queued.json()["status_url"], headers=auth("ap_officer")).json()
    run_cid = client.get(f"/runs/{job['run_id']}", headers=auth("auditor")).json()["correlation_id"]
    done = [json.loads(x) for x in buf.getvalue().splitlines() if "job_succeeded" in x]
    assert done and done[0]["correlation_id"] == run_cid  # log line joins the audit trail

    detail = client.get(f"/runs/{inline_run}", headers=auth("auditor")).json()
    assert detail["execution"]["mode"] == "inline" and detail["execution"]["job"] is None
    assert detail["execution"]["latency_s"] > 0
    qdetail = client.get(f"/runs/{job['run_id']}", headers=auth("auditor")).json()
    assert qdetail["execution"]["mode"] == "queued"
    assert qdetail["execution"]["job"]["job_id"] == job["job_id"]
    assert qdetail["execution"]["job"]["queue_wait_s"] >= 0

    runs = client.get("/runs", params={"limit": 5}, headers=auth("auditor")).json()
    assert runs[0]["created_at"] and "latency_s" in runs[0] and "approval_id" in runs[0]

    summary = client.get("/ops/summary", headers=auth("dept_admin"))
    assert summary.status_code == 200
    body = summary.json()
    assert body["synthetic"] is True and body["execution_mode"] == "queued"
    assert body["runs_total"] >= 2 and body["runs_by_workflow"]["WF1"] >= 1
    assert body["jobs_by_status"]["succeeded"] >= 1
    assert body["workflow_latency"]["sample"] >= 2
    assert body["workflow_latency"]["p95_s"] >= body["workflow_latency"]["p50_s"] > 0
    # Aggregates only: no record identifiers in the summary.
    raw = summary.text
    assert inline_run not in raw and job["run_id"] not in raw and "SYN-REQ" not in raw
    assert client.get("/ops/summary").status_code == 401


def test_knowledge_search_returns_cited_chunks_and_validates_input(client: TestClient) -> None:
    r = client.get("/knowledge/search", params={"q": "competitive bidding threshold"},
                   headers=auth("procurement_reviewer"))  # fmt: skip
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["hits"] and len(body["hits"]) <= 5 and body["retrieval_ms"] >= 0
    hit = body["hits"][0]
    assert hit["chunk_id"] and hit["doc_title"] and hit["source_url"].startswith("http")
    assert len(hit["excerpt"]) <= 600 and "No answer is generated" in body["notice"]
    assert client.get("/knowledge/search", params={"q": "x"}, headers=auth("auditor")).status_code == 422  # fmt: skip
    too_many = client.get(
        "/knowledge/search", params={"q": "bid", "k": 50}, headers=auth("auditor")
    )
    assert too_many.status_code == 422
    assert client.get("/knowledge/search", params={"q": "bidding"}).status_code == 401


def test_end_to_end_metrics_exist_with_bounded_labels(
    client: TestClient, seeded: Engine, use_settings: Any
) -> None:
    use_settings()
    run = client.post("/wf2/requisitions/SYN-REQ-0102/check", headers=auth("dept_admin")).json()
    client.get("/knowledge/search", params={"q": "sole source justification"},
               headers=auth("auditor"))  # fmt: skip
    body = client.get("/metrics").text
    for name in (
        'unifinops_workflow_runs_total{mode="inline",outcome=',
        "unifinops_tool_calls_total{",
        "unifinops_rag_retrieved_chunks_count",
        'unifinops_stage_duration_seconds_count{detail="-",stage="rag_retrieve"}',
        "unifinops_db_query_duration_seconds_count",
        "unifinops_job_end_to_end_seconds",
    ):
        assert name in body, name
    # No per-record identifiers or tokens in any label.
    assert run["run_id"] not in body and run["correlation_id"] not in body
    assert "SYN-REQ" not in body and "Bearer" not in body
