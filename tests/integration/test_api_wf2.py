"""WF2 through the HTTP API against PostgreSQL: roles, checklist, reviewer decision, audit."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.db.seed import load_dataset
from backend.main import app
from rag.chunks import FIXTURE_CHUNKS, load_chunks
from rag.embedder import HashingEmbedder
from rag.ingest import ingest_chunks

pytestmark = pytest.mark.integration
DATA = get_settings().synthetic_data_dir
TOKENS = {u["id"]: u["demo_token"] for u in json.loads((DATA / "users.json").read_text("utf-8"))}


def auth(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKENS[user_id]}"}


@pytest.fixture(scope="module")
def client(migrated_engine: Engine) -> Iterator[TestClient]:
    with Session(migrated_engine) as session:
        load_dataset(session, DATA)
        ingest_chunks(session, load_chunks(FIXTURE_CHUNKS), HashingEmbedder())
        session.commit()
    yield TestClient(app)


def check(client: TestClient, req_id: str, user: str = "SYN-U-DA1") -> Any:
    return client.post(f"/wf2/requisitions/{req_id}/check", headers=auth(user))


def test_roles_and_validation(client: TestClient) -> None:
    assert check(client, "SYN-REQ-0101", user="SYN-U-AP1").status_code == 403
    assert check(client, "SYN-REQ-9999").status_code == 404
    assert check(client, "../etc").status_code in (404, 422)


def test_bid_required_needs_information_and_cannot_be_approved(client: TestClient) -> None:
    r = check(client, "SYN-REQ-0102")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "needs_more_information"
    missing = [c["item"] for c in body["details"]["checklist"] if c["status"] == "missing"]
    assert missing == ["Competitive bid documentation or sole-source justification"]
    approve = client.post(f"/approvals/{body['approval_id']}/decision", headers=auth("SYN-U-PR1"),
                          json={"decision": "approve"})  # fmt: skip
    assert approve.status_code == 409


def test_clean_requisition_reviewer_decides(client: TestClient) -> None:
    body = check(client, "SYN-REQ-0101").json()
    assert body["outcome"] == "ready_for_human_review"
    wrong_role = client.post(f"/approvals/{body['approval_id']}/decision",
                             headers=auth("SYN-U-FA1"), json={"decision": "approve"})  # fmt: skip
    assert wrong_role.status_code == 403
    ok = client.post(f"/approvals/{body['approval_id']}/decision", headers=auth("SYN-U-PR1"),
                     json={"decision": "approve", "note": "Quotes on file (synthetic)."})  # fmt: skip
    assert ok.status_code == 200 and ok.json()["decided_by"] == "SYN-U-PR1"
    again = check(client, "SYN-REQ-0101").json()
    assert again["reused"] and again["run_id"] == body["run_id"]
    trail = client.get(f"/audit/{body['correlation_id']}", headers=auth("SYN-U-AU1")).json()
    actions = [e["action"] for e in trail]
    assert actions[0] == "workflow_started" and "deterministic_checks" in actions
    assert "human_decision" in actions and "human_decision_refused" in actions
