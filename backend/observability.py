"""Low-overhead metrics: HTTP, admission control, stage timings, DB pool, LLM calls, job queue.

Label values are bounded by construction: route *templates* (never raw paths), status classes,
fixed stage names, and code-defined details (workflow, agent, state, tool names) that must match a
short identifier pattern. User ids, run/invoice/correlation ids, tokens, prompts, document text,
and amounts are never labels. Metrics are for the internal network only (see the scaling docs).

Multi-process servers (uvicorn --workers N): set PROMETHEUS_MULTIPROC_DIR to an empty writable
folder before start; /metrics then aggregates all worker processes.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable, Iterator, MutableMapping
from contextlib import contextmanager
from typing import Any

from prometheus_client import (
    REGISTRY,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    multiprocess,
)
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from sqlalchemy import Engine, event, text

from backend.logging_setup import correlation_id, safe_request_id

log = logging.getLogger("unifinops.http")
SLOW_REQUEST_S = 2.0  # slow or failed requests are logged (route template only, no query/body)
Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

MULTIPROC = bool(os.environ.get("PROMETHEUS_MULTIPROC_DIR"))
LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300)

STAGES = frozenset({
    "auth", "db_session_acquire", "pdf_parse", "rag_embed", "rag_vector_query",
    "rag_fulltext_query", "llm_call", "tool_call", "agent", "workflow_state", "workflow_total",
    "queue_wait", "job_execution", "approval_persist", "rag_retrieve",
})  # fmt: skip
OUTCOMES = frozenset({"ready_for_human_review", "needs_more_information", "blocked", "reused",
                      "error"})  # fmt: skip
TOOL_OUTCOMES = frozenset({"ok", "rejected", "invalid_arguments", "error"})
_DETAIL = re.compile(r"^[A-Za-z0-9_.:\-]{1,48}$")
_MAX_DETAILS = 300
_seen_details: set[str] = set()

HTTP_REQUESTS = Counter(
    "unifinops_http_requests", "HTTP requests by route template and status class",
    ["method", "route", "status_class"],
)  # fmt: skip
HTTP_LATENCY = Histogram(
    "unifinops_http_request_duration_seconds", "HTTP request latency by route template",
    ["method", "route"], buckets=LATENCY_BUCKETS,
)  # fmt: skip
HTTP_INFLIGHT = Gauge(
    "unifinops_http_inflight_requests", "Requests being served (admitted)",
    multiprocess_mode="livesum",
)  # fmt: skip
HTTP_ADMISSION_WAIT = Histogram(
    "unifinops_http_admission_wait_seconds", "Time a request waited for an admission slot",
    buckets=LATENCY_BUCKETS,
)  # fmt: skip
HTTP_REJECTED = Counter(
    "unifinops_http_rejected", "Requests refused before work started", ["reason"]
)
STAGE_LATENCY = Histogram(
    "unifinops_stage_duration_seconds", "Duration of internal stages",
    ["stage", "detail"], buckets=LATENCY_BUCKETS,
)  # fmt: skip
DB_POOL_EVENTS = Counter("unifinops_db_pool_events", "Connection pool events", ["event"])
DB_POOL_CHECKED_OUT = Gauge(
    "unifinops_db_pool_checked_out", "Connections checked out of the pool",
    multiprocess_mode="livesum",
)  # fmt: skip
DB_POOL_WAIT = Histogram(
    "unifinops_db_pool_wait_seconds", "Time to obtain a pooled connection",
    buckets=LATENCY_BUCKETS,
)  # fmt: skip
LLM_LATENCY = Histogram(
    "unifinops_llm_call_duration_seconds", "Model provider call latency",
    ["model", "outcome"], buckets=LATENCY_BUCKETS,
)  # fmt: skip
LLM_INFLIGHT = Gauge(
    "unifinops_llm_inflight_calls", "Model calls in flight", ["model"], multiprocess_mode="livesum"
)
LLM_EVENTS = Counter(
    "unifinops_llm_events", "Retries, rate limits, timeouts, circuit and concurrency refusals",
    ["model", "event"],
)  # fmt: skip
LLM_TOKENS = Counter("unifinops_llm_tokens", "Tokens reported by the provider", ["model", "kind"])
JOBS = Counter("unifinops_jobs", "Workflow job transitions", ["workflow", "event"])
WORKFLOW_RUNS = Counter(
    "unifinops_workflow_runs", "Finished workflow requests by outcome (error = raised, not stored)",
    ["workflow", "mode", "outcome"],
)  # fmt: skip
JOB_END_TO_END = Histogram(
    "unifinops_job_end_to_end_seconds", "Queued job: enqueue to successful completion",
    ["workflow"], buckets=LATENCY_BUCKETS,
)  # fmt: skip
RAG_CHUNKS = Histogram(
    "unifinops_rag_retrieved_chunks", "Chunks returned per retrieval",
    buckets=(0, 1, 2, 3, 5, 8, 13, 21),
)  # fmt: skip
TOOL_CALLS = Counter(
    "unifinops_tool_calls", "Agent tool calls by outcome (rejected = not on the allowlist)",
    ["tool", "outcome"],
)  # fmt: skip
DB_QUERY = Histogram(
    "unifinops_db_query_duration_seconds", "SQL statement execution time (no statement labels)",
    buckets=(0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 30),
)  # fmt: skip
JOB_QUEUE_WAIT = Histogram(
    "unifinops_job_queue_wait_seconds", "Time from enqueue to a worker starting the job",
    ["workflow"], buckets=LATENCY_BUCKETS,
)  # fmt: skip
JOB_EXECUTION = Histogram(
    "unifinops_job_execution_seconds", "Worker execution time per attempt",
    ["workflow"], buckets=LATENCY_BUCKETS,
)  # fmt: skip


def label(value: str) -> str:
    """A bounded, safe label value: identifier-like and from a capped set, else 'other'."""
    if not _DETAIL.match(value):
        return "other"
    if value not in _seen_details:
        if len(_seen_details) >= _MAX_DETAILS:
            return "other"
        _seen_details.add(value)
    return value


@contextmanager
def span(stage: str, detail: str = "") -> Iterator[None]:
    """Times one internal stage into unifinops_stage_duration_seconds."""
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}")
    started = time.perf_counter()
    try:
        yield
    finally:
        STAGE_LATENCY.labels(stage, label(detail) if detail else "-").observe(
            time.perf_counter() - started
        )


def record_workflow(workflow: str, mode: str, outcome: str) -> None:
    """Counts a finished workflow request. Outcomes and modes are fixed sets."""
    WORKFLOW_RUNS.labels(
        workflow if workflow in ("WF1", "WF2", "WF3") else "other",
        mode if mode in ("inline", "queued") else "other",
        outcome if outcome in OUTCOMES else "other",
    ).inc()


def record_tool_call(tool: str, outcome: str) -> None:
    TOOL_CALLS.labels(label(tool), outcome if outcome in TOOL_OUTCOMES else "other").inc()


def observe_stage(stage: str, detail: str, seconds: float) -> None:
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}")
    STAGE_LATENCY.labels(stage, label(detail) if detail else "-").observe(max(seconds, 0.0))


# ---- database pool ----------------------------------------------------------------------------


def install_pool_metrics(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _connect(*_: Any) -> None:
        DB_POOL_EVENTS.labels("connect").inc()

    @event.listens_for(engine, "checkout")
    def _checkout(*_: Any) -> None:
        DB_POOL_EVENTS.labels("checkout").inc()
        DB_POOL_CHECKED_OUT.inc()

    @event.listens_for(engine, "checkin")
    def _checkin(*_: Any) -> None:
        DB_POOL_EVENTS.labels("checkin").inc()
        DB_POOL_CHECKED_OUT.dec()

    @event.listens_for(engine, "invalidate")
    def _invalidate(*_: Any) -> None:
        DB_POOL_EVENTS.labels("invalidate").inc()

    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn: Any, *_: Any) -> None:
        conn.info.setdefault("_q_started", []).append(time.perf_counter())

    @event.listens_for(engine, "after_cursor_execute")
    def _after(conn: Any, *_: Any) -> None:
        started = conn.info.get("_q_started")
        if started:
            DB_QUERY.observe(time.perf_counter() - started.pop())

    @event.listens_for(engine, "handle_error")
    def _error(context: Any) -> None:
        started = context.connection.info.get("_q_started") if context.connection else None
        if started:
            started.pop()


# ---- queue depth (read from PostgreSQL at scrape time) ----------------------------------------


class QueueCollector(Collector):
    """Job counts by status and the age of the oldest queued job, from the source of truth."""

    def __init__(self, engine_factory: Callable[[], Engine]) -> None:
        self._engine_factory = engine_factory

    def collect(self) -> Iterator[GaugeMetricFamily]:
        depth = GaugeMetricFamily(
            "unifinops_queue_jobs", "Workflow jobs by status", labels=["status"]
        )
        oldest = GaugeMetricFamily(
            "unifinops_queue_oldest_queued_age_seconds", "Age of the oldest queued job"
        )
        try:
            with self._engine_factory().connect() as conn:
                rows = conn.execute(text(
                    "SELECT status, count(*), "
                    "coalesce(extract(epoch FROM now() - min(created_at)), 0) "
                    "FROM workflow_jobs GROUP BY status"
                )).all()  # fmt: skip
        except Exception:  # metrics must never break the scrape or the app
            DB_POOL_EVENTS.labels("queue_metrics_error").inc()
            return
        statuses = {"queued": 0, "running": 0, "succeeded": 0, "dead": 0}
        age = 0.0
        for status, count, oldest_age in rows:
            statuses[str(status)] = int(str(count))
            if status == "queued":
                age = float(str(oldest_age))
        for status, count in statuses.items():
            depth.add_metric([status], count)
        oldest.add_metric([], age)
        yield depth
        yield oldest


_queue_registry = CollectorRegistry(auto_describe=False)
_queue_collector_installed = False


def metrics_payload(engine_factory: Callable[[], Engine] | None = None) -> bytes:
    global _queue_collector_installed
    if MULTIPROC:
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
        body = generate_latest(registry)
    else:
        body = generate_latest(REGISTRY)
    if engine_factory is not None:
        if not _queue_collector_installed:
            _queue_registry.register(QueueCollector(engine_factory))
            _queue_collector_installed = True
        body += generate_latest(_queue_registry)
    return body


# ---- ASGI middleware: request metrics, admission control, request size limit --------------------

EXEMPT = ("/health", "/metrics")


class ObservabilityMiddleware:
    """Records request metrics by route template and bounds concurrent requests per process.

    Admission: at most `max_inflight` requests run at once; others wait up to `admission_timeout`
    in the event loop (no thread, no DB connection held), then get 503 with Retry-After. Health and
    metrics are exempt so probes keep answering under load. Requests declaring a body larger than
    `max_body` are refused with 413 before the body is read."""

    def __init__(
        self, app: ASGIApp, max_inflight: int, admission_timeout: float, max_body: int
    ) -> None:
        self.app, self.max_inflight = app, max_inflight
        self.admission_timeout, self.max_body = admission_timeout, max_body
        self._sem: asyncio.Semaphore | None = None

    def _semaphore(self) -> asyncio.Semaphore:
        if self._sem is None:
            self._sem = asyncio.Semaphore(self.max_inflight)
        return self._sem

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        method: str = scope.get("method", "GET")
        if path.startswith(EXEMPT):
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        request_id = safe_request_id(headers.get(b"x-request-id", b"").decode("latin-1"))
        token = correlation_id.set(request_id)
        try:
            await self._admit(scope, receive, send, method, headers, request_id)
        finally:
            correlation_id.reset(token)

    async def _admit(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        method: str,
        headers: dict[bytes, bytes],
        request_id: str,
    ) -> None:
        length = headers.get(b"content-length")
        if length is not None and length.isdigit() and int(length) > self.max_body:
            HTTP_REJECTED.labels("too_large").inc()
            await _plain(send, 413, b'{"detail":"request body too large"}')
            return
        sem = self._semaphore()
        waited = time.perf_counter()
        try:
            await asyncio.wait_for(sem.acquire(), timeout=self.admission_timeout)
        except TimeoutError:
            HTTP_REJECTED.labels("busy").inc()
            await _plain(send, 503, b'{"detail":"server busy, retry later"}', retry_after=True)
            return
        HTTP_ADMISSION_WAIT.observe(time.perf_counter() - waited)
        status = {"code": 500}

        async def _send(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = int(message["status"])
                message["headers"] = [*message.get("headers", []),
                                      (b"x-request-id", request_id.encode())]  # fmt: skip
            await send(message)

        HTTP_INFLIGHT.inc()
        started = time.perf_counter()
        try:
            await self.app(scope, receive, _send)
        finally:
            HTTP_INFLIGHT.dec()
            sem.release()
            route = scope.get("route")
            template = getattr(route, "path_format", None) or getattr(route, "path", None)
            route_label = template if isinstance(template, str) else "unmatched"
            HTTP_LATENCY.labels(method, route_label).observe(time.perf_counter() - started)
            HTTP_REQUESTS.labels(method, route_label, f"{status['code'] // 100}xx").inc()
            elapsed = time.perf_counter() - started
            if status["code"] >= 500 or elapsed >= SLOW_REQUEST_S:
                log.warning("http_request method=%s route=%s status=%s duration_ms=%.0f",
                            method, route_label, status["code"], elapsed * 1000)  # fmt: skip


async def _plain(send: Send, status: int, body: bytes, retry_after: bool = False) -> None:
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    if retry_after:
        headers.append((b"retry-after", b"1"))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
