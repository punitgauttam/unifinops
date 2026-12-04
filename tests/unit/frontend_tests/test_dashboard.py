"""Dashboard: the client maps API errors honestly, and the app always shows the SYNTHETIC label."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from frontend.api_client import Api, ApiError, demo_users, packet_sections

APP = str(Path(__file__).resolve().parents[3] / "frontend" / "streamlit_app.py")


def handler(request: httpx.Request) -> httpx.Response:
    assert request.headers["Authorization"] == "Bearer tok"
    if request.url.path == "/approvals":
        return httpx.Response(200, json=[{"id": "a1", "status": request.url.params.get("status")}])
    if request.url.path == "/approvals/a1/decision":
        body: dict[str, Any] = json.loads(request.content)
        if body["decision"] == "approve":
            return httpx.Response(409, json={"detail": "not eligible for approval"})
        return httpx.Response(200, json={"status": "rejected", "decided_by": "SYN-U-FA1"})
    return httpx.Response(404, json={"detail": "not found"})


def api() -> Api:
    return Api("http://test", "tok", transport=httpx.MockTransport(handler))


def test_client_sends_token_and_reads_results() -> None:
    assert api().approvals("pending") == [{"id": "a1", "status": "pending"}]
    assert api().decide("a1", "reject", "")["status"] == "rejected"


def test_client_surfaces_refusals_with_status_and_detail() -> None:
    with pytest.raises(ApiError) as err:
        api().decide("a1", "approve", "please")
    assert err.value.status == 409 and "not eligible" in err.value.detail


def test_unreachable_api_is_reported_not_hidden() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(ApiError) as err:
        Api("http://test", "tok", transport=httpx.MockTransport(down)).me()
    assert err.value.status == 0 and "unreachable" in err.value.detail


def test_demo_users_are_the_synthetic_seed_users() -> None:
    users = demo_users()
    assert {u.role for u in users} >= {"ap_officer", "finance_approver", "procurement_reviewer",
                                       "fund_owner", "auditor", "dept_admin"}  # fmt: skip
    assert all(u.token.startswith("synthetic-demo-token") for u in users)


def test_packet_sections_order_and_omissions() -> None:
    packet = {"findings": [1], "notice": "x", "risk": {"score": "0.5"}, "budget": None}
    assert list(packet_sections(packet)) == ["findings", "risk"]


def test_app_renders_synthetic_label_without_an_api(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UNIFINOPS_API_URL", "http://127.0.0.1:9")  # nothing listens here
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    banners = [e.value for e in at.error]
    assert any("SYNTHETIC DATA" in b for b in banners)
    assert any("SYNTHETIC DATA" in c.value for c in at.caption)
    assert any("API unreachable" in w.value for w in at.warning)
