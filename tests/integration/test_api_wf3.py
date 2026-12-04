"""WF3 through the HTTP API against PostgreSQL: roles, owner-scoped acknowledgement, audit."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.db.seed import load_dataset
from backend.main import app

pytestmark = pytest.mark.integration
DATA = get_settings().synthetic_data_dir
TOKENS = {u["id"]: u["demo_token"] for u in json.loads((DATA / "users.json").read_text("utf-8"))}


def auth(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKENS[user_id]}"}


@pytest.fixture(scope="module")
def client(migrated_engine: Engine) -> Iterator[TestClient]:
    with Session(migrated_engine) as session:
        load_dataset(session, DATA)
        session.commit()
    yield TestClient(app)


def test_ap_officer_cannot_start_a_scan(client: TestClient) -> None:
    assert client.post("/wf3/scans", headers=auth("SYN-U-AP1")).status_code == 403


def test_scan_ranks_funds_and_scopes_acknowledgement(client: TestClient) -> None:
    r = client.post("/wf3/scans", headers=auth("SYN-U-FO1"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["details"]["at_risk_ranked"] == ["SYN-F-05", "SYN-F-03", "SYN-F-10", "SYN-F-07"]
    assert body["outcome"] == "ready_for_human_review"
    briefs = {b["owner_user_id"]: b for b in body["details"]["owner_briefs"]}
    fo1 = briefs["SYN-U-FO1"]["approval_id"]

    again = client.post("/wf3/scans", headers=auth("SYN-U-FO2")).json()
    assert again["reused"] and again["run_id"] == body["run_id"]

    wrong_owner = client.post(f"/approvals/{fo1}/decision", headers=auth("SYN-U-FO2"),
                              json={"decision": "approve"})  # fmt: skip
    assert wrong_owner.status_code == 403
    ok = client.post(f"/approvals/{fo1}/decision", headers=auth("SYN-U-FO1"),
                     json={"decision": "approve", "note": "Reviewed (synthetic)."})  # fmt: skip
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "approved" and ok.json()["decided_by"] == "SYN-U-FO1"

    trail = client.get(f"/audit/{body['correlation_id']}", headers=auth("SYN-U-AU1")).json()
    actions = [e["action"] for e in trail]
    assert "fund_scan" in actions and actions.count("owner_brief_completed") == 2
    assert "human_decision_refused" in actions and "human_decision" in actions
