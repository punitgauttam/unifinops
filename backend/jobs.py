"""Durable workflow jobs in PostgreSQL (transactional outbox + FOR UPDATE SKIP LOCKED queue).

Why PostgreSQL and not a broker: PostgreSQL is already the source of truth; a job row is committed
in the same transaction as the request that creates it (and as the uploaded document it refers
to), so there is no window in which a run is accepted but not queued. Workers claim jobs with
FOR UPDATE SKIP LOCKED, so many workers never take the same job at once. Job timestamps use
clock_timestamp(): completion runs inside the workflow's transaction, where now() would be the
transaction's start time and hide the execution time.

Delivery is at-least-once. Duplicate side effects are prevented by database constraints: the
worker writes the run (unique idempotency_key), its approval (unique idempotency_key) and audit
rows in ONE transaction together with the fenced job completion (status='running' AND
locked_by=<this worker>). If the lease was lost, or another worker already wrote the run, the whole
transaction rolls back and nothing is duplicated.
"""

from __future__ import annotations

import datetime as dt
import random
import uuid
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.db import models as m
from backend.observability import JOBS

JobStatus = Literal["queued", "running", "succeeded", "dead"]
ACTIVE = ("queued", "running")


class QueueFull(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code, self.message = status_code, message


class JobView(BaseModel):
    job_id: str
    workflow: str
    status: JobStatus
    attempts: int
    max_attempts: int
    run_id: str | None
    last_error: str | None
    created_at: dt.datetime
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    queue_wait_s: float | None
    execution_s: float | None
    status_url: str
    result_url: str | None
    synthetic: bool = True


def view(job: m.WorkflowJob) -> JobView:
    wait = (job.started_at - job.created_at).total_seconds() if job.started_at else None
    run = (
        (job.finished_at - job.started_at).total_seconds()
        if job.finished_at and job.started_at
        else None
    )
    return JobView(
        job_id=job.id, workflow=job.workflow, status=job.status,  # type: ignore[arg-type]
        attempts=job.attempts, max_attempts=job.max_attempts, run_id=job.run_id,
        last_error=job.last_error, created_at=job.created_at, started_at=job.started_at,
        finished_at=job.finished_at, queue_wait_s=wait, execution_s=run,
        status_url=f"/jobs/{job.id}", result_url=f"/runs/{job.run_id}" if job.run_id else None,
    )  # fmt: skip


def get_job(session: Session, job_id: str) -> m.WorkflowJob | None:
    return session.get(m.WorkflowJob, job_id)


def enqueue(
    session: Session,
    settings: Settings,
    *,
    workflow: str,
    idempotency_key: str,
    requested_by: str,
    payload: dict[str, Any],
) -> tuple[m.WorkflowJob, bool]:
    """Adds a job in the caller's transaction (committed with the request). Returns (job, created).
    The same idempotency key returns the existing job. Backpressure: refuses with 503 when the
    queue is full and 429 when this user already has too many active jobs."""
    existing = session.scalar(
        select(m.WorkflowJob).where(m.WorkflowJob.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing, False
    active = select(func.count()).select_from(m.WorkflowJob).where(m.WorkflowJob.status.in_(ACTIVE))
    if (session.scalar(active) or 0) >= settings.queue_max_depth:
        JOBS.labels(workflow, "rejected_queue_full").inc()
        raise QueueFull(503, "workflow queue is full, retry later")
    mine = active.where(m.WorkflowJob.requested_by == requested_by)
    if (session.scalar(mine) or 0) >= settings.queue_max_per_user:
        JOBS.labels(workflow, "rejected_user_limit").inc()
        raise QueueFull(429, "too many active workflow jobs for this user")
    job = m.WorkflowJob(
        id=str(uuid.uuid4()), workflow=workflow, idempotency_key=idempotency_key,
        requested_by=requested_by, payload=payload, status="queued", attempts=0,
        max_attempts=settings.job_max_attempts,
    )  # fmt: skip
    try:
        with session.begin_nested():
            session.add(job)
            session.flush()
    except IntegrityError:  # a concurrent request with the same key won the race
        winner = session.scalar(
            select(m.WorkflowJob).where(m.WorkflowJob.idempotency_key == idempotency_key)
        )
        if winner is None:
            raise
        return winner, False
    session.refresh(job)
    JOBS.labels(workflow, "enqueued").inc()
    return job, True


# ---- worker side ------------------------------------------------------------------------------

CLAIM_SQL = text("""
UPDATE workflow_jobs AS j
   SET status = 'running', attempts = j.attempts + 1, locked_by = :worker,
       started_at = coalesce(j.started_at, clock_timestamp()),
       lease_expires_at = clock_timestamp() + make_interval(secs => :lease)
 WHERE j.id = (SELECT id FROM workflow_jobs
                WHERE status = 'queued' AND available_at <= clock_timestamp()
                ORDER BY available_at, created_at
                FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING j.id, j.workflow, j.idempotency_key, j.requested_by, j.payload, j.attempts,
          j.max_attempts, extract(epoch FROM (j.started_at - j.created_at)) AS queue_wait_s,
          extract(epoch FROM (clock_timestamp() - j.created_at)) AS age_at_claim_s
""")

COMPLETE_SQL = text("""
UPDATE workflow_jobs SET status = 'succeeded', run_id = :run_id, finished_at = clock_timestamp(),
       locked_by = NULL, lease_expires_at = NULL, last_error = NULL
 WHERE id = :id AND status = 'running' AND locked_by = :worker
""")

FAIL_SQL = text("""
UPDATE workflow_jobs
   SET status = CASE WHEN :permanent OR attempts >= max_attempts THEN 'dead' ELSE 'queued' END,
       available_at = clock_timestamp() + make_interval(secs => :delay),
       finished_at = CASE WHEN :permanent OR attempts >= max_attempts THEN clock_timestamp() END,
       locked_by = NULL, lease_expires_at = NULL, last_error = :error
 WHERE id = :id AND status = 'running' AND locked_by = :worker
RETURNING status
""")

REAP_SQL = text("""
UPDATE workflow_jobs
   SET status = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'queued' END,
       finished_at = CASE WHEN attempts >= max_attempts THEN clock_timestamp() END,
       available_at = clock_timestamp(), locked_by = NULL, lease_expires_at = NULL,
       last_error = 'LeaseExpired'
 WHERE status = 'running' AND lease_expires_at < clock_timestamp()
RETURNING id, workflow, status
""")


class ClaimedJob(BaseModel):
    id: str
    workflow: str
    idempotency_key: str
    requested_by: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    queue_wait_s: float
    age_at_claim_s: float = 0.0  # enqueue -> this claim (includes earlier failed attempts)


def claim(session: Session, worker_id: str, lease_s: float) -> ClaimedJob | None:
    row = session.execute(CLAIM_SQL, {"worker": worker_id, "lease": lease_s}).mappings().first()
    return ClaimedJob.model_validate(dict(row)) if row else None


def complete(session: Session, job_id: str, worker_id: str, run_id: str) -> bool:
    """Fenced: succeeds only if this worker still holds the job's lease."""
    res = session.execute(COMPLETE_SQL, {"id": job_id, "worker": worker_id, "run_id": run_id})
    return res.rowcount == 1  # type: ignore[attr-defined, no-any-return]


def backoff_s(attempt: int, base_s: float, cap_s: float = 300.0) -> float:
    """Exponential backoff with full jitter (avoids synchronized retry storms)."""
    return random.uniform(0, min(cap_s, base_s * 2 ** max(attempt - 1, 0)))  # noqa: S311 # nosec B311


def fail(
    session: Session,
    job_id: str,
    worker_id: str,
    error_type: str,
    *,
    permanent: bool,
    delay_s: float,
) -> str | None:
    """Requeues with a delay, or dead-letters when attempts are used up or the error is permanent.
    Only the exception type is stored (messages can contain document text)."""
    row = session.execute(
        FAIL_SQL,
        {"id": job_id, "worker": worker_id, "error": error_type[:80], "permanent": permanent,
         "delay": delay_s},
    ).first()  # fmt: skip
    return str(row[0]) if row else None


def reap_expired(session: Session) -> list[tuple[str, str, str]]:
    """Jobs whose worker died (lease expired) go back to the queue, or to dead when out of tries."""
    return [(str(r[0]), str(r[1]), str(r[2])) for r in session.execute(REAP_SQL).all()]
