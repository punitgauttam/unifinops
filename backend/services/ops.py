"""Read-only operational views for the dashboard: aggregate counts, recent-run latency, run timing.

Aggregates only: no record content leaves through the summary. Every query is bounded (counts use
indexes on status columns; latency percentiles read at most LATENCY_SAMPLE of the newest runs).
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from backend import jobs
from backend.db import models as m

LATENCY_SAMPLE = 500

LATENCY_SQL = text("""
SELECT count(*) AS n,
       avg(l) AS mean,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY l) AS p50,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY l) AS p95,
       max(l) AS max
  FROM (SELECT (result->>'latency_s')::float AS l
          FROM workflow_runs
         WHERE result ? 'latency_s'
         ORDER BY created_at DESC
         LIMIT :sample) AS recent
""")


class LatencyStats(BaseModel):
    sample: int
    mean_s: float | None
    p50_s: float | None
    p95_s: float | None
    max_s: float | None


class OpsSummary(BaseModel):
    as_of: dt.datetime
    execution_mode: str
    runs_total: int
    runs_by_workflow: dict[str, int]
    runs_by_outcome: dict[str, int]
    approvals_by_status: dict[str, int]
    jobs_by_status: dict[str, int]
    workflow_latency: LatencyStats
    synthetic: bool = True
    notes: list[str] = [
        "Workflow latency is the server-side run time recorded in each run (latency_s), over the "
        f"newest {LATENCY_SAMPLE} runs; it excludes queue wait.",
        "Outcomes are recommendations for a human (blocked is a result, not a system failure). "
        "System failures are jobs in status 'dead'.",
    ]


def _counts(session: Session, column: Any) -> dict[str, int]:
    rows = session.execute(select(column, func.count()).group_by(column)).all()
    return {str(k): int(str(v)) for k, v in rows if k is not None}


def summary(session: Session, execution_mode: str) -> OpsSummary:
    by_workflow = _counts(session, m.WorkflowRun.workflow)
    lat = session.execute(LATENCY_SQL, {"sample": LATENCY_SAMPLE}).mappings().one()

    def _f(key: str) -> float | None:
        return None if lat[key] is None else round(float(lat[key]), 4)

    return OpsSummary(
        as_of=dt.datetime.now(dt.UTC),
        execution_mode=execution_mode,
        runs_total=sum(by_workflow.values()),
        runs_by_workflow=by_workflow,
        runs_by_outcome=_counts(session, m.WorkflowRun.outcome),
        approvals_by_status=_counts(session, m.Approval.status),
        jobs_by_status=_counts(session, m.WorkflowJob.status),
        workflow_latency=LatencyStats(
            sample=int(lat["n"]),
            mean_s=_f("mean"),
            p50_s=_f("p50"),
            p95_s=_f("p95"),
            max_s=_f("max"),
        ),  # fmt: skip
    )


def recent_runs(
    session: Session, workflow: str | None, subject_type: str | None, limit: int
) -> list[dict[str, Any]]:
    """Newest runs as summaries (no evidence packets)."""
    query = select(m.WorkflowRun).order_by(m.WorkflowRun.created_at.desc()).limit(limit)
    if workflow:
        query = query.where(m.WorkflowRun.workflow == workflow)
    if subject_type:
        query = query.where(m.WorkflowRun.subject_type == subject_type)
    return [
        {"id": r.id, "workflow": r.workflow, "subject_type": r.subject_type,
         "subject_id": r.subject_id, "state": r.state, "outcome": r.outcome,
         "correlation_id": r.correlation_id, "created_at": r.created_at.isoformat(),
         "latency_s": (r.result or {}).get("latency_s"),
         "approval_id": (r.result or {}).get("approval_id")}
        for r in session.scalars(query)
    ]  # fmt: skip


def run_execution(session: Session, run: m.WorkflowRun) -> dict[str, Any]:
    """How a run was executed: queued (with job timings) or inline (request-bound)."""
    job = session.scalar(
        select(m.WorkflowJob)
        .where(m.WorkflowJob.run_id == run.id)
        .order_by(m.WorkflowJob.created_at)
        .limit(1)
    )
    return {
        "mode": "queued" if job is not None else "inline",
        "created_at": run.created_at.isoformat(),
        "updated_at": run.updated_at.isoformat(),
        "latency_s": (run.result or {}).get("latency_s"),
        "job": jobs.view(job).model_dump(mode="json") if job is not None else None,
    }
