"""The dashboard against a live API (uvicorn in a thread) on PostgreSQL."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

from agents.testing import scenario_pdf
from backend.config import get_settings
from backend.db.seed import load_dataset
from backend.main import app
from rag.chunks import FIXTURE_CHUNKS, load_chunks
from rag.embedder import HashingEmbedder
from rag.ingest import ingest_chunks

pytestmark = pytest.mark.integration
DATA = get_settings().synthetic_data_dir
APP = str(Path(__file__).resolve().parents[2] / "frontend" / "streamlit_app.py")
USERS = {u["id"]: u for u in json.loads((DATA / "users.json").read_text("utf-8"))}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@pytest.fixture(scope="module")
def api_url(migrated_engine: Engine) -> Iterator[str]:
    with Session(migrated_engine) as session:
        load_dataset(session, DATA)
        ingest_chunks(session, load_chunks(FIXTURE_CHUNKS), HashingEmbedder())
        session.commit()
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    token = USERS["SYN-U-AP1"]["demo_token"]
    r = httpx.post(f"{url}/wf1/invoices", headers={"Authorization": f"Bearer {token}"},
                   files={"file": ("S04.pdf", scenario_pdf("S04"), "application/pdf")}, timeout=60)  # fmt: skip
    assert r.status_code == 200, r.text
    yield url
    server.should_exit = True
    thread.join(timeout=10)


def _as(at: AppTest, user_id: str, page: str = "Approvals") -> AppTest:
    u = USERS[user_id]
    at = at.sidebar.selectbox[0].select(f"{u['name']} - {u['role']}").run()
    return at.sidebar.radio[0].set_value(page).run()


def test_queue_shows_pending_request_with_evidence(
    api_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UNIFINOPS_API_URL", api_url)
    at = _as(AppTest.from_file(APP, default_timeout=60).run(), "SYN-U-FA1")
    assert not at.exception
    assert any("SYNTHETIC DATA" in e.value for e in at.error)
    assert any("pending request" in m.value for m in at.markdown)
    assert at.table, "findings table expected for the S04 price mismatch"
    approve = next(b for b in at.button if b.label == "Approve")
    assert not approve.disabled  # finance_approver may decide (the API still checks eligibility)


def test_non_decider_sees_disabled_actions(api_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UNIFINOPS_API_URL", api_url)
    at = _as(AppTest.from_file(APP, default_timeout=60).run(), "SYN-U-AP1")
    assert not at.exception
    assert all(b.disabled for b in at.button if b.label in ("Approve", "Reject"))


def test_overview_shows_live_counts_and_recent_runs(
    api_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UNIFINOPS_API_URL", api_url)
    at = _as(AppTest.from_file(APP, default_timeout=60).run(), "SYN-U-AU1", "Overview")
    assert not at.exception
    assert any("API ready" in s.value for s in at.success)
    labels = {m.label: m.value for m in at.metric}
    assert int(labels["Workflow runs"]) >= 1 and int(labels["Pending approvals"]) >= 1
    assert at.dataframe, "recent runs table expected"


def test_user_journey_submit_requisition_then_open_details(
    api_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UNIFINOPS_API_URL", api_url)
    at = _as(AppTest.from_file(APP, default_timeout=60).run(), "SYN-U-DA1", "Run a workflow")
    wf = next(r for r in at.radio if r.label == "Workflow")
    at = wf.set_value("WF2").run()
    req = next(s for s in at.selectbox if s.label == "Requisition")
    at = req.select("SYN-REQ-0103A").run()
    submit = next(b for b in at.button if b.label == "Submit WF2")
    assert not submit.disabled
    at = submit.click().run()
    assert not at.exception
    assert any("Executed inline" in c.value for c in at.caption)
    assert any("SYN-REQ-0103A" in s.value for s in [*at.success, *at.warning])
    at = next(b for b in at.button if b.label == "Open execution details").click().run()
    assert at.sidebar.radio[0].value == "Runs"
    assert any(m.label == "Execution mode" and m.value == "inline" for m in at.metric)
    # dept_admin cannot read the audit trail: the page says so instead of failing.
    assert any("cannot read the audit trail" in i.value for i in at.info)


def test_wrong_role_cannot_submit_from_the_ui(
    api_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UNIFINOPS_API_URL", api_url)
    at = _as(AppTest.from_file(APP, default_timeout=60).run(), "SYN-U-AU1", "Run a workflow")
    assert next(b for b in at.button if b.label == "Submit WF1").disabled
    assert any("Switch user" in w.value for w in at.warning)


def test_knowledge_and_monitoring_pages_use_real_endpoints(
    api_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UNIFINOPS_API_URL", api_url)
    at = _as(AppTest.from_file(APP, default_timeout=60).run(), "SYN-U-AU1", "Knowledge")
    next(t for t in at.text_input if t.label == "Query").input("competitive bidding threshold")
    at = next(b for b in at.button if b.label == "Search").click().run()
    assert not at.exception
    assert any("chunk(s) in" in c.value for c in at.caption)
    assert at.expander, "retrieved chunks expected"
    at = at.sidebar.radio[0].set_value("Monitoring").run()
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["HTTP requests"] != "unavailable"
    assert metrics["API p95"].endswith("ms")
