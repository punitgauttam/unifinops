"""Workflow worker: claims durable jobs from PostgreSQL and runs the existing state machines.

    python -m workflows.worker            # run until SIGTERM/SIGINT (graceful drain)
    python -m workflows.worker --check    # same check as workflows.healthcheck (slower: full imports)

Each job thread opens its own short-lived sessions; no SQLAlchemy Session is shared between
threads or passed across the queue. One job = one transaction for the workflow's rows plus the
fenced completion, so a crash leaves nothing half-written; the lease then expires and the job is
retried (bounded) or dead-lettered. Provider protection (concurrency cap, retries, circuit
breaker) applies inside the workflow exactly as in the API.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import socket
import sys
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend import jobs
from backend.api.deps import workflow_deps
from backend.config import Settings, get_settings
from backend.db.session import get_engine
from backend.logging_setup import configure_logging, correlation, correlation_id
from backend.observability import (
    JOB_END_TO_END,
    JOB_EXECUTION,
    JOB_QUEUE_WAIT,
    JOBS,
    record_workflow,
)
from backend.store import SqlStore
from workflows.common import WorkflowResult
from workflows.execution import PermanentJobError, execute
from workflows.healthcheck import HEARTBEAT, healthy

log = logging.getLogger("unifinops.worker")
Executor = Callable[[Any, str, dict[str, Any], str, str], WorkflowResult]


class LeaseLost(Exception):
    """Another worker took over this job (our lease expired); our transaction is discarded."""


class Worker:
    def __init__(
        self,
        settings: Settings | None = None,
        worker_id: str | None = None,
        executor: Executor = execute,
        session_factory: Callable[[], Session] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.executor = executor
        self._factory = session_factory or sessionmaker(bind=get_engine(), expire_on_commit=False)
        self.stop = threading.Event()

    def _session(self) -> Session:
        return self._factory()

    # ---- one job --------------------------------------------------------------------------------

    def claim_one(self) -> jobs.ClaimedJob | None:
        with self._session() as session:
            job = jobs.claim(session, self.worker_id, self.settings.job_lease_s)
            session.commit()
        if job is not None:
            JOB_QUEUE_WAIT.labels(job.workflow).observe(max(job.queue_wait_s, 0.0))
            JOBS.labels(job.workflow, "started").inc()
        return job

    def process(self, job: jobs.ClaimedJob) -> str:
        """Runs one claimed job. Returns the job's resulting status. Log lines carry `job:<id>`
        until the workflow binds its run's correlation id."""
        with correlation(f"job:{job.id}"):
            return self._process(job)

    def _process(self, job: jobs.ClaimedJob) -> str:
        started = time.perf_counter()
        try:
            run_id, outcome = self._execute_and_complete(job)
        except LeaseLost:
            JOBS.labels(job.workflow, "lease_lost").inc()
            log.warning("job_lease_lost job_id=%s workflow=%s", job.id, job.workflow)
            return "lease_lost"
        except IntegrityError:
            # Another execution already wrote this run (at-least-once delivery): adopt its result.
            status = self._adopt_existing_run(job)
            JOBS.labels(job.workflow, f"duplicate_{status}").inc()
            if status == "succeeded":
                record_workflow(job.workflow, "queued", "reused")
            return status
        except Exception as exc:  # crash inside the workflow: rolled back, retry or dead-letter
            return self._fail(job, exc)
        finally:
            JOB_EXECUTION.labels(job.workflow).observe(time.perf_counter() - started)
        JOBS.labels(job.workflow, "succeeded").inc()
        JOB_END_TO_END.labels(job.workflow).observe(
            max(job.age_at_claim_s, 0.0) + time.perf_counter() - started
        )
        record_workflow(job.workflow, "queued", outcome)
        log.info("job_succeeded job_id=%s workflow=%s run_id=%s", job.id, job.workflow, run_id)
        return "succeeded"

    def _execute_and_complete(self, job: jobs.ClaimedJob) -> tuple[str, str]:
        with self._session() as session:
            try:
                result = self.executor(
                    workflow_deps(session, self.settings), job.workflow, job.payload, job.requested_by,
                    job.idempotency_key,
                )  # fmt: skip
                correlation_id.set(result.correlation_id)  # rest of this job's log lines
                if not jobs.complete(session, job.id, self.worker_id, result.run_id):
                    raise LeaseLost(job.id)
                session.commit()
            except BaseException:
                session.rollback()
                raise
        return result.run_id, "reused" if result.reused else result.outcome

    def _adopt_existing_run(self, job: jobs.ClaimedJob) -> str:
        with self._session() as session:
            run = SqlStore(session).get_run_by_key(job.idempotency_key)
            if (
                run is not None
                and run.result
                and jobs.complete(session, job.id, self.worker_id, run.id)
            ):
                session.commit()
                return "succeeded"
            session.rollback()
        return self._fail(job, RuntimeError("duplicate run without result"))

    def _fail(self, job: jobs.ClaimedJob, exc: BaseException) -> str:
        permanent = isinstance(exc, PermanentJobError)
        delay = 0.0 if permanent else jobs.backoff_s(job.attempts, self.settings.job_retry_base_s)
        with self._session() as session:
            status = jobs.fail(session, job.id, self.worker_id, type(exc).__name__,
                               permanent=permanent, delay_s=delay)  # fmt: skip
            session.commit()
        event = "dead" if status == "dead" else "retried" if status == "queued" else "lease_lost"
        JOBS.labels(job.workflow, event).inc()
        if status == "dead":
            record_workflow(job.workflow, "queued", "error")
        log.warning("job_failed job_id=%s workflow=%s error_type=%s status=%s",
                    job.id, job.workflow, type(exc).__name__, status)  # fmt: skip
        return status or "lease_lost"

    def reap(self) -> int:
        with self._session() as session:
            reaped = jobs.reap_expired(session)
            session.commit()
        for _, workflow, status in reaped:
            JOBS.labels(workflow, "reaped_dead" if status == "dead" else "reaped_requeued").inc()
        return len(reaped)

    # ---- loops ------------------------------------------------------------------------------------

    def run_once(self) -> str | None:
        job = self.claim_one()
        return self.process(job) if job else None

    def _loop(self) -> None:
        while not self.stop.is_set():
            try:
                if self.run_once() is None:
                    self.stop.wait(self.settings.worker_poll_interval_s)
            except Exception as exc:  # database unavailable etc.: back off, never spin
                log.warning("worker_loop_error error_type=%s", type(exc).__name__)
                self.stop.wait(min(30.0, self.settings.worker_poll_interval_s * 10))

    def run_forever(self, drain_timeout_s: float | None = None) -> None:
        threads = [threading.Thread(target=self._loop, name=f"job-{i}", daemon=True)
                   for i in range(self.settings.worker_concurrency)]  # fmt: skip
        for t in threads:
            t.start()
        reap_every = max(5.0, self.settings.job_lease_s / 4)
        next_reap = 0.0
        while not self.stop.is_set():
            HEARTBEAT.parent.mkdir(parents=True, exist_ok=True)
            HEARTBEAT.write_text(str(time.time()), encoding="utf-8")
            if time.monotonic() >= next_reap:
                try:
                    self.reap()
                except Exception as exc:
                    log.warning("reaper_error error_type=%s", type(exc).__name__)
                next_reap = time.monotonic() + reap_every
            self.stop.wait(1.0)
        deadline = time.monotonic() + (drain_timeout_s or self.settings.job_lease_s)
        for (
            t
        ) in threads:  # graceful drain: no new claims; running jobs finish or their lease expires
            t.join(timeout=max(0.0, deadline - time.monotonic()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UniFinOps workflow worker")
    parser.add_argument("--check", action="store_true", help="exit 0 if the heartbeat is fresh")
    args = parser.parse_args(argv)
    if args.check:
        return 0 if healthy() else 1
    configure_logging(get_settings().log_level)
    worker = Worker()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: worker.stop.set())
    port = os.environ.get("WORKER_METRICS_PORT")
    if port:
        from prometheus_client import start_http_server

        start_http_server(int(port))  # internal network only
    log.info("worker_started concurrency=%s", worker.settings.worker_concurrency)
    worker.run_forever()
    log.info("worker_stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
