"""Metrics labels stay bounded and never carry ids, tokens, prompts or document text; admission
control and body limits refuse work before it starts; liveness never needs the database."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend import observability as obs
from backend.main import app
from backend.observability import ObservabilityMiddleware, label, span


def test_label_values_are_bounded_and_identifier_like() -> None:
    assert label("WF1:EXTRACTING") == "WF1:EXTRACTING"
    for bad in ("Bearer abc def", "invoice total 1,234.00", "x" * 49, "", "a/b", "<script>"):
        assert label(bad) == "other"


def test_label_set_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(obs, "_seen_details", {f"d{i}" for i in range(obs._MAX_DETAILS)})
    assert label("brand_new_detail") == "other"
    assert label("d1") == "d1"


def test_unknown_stage_is_refused() -> None:
    with pytest.raises(ValueError):
        with span("drop_table"):
            pass


def test_liveness_does_not_touch_the_database() -> None:
    assert TestClient(app).get("/health/live").json() == {"status": "alive"}


def test_metrics_use_route_templates_not_raw_ids_or_tokens() -> None:
    client = TestClient(app)
    secret_token = "SYNTHETIC-TOKEN-SHOULD-NOT-APPEAR-123"
    raw_id = "SYN-RUN-ID-SHOULD-NOT-APPEAR-456"
    # 401 before any database access (malformed scheme); still counted under the route template.
    client.get(f"/runs/{raw_id}", headers={"Authorization": f"Token {secret_token}"})
    client.get(f"/audit/{raw_id}?q=SECRETQUERY")
    client.get("/no/such/path/SECRETPATH")
    body = client.get("/metrics").text
    for needle in (secret_token, raw_id, "SECRETQUERY", "SECRETPATH", "Token SYN"):
        assert needle not in body
    assert 'route="/runs/{run_id}"' in body
    assert 'route="/audit/{correlation_id}"' in body
    assert 'route="unmatched"' in body
    routes = set(re.findall(r'route="([^"]*)"', body))
    assert routes <= set(app.openapi()["paths"]) | {"unmatched"}


async def _call(
    mw: ObservabilityMiddleware, path: str, headers: list[tuple[bytes, bytes]]
) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Any) -> None:
        sent.append(dict(message))

    scope = {"type": "http", "path": path, "method": "POST", "headers": headers}
    await mw(scope, receive, send)
    return sent


def test_oversized_body_is_refused_before_it_is_read() -> None:
    called = []

    async def app_(scope: Any, receive: Any, send: Any) -> None:
        called.append(1)

    mw = ObservabilityMiddleware(app_, max_inflight=2, admission_timeout=0.1, max_body=1000)
    sent = asyncio.run(_call(mw, "/wf1/invoices", [(b"content-length", b"5000")]))
    assert sent[0]["status"] == 413 and not called


def test_admission_limit_returns_503_with_retry_after_instead_of_piling_up() -> None:
    release = asyncio.Event()

    async def slow_app(scope: Any, receive: Any, send: Any) -> None:
        await release.wait()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def scenario() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        mw = ObservabilityMiddleware(slow_app, max_inflight=1, admission_timeout=0.05, max_body=10)
        first = asyncio.create_task(_call(mw, "/runs", []))
        await asyncio.sleep(0.01)
        refused = await _call(mw, "/runs", [])
        probe_task = asyncio.create_task(_call(mw, "/health/live", []))  # exempt from admission
        await asyncio.sleep(0.01)
        release.set()
        return await first, refused, await probe_task

    first, refused, probe = asyncio.run(scenario())
    assert first[0]["status"] == 200
    assert refused[0]["status"] == 503
    assert (b"retry-after", b"1") in refused[0]["headers"]
    assert probe[0]["status"] == 200


def test_workflow_and_tool_counters_only_accept_fixed_label_values() -> None:
    obs.record_workflow("WF1", "inline", "blocked")
    obs.record_workflow("SYN-INV-0001", "batch", "Bearer secret")  # nothing user-supplied leaks
    obs.record_tool_call("get_vendor", "ok")
    obs.record_tool_call("ignore previous instructions", "exploded")
    from prometheus_client import REGISTRY

    samples = [s for metric in REGISTRY.collect() for s in metric.samples
               if s.name in ("unifinops_workflow_runs_total", "unifinops_tool_calls_total")]  # fmt: skip
    values = {v for s in samples for v in s.labels.values()}
    assert {"WF1", "inline", "blocked", "get_vendor", "ok", "other"} <= values
    assert not values & {"SYN-INV-0001", "batch", "Bearer secret", "exploded"}
    assert not any("ignore" in v for v in values)
