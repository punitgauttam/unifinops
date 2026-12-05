"""Structured logs carry a correlation id: the HTTP request id, `job:<id>` in workers, and the run's
correlation id while a workflow runs. Caller-supplied ids are sanitised; exception messages are not
logged (they can contain document text)."""

from __future__ import annotations

import contextvars
import json
import logging
from typing import Any, cast

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.logging_setup import JsonFormatter, correlation, correlation_id, safe_request_id
from backend.observability import ObservabilityMiddleware
from backend.store import RunRec
from workflows.common import Orchestration


def _record(msg: str, exc: BaseException | None = None) -> logging.LogRecord:
    info = (type(exc), exc, None) if exc else None
    return logging.LogRecord("t", logging.ERROR, __file__, 1, msg, None, info)


def test_json_lines_have_timestamp_and_correlation_and_no_exception_text() -> None:
    fmt = JsonFormatter()
    with correlation("run-abc"):
        line = json.loads(fmt.format(_record("job_failed", ValueError("INVOICE TEXT 1058.40"))))
    assert line["correlation_id"] == "run-abc" and line["ts"].endswith("+00:00")
    assert line["error_type"] == "ValueError" and "INVOICE" not in json.dumps(line)
    assert json.loads(fmt.format(_record("x")))["correlation_id"] == "-"  # reset after the block


def test_request_ids_are_sanitised() -> None:
    assert safe_request_id("req-123_A.b:c") == "req-123_A.b:c"
    for bad in (None, "", "a" * 65, "x\ny", "id with spaces", '{"inject":1}'):
        generated = safe_request_id(bad)
        assert generated != bad and len(generated) == 32


def _app() -> TestClient:
    app = FastAPI()

    @app.get("/me")  # a real route template: metrics are process-global
    def probe() -> dict[str, str]:  # sync: runs in the thread pool, like the real routes
        return {"correlation_id": correlation_id.get()}

    app.add_middleware(ObservabilityMiddleware, max_inflight=4, admission_timeout=1.0,
                       max_body=1024)  # fmt: skip
    return TestClient(app)


def test_middleware_binds_and_echoes_the_request_id() -> None:
    client = _app()
    r = client.get("/me", headers={"X-Request-ID": "trace-42"})
    assert r.headers["x-request-id"] == "trace-42" and r.json()["correlation_id"] == "trace-42"
    r2 = client.get("/me", headers={"X-Request-ID": "bad id\r\nX-Evil: 1"})
    assert r2.headers["x-request-id"] == r2.json()["correlation_id"]
    assert len(r2.headers["x-request-id"]) == 32
    assert correlation_id.get() == "-"  # nothing leaks into the caller's context


def test_a_workflow_run_binds_its_correlation_id_in_its_own_context() -> None:
    run = RunRec(workflow="WF2", subject_type="requisition", subject_id="SYN-REQ-0101",
                 idempotency_key="k")  # fmt: skip
    ctx = contextvars.copy_context()
    ctx.run(Orchestration, cast(Any, None), run)
    assert ctx[correlation_id] == run.correlation_id
    assert correlation_id.get() == "-"


def test_workflow_entry_points_do_not_leak_the_run_correlation_id() -> None:
    from workflows import wf1_invoice, wf2_requisition, wf3_funds
    from workflows.common import isolated_context

    @isolated_context
    def entry() -> str:
        correlation_id.set("run-inside")
        return correlation_id.get()

    assert entry() == "run-inside" and correlation_id.get() == "-"
    for fn in (wf1_invoice.run_wf1, wf2_requisition.run_wf2, wf3_funds.run_wf3):
        assert getattr(fn, "__wrapped__", None) is not None, fn.__name__
