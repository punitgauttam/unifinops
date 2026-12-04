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


def _as(at: AppTest, user_id: str) -> AppTest:
    u = USERS[user_id]
    return at.sidebar.selectbox[0].select(f"{u['name']} - {u['role']}").run()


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
