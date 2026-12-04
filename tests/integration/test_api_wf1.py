"""WF1 through the HTTP API against PostgreSQL + pgvector, with role checks and audit."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from agents.testing import scenario_pdf
from backend.config import get_settings
from backend.db.seed import load_dataset
from backend.main import app
from rag.chunks import FIXTURE_CHUNKS, load_chunks
from rag.embedder import HashingEmbedder
from rag.ingest import ingest_chunks

pytestmark = pytest.mark.integration
DATA = get_settings().synthetic_data_dir
USERS = {u["role"]: u["demo_token"] for u in json.loads((DATA / "users.json").read_text("utf-8"))}


def auth(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {USERS[role]}"}


@pytest.fixture(scope="module")
def client(migrated_engine: Engine) -> Iterator[TestClient]:
    with Session(migrated_engine) as session:
        load_dataset(session, DATA)
        ingest_chunks(session, load_chunks(FIXTURE_CHUNKS), HashingEmbedder())
        session.commit()
    yield TestClient(app)


def upload(client: TestClient, sid: str, role: str = "ap_officer") -> Any:
    return client.post(
        "/wf1/invoices",
        headers=auth(role),
        files={"file": (f"{sid}.pdf", scenario_pdf(sid), "application/pdf")},
    )


def test_requires_authentication(client: TestClient) -> None:
    assert client.get("/approvals").status_code == 401
    assert client.get("/approvals", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_only_ap_officer_can_upload(client: TestClient) -> None:
    assert upload(client, "S01", role="dept_admin").status_code == 403


def test_rejects_non_pdf(client: TestClient) -> None:
    r = client.post(
        "/wf1/invoices",
        headers=auth("ap_officer"),
        files={"file": ("x.pdf", b"hello", "application/pdf")},
    )
    assert r.status_code == 415


def test_clean_invoice_flow_and_human_approval(client: TestClient) -> None:
    r = upload(client, "S01")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "ready_for_human_review" and body["citations"]
    approval_id = body["approval_id"]

    # idempotent retry: same PDF returns the same run
    again = upload(client, "S01").json()
    assert again["run_id"] == body["run_id"] and again["reused"] is True

    decision = {"decision": "approve", "note": "SYNTHETIC test approval"}
    assert (
        client.post(
            f"/approvals/{approval_id}/decision", json=decision, headers=auth("ap_officer")
        ).status_code
        == 403
    )
    ok = client.post(
        f"/approvals/{approval_id}/decision", json=decision, headers=auth("finance_approver")
    )
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    assert ok.json()["decided_by"] == "SYN-U-FA1"
    assert (
        client.post(
            f"/approvals/{approval_id}/decision", json=decision, headers=auth("finance_approver")
        ).status_code
        == 409
    )

    trail = client.get(f"/audit/{body['correlation_id']}", headers=auth("auditor")).json()
    actions = [e["action"] for e in trail]
    assert actions[0] == "workflow_started" and "human_decision" in actions
    human = next(e for e in trail if e["action"] == "human_decision")
    assert human["actor"] == "user:SYN-U-FA1" and human["actor_type"] == "user"
    assert human["payload"]["agent_recommendation"] == "ready_for_human_review"
    agent_events = [e for e in trail if e["actor_type"] == "agent"]
    assert agent_events and all(e["model_version"] == "mock-llm-v1" for e in agent_events)
    risk = next(e for e in trail if e["action"] == "risk_scored")
    assert risk["model_version"] == "iforest-v1"
    assert set(risk["payload"]["scores"][0]["features"]) == {
        "amount_usd", "days_since_vendor_onboarded", "invoices_last_30d", "po_match_ratio",
        "is_duplicate",
    }  # fmt: skip
    assert (
        client.get(f"/audit/{body['correlation_id']}", headers=auth("dept_admin")).status_code
        == 403
    )


def test_blocked_invoice_cannot_be_approved(client: TestClient) -> None:
    body = upload(client, "S03").json()
    assert body["outcome"] == "blocked"
    url = f"/approvals/{body['approval_id']}/decision"
    refused = client.post(url, json={"decision": "approve"}, headers=auth("finance_approver"))
    assert refused.status_code == 409
    assert (
        client.post(url, json={"decision": "reject"}, headers=auth("finance_approver")).json()[
            "status"
        ]
        == "rejected"
    )
    trail = client.get(f"/audit/{body['correlation_id']}", headers=auth("auditor")).json()
    assert "human_decision_refused" in [e["action"] for e in trail]


@pytest.mark.parametrize("sid", ["S04", "S08", "S10", "S12", "S13"])
def test_scenarios_through_api_match_labels(client: TestClient, sid: str) -> None:
    from agents.testing import scenario

    body = upload(client, sid).json()
    assert body["outcome"] == scenario(sid)["expected_outcome"]
    assert sorted(f["code"] for f in body["findings"]) == scenario(sid)["expected_flags"]
