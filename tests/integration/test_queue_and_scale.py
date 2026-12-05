"""Queued execution, durability, idempotency, recovery, backpressure, and scale-out building blocks
against PostgreSQL. SYNTHETIC data and the mocked LLM only."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from agents.testing import scenario_pdf
from backend import jobs
from backend.config import Settings, get_settings
from backend.db import models as m
from backend.db.seed import load_dataset
from backend.db.session import TimedQueuePool, get_engine
from backend.documents import PostgresDocumentStore
from backend.main import app
from backend.repository.sql_repo import SqlRepository
from backend.store import SqlStore
from rag.chunks import FIXTURE_CHUNKS, load_chunks
from rag.embedder import HashingEmbedder
from rag.ingest import ingest_chunks
from workflows.common import WorkflowResult
from workflows.execution import execute
from workflows.worker import Worker

pytestmark = pytest.mark.integration
DATA = get_settings().synthetic_data_dir
USERS = {u["role"]: u["demo_token"] for u in json.loads((DATA / "users.json").read_text("utf-8"))}


def auth(role: str, key: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {USERS[role]}"}
    if key:
        headers["Idempotency-Key"] = key
    return headers


def queued(**overrides: Any) -> Settings:
    base: dict[str, Any] = {"workflow_execution_mode": "queued", "document_store": "postgres",
                            "job_retry_base_s": 0.001}  # fmt: skip
    return Settings(**{**base, **overrides})


@pytest.fixture(scope="module")
def seeded(migrated_engine: Engine) -> Engine:
    with Session(migrated_engine) as session:
        load_dataset(session, DATA)
        ingest_chunks(session, load_chunks(FIXTURE_CHUNKS), HashingEmbedder())
        session.commit()
    return migrated_engine


@pytest.fixture(autouse=True)
def idle_queue(seeded: Engine) -> None:
    """Each test starts with no active jobs, so a worker claims exactly the job under test."""
    with seeded.begin() as conn:
        conn.execute(text("UPDATE workflow_jobs SET status = 'dead', locked_by = NULL "
                          "WHERE status IN ('queued', 'running')"))  # fmt: skip


@pytest.fixture
def settings() -> Iterator[Settings]:
    s = queued()
    app.dependency_overrides[get_settings] = lambda: s
    yield s
    app.dependency_overrides.clear()


@pytest.fixture
def client(seeded: Engine, settings: Settings) -> TestClient:
    return TestClient(app)


def worker(engine: Engine, settings: Settings, name: str, **kw: Any) -> Worker:
    return Worker(settings, worker_id=name,
                  session_factory=sessionmaker(bind=engine, expire_on_commit=False), **kw)  # fmt: skip


def scalar(engine: Engine, sql: str, **params: Any) -> Any:
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar_one()


def test_queued_submission_is_acknowledged_then_completed_by_a_worker(
    client: TestClient, seeded: Engine, settings: Settings
) -> None:
    r = client.post("/wf1/invoices", headers=auth("ap_officer"),
                    files={"file": ("S01.pdf", scenario_pdf("S01"), "application/pdf")})  # fmt: skip
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["status"] == "queued" and r.headers["location"] == f"/jobs/{job['job_id']}"
    assert job["synthetic"] is True and job["run_id"] is None
    # The document and the job were committed with the request (no content in the payload).
    payload = scalar(
        seeded, "SELECT payload::text FROM workflow_jobs WHERE id = :i", i=job["job_id"]
    )
    sha = json.loads(payload)["document_id"]
    assert scalar(seeded, "SELECT count(*) FROM stored_documents WHERE sha256 = :s", s=sha) == 1

    assert worker(seeded, settings, "w-a").run_once() == "succeeded"
    status = client.get(f"/jobs/{job['job_id']}", headers=auth("ap_officer")).json()
    assert status["status"] == "succeeded" and status["attempts"] == 1
    assert status["queue_wait_s"] >= 0 and status["execution_s"] >= 0
    run = client.get(status["result_url"], headers=auth("ap_officer")).json()
    assert run["outcome"] == "ready_for_human_review"  # same outcome as the inline path for S01
    assert run["result"]["approval_id"]
    # Another user's job is not visible to an unrelated role.
    assert client.get(f"/jobs/{job['job_id']}", headers=auth("dept_admin")).status_code == 404
    # A repeat of the same PDF returns the finished run (idempotent), not a new job.
    again = client.post("/wf1/invoices", headers=auth("ap_officer"),
                        files={"file": ("S01.pdf", scenario_pdf("S01"), "application/pdf")})  # fmt: skip
    assert again.status_code == 200 and again.json()["reused"] is True


def test_job_and_document_roll_back_with_the_request(seeded: Engine) -> None:
    s = queued()
    with Session(seeded) as session:
        sha = PostgresDocumentStore(session).put(b"%PDF-1.4 rollback probe SYNTHETIC")
        job, created = jobs.enqueue(session, s, workflow="WF1", idempotency_key="rollback-probe",
                                    requested_by="SYN-U-AP1", payload={"document_id": sha})  # fmt: skip
        assert created
        session.rollback()  # the request failed after enqueueing
    assert (
        scalar(
            seeded, "SELECT count(*) FROM workflow_jobs WHERE idempotency_key = 'rollback-probe'"
        )
        == 0
    )
    assert scalar(seeded, "SELECT count(*) FROM stored_documents WHERE sha256 = :s", s=sha) == 0


def test_the_same_idempotency_key_returns_the_same_job_once(
    client: TestClient, seeded: Engine
) -> None:
    first = client.post(
        "/wf2/requisitions/SYN-REQ-0101/check", headers=auth("dept_admin", "idem-1")
    )
    second = client.post(
        "/wf2/requisitions/SYN-REQ-0101/check", headers=auth("dept_admin", "idem-1")
    )
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]
    assert (
        scalar(seeded, "SELECT count(*) FROM workflow_jobs WHERE idempotency_key = 'idem-1'") == 1
    )


def _side_effects(engine: Engine, key: str) -> tuple[int, int, int]:
    with engine.connect() as conn:
        runs = conn.execute(text("SELECT id, correlation_id FROM workflow_runs WHERE idempotency_key = :k"),
                            {"k": key}).all()  # fmt: skip
        if not runs:
            return 0, 0, 0
        approvals = conn.execute(text("SELECT count(*) FROM approvals WHERE workflow_run_id = :r"),
                                 {"r": runs[0][0]}).scalar_one()  # fmt: skip
        completed = conn.execute(
            text("SELECT count(*) FROM audit_events WHERE correlation_id = :c AND action = 'workflow_completed'"),
            {"c": runs[0][1]},
        ).scalar_one()  # fmt: skip
    return len(runs), approvals, completed


def _expire_leases(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE workflow_jobs SET lease_expires_at = now() - interval '1 second' "
                          "WHERE status = 'running'"))  # fmt: skip


def test_duplicate_delivery_after_a_lost_lease_has_no_duplicate_side_effects(
    client: TestClient, seeded: Engine, settings: Settings
) -> None:
    job_id = client.post("/wf2/requisitions/SYN-REQ-0102/check",
                         headers=auth("dept_admin", "dup-1")).json()["job_id"]  # fmt: skip
    slow = worker(seeded, settings, "w-slow")
    claimed = slow.claim_one()
    assert claimed is not None and claimed.id == job_id
    _expire_leases(seeded)  # the slow worker looks dead
    fast = worker(seeded, settings, "w-fast")
    assert fast.reap() == 1
    assert fast.run_once() == "succeeded"
    # The slow worker finally finishes: its fenced completion fails and its transaction rolls back.
    assert slow.process(claimed) == "lease_lost"
    assert _side_effects(seeded, "dup-1") == (1, 1, 1)
    assert client.get(f"/jobs/{job_id}", headers=auth("dept_admin")).json()["status"] == "succeeded"


def test_a_racing_duplicate_write_is_stopped_by_the_unique_key(
    client: TestClient, seeded: Engine, settings: Settings
) -> None:
    client.post("/wf2/requisitions/SYN-REQ-0103/check", headers=auth("dept_admin", "race-1"))
    fast = worker(seeded, settings, "w-fast2")

    def racing(
        deps: Any, workflow: str, payload: dict[str, Any], by: str, key: str
    ) -> WorkflowResult:
        # Another worker finishes the same job first, after this one has already decided to run it.
        _expire_leases(seeded)
        fast.reap()
        assert fast.run_once() == "succeeded"
        deps.store.get_run_by_key = lambda _key: None  # this worker read before the other committed
        return execute(deps, workflow, payload, by, key)

    slow = worker(seeded, settings, "w-slow2", executor=racing)
    with pytest.raises(IntegrityError):  # the database refuses the second run with the same key
        slow._execute_and_complete(slow.claim_one())  # type: ignore[arg-type]
    assert _side_effects(seeded, "race-1") == (1, 1, 1)


def test_a_crashing_workflow_is_retried_then_dead_lettered(
    client: TestClient, seeded: Engine
) -> None:
    s = queued(job_max_attempts=2)
    app.dependency_overrides[get_settings] = lambda: s
    job_id = client.post("/wf2/requisitions/SYN-REQ-0104/check",
                         headers=auth("dept_admin", "crash-1")).json()["job_id"]  # fmt: skip

    def boom(*_: Any) -> WorkflowResult:
        raise RuntimeError("simulated crash with SYNTHETIC invoice text that must not be stored")

    w = worker(seeded, s, "w-crash", executor=boom)
    assert w.run_once() == "queued"
    with seeded.connect() as conn:
        row = conn.execute(text("SELECT attempts, last_error, status FROM workflow_jobs WHERE id = :i"),
                           {"i": job_id}).one()  # fmt: skip
    assert tuple(row) == (1, "RuntimeError", "queued")  # only the exception type is kept
    assert w.run_once() == "dead"
    status = client.get(f"/jobs/{job_id}", headers=auth("dept_admin")).json()
    assert status["status"] == "dead" and status["attempts"] == 2 and status["run_id"] is None
    assert _side_effects(seeded, "crash-1") == (0, 0, 0)  # nothing half-written


def test_a_job_left_by_a_crashed_worker_is_recovered(
    client: TestClient, seeded: Engine, settings: Settings
) -> None:
    job_id = client.post("/wf3/scans", headers=auth("finance_approver", "orphan-1")).json()[
        "job_id"
    ]
    assert worker(seeded, settings, "w-dies").claim_one() is not None  # then the process dies
    _expire_leases(seeded)
    survivor = worker(seeded, settings, "w-survivor")
    assert survivor.reap() == 1 and survivor.run_once() == "succeeded"
    assert scalar(seeded, "SELECT attempts FROM workflow_jobs WHERE id = :i", i=job_id) == 2


def test_a_missing_document_is_dead_lettered_without_retries(seeded: Engine) -> None:
    s = queued(job_max_attempts=3)
    with Session(seeded) as session:
        jobs.enqueue(session, s, workflow="WF1", idempotency_key="missing-doc",
                     requested_by="SYN-U-AP1", payload={"document_id": "0" * 64})  # fmt: skip
        session.commit()
    assert worker(seeded, s, "w-perm").run_once() == "dead"
    assert (
        scalar(seeded, "SELECT attempts FROM workflow_jobs WHERE idempotency_key = 'missing-doc'")
        == 1
    )


def test_backpressure_per_user_and_queue_depth(client: TestClient, seeded: Engine) -> None:
    app.dependency_overrides[get_settings] = lambda: queued(queue_max_per_user=1)
    assert (
        client.post(
            "/wf2/requisitions/SYN-REQ-0105/check", headers=auth("dept_admin", "bp-1")
        ).status_code
        == 202
    )
    limited = client.post(
        "/wf2/requisitions/SYN-REQ-0106/check", headers=auth("dept_admin", "bp-2")
    )
    assert limited.status_code == 429 and limited.headers["retry-after"]
    app.dependency_overrides[get_settings] = lambda: queued(queue_max_depth=1)
    full = client.post("/wf3/scans", headers=auth("finance_approver", "bp-3"))
    assert full.status_code == 503


def test_two_api_processes_share_uploaded_documents(seeded: Engine) -> None:
    url = seeded.url.render_as_string(hide_password=False)
    engine_a, engine_b = create_engine(url), create_engine(url)  # two independent pools/processes
    try:
        data = b"%PDF-1.4 shared store probe SYNTHETIC"
        with Session(engine_a) as a:
            sha = PostgresDocumentStore(a).put(data)
            a.commit()
        with Session(engine_b) as b:
            store = PostgresDocumentStore(b)
            assert store.get(sha) == data
            assert store.get("../../etc/passwd") is None
    finally:
        engine_a.dispose()
        engine_b.dispose()


def test_readiness_and_queue_metrics(client: TestClient) -> None:
    assert client.get("/health/ready").json() == {"status": "ready", "database": "ok"}
    body = client.get("/metrics").text
    assert 'unifinops_queue_jobs{status="queued"}' in body
    assert "unifinops_queue_oldest_queued_age_seconds" in body
    assert "unifinops_db_pool_wait_seconds" in body


def test_engine_uses_the_configured_pool(seeded: Engine) -> None:
    engine = get_engine()
    assert engine is get_engine(None) is get_engine(get_settings().database_url)  # one pool
    assert isinstance(engine.pool, TimedQueuePool)
    assert engine.pool.size() == get_settings().db_pool_size


def test_reference_reads_are_memoized_per_repository_but_invoices_are_not(seeded: Engine) -> None:
    with Session(seeded) as session:
        repo = SqlRepository(session)
        po_id = session.scalar(select(m.PurchaseOrder.id).limit(1))
        first = repo.get_po(po_id)
        assert first is not None
        first.lines.clear()  # a caller mutating its copy cannot affect the next caller
        second = repo.get_po(po_id)
        assert second is not None and second.lines and repo.memo_hits == 1
        assert SqlRepository(session).memo_hits == 0  # memo lives for one request or job only
        vendor = second.vendor_id
        before = len(repo.find_invoices_by_vendor(vendor))
        invoice = repo.get_invoice_data(session.scalar(select(m.Invoice.id).limit(1)))
        assert invoice is not None
        SqlStore(session).save_uploaded_invoice(
            "SYN-INV-U-memo-probe", invoice.model_copy(update={"vendor_id": vendor}), "f" * 64
        )
        assert len(repo.find_invoices_by_vendor(vendor)) == before + 1  # not memoized
        session.rollback()


def test_approvals_are_paged(client: TestClient, seeded: Engine) -> None:
    total = scalar(seeded, "SELECT count(*) FROM approvals")
    assert total >= 2
    one = client.get("/approvals?limit=1", headers=auth("finance_approver"))
    assert one.status_code == 200 and len(one.json()) == 1
    assert client.get("/approvals?limit=500", headers=auth("finance_approver")).status_code == 422
    assert (
        client.get("/approvals?status=bogus", headers=auth("finance_approver")).status_code == 422
    )
    with Session(seeded) as session:
        assert session.scalar(select(func.count()).select_from(m.Approval)) == total


def test_models_match_the_migrations(seeded: Engine) -> None:
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    with seeded.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), m.Base.metadata) == []


def test_job_timings_measure_the_real_execution_time(
    client: TestClient, seeded: Engine, settings: Settings
) -> None:
    import time as _time

    job_id = client.post("/wf2/requisitions/SYN-REQ-0101/check",
                         headers=auth("dept_admin", "timing-1")).json()["job_id"]  # fmt: skip

    def slow(*args: Any) -> WorkflowResult:
        _time.sleep(0.3)  # completion is stamped inside this transaction; now() would hide this
        return execute(*args)

    assert worker(seeded, settings, "w-timing", executor=slow).run_once() == "succeeded"
    status = client.get(f"/jobs/{job_id}", headers=auth("dept_admin")).json()
    assert status["execution_s"] >= 0.3 and status["queue_wait_s"] >= 0


def test_the_response_is_sent_only_after_the_commit(
    seeded: Engine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing_commit(self: Session) -> None:
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(Session, "commit", failing_commit)
    r = TestClient(app, raise_server_exceptions=False).post(
        "/wf2/requisitions/SYN-REQ-0102/check", headers=auth("dept_admin", "commit-fail-1")
    )
    monkeypatch.undo()
    assert r.status_code == 500  # never a 202 for a job that was not stored
    assert (
        scalar(seeded, "SELECT count(*) FROM workflow_jobs WHERE idempotency_key = 'commit-fail-1'")
        == 0
    )
