"""Capture poster evidence: one WF1 run through the HTTP API against the local PostgreSQL database,
a human decision, and the resulting audit trail, written to reports/audit_trail_example.json.

Requires `make up db` first. Uses the SYNTHETIC injection scenario S12 (clean facts, approval-
injection note) so the trail shows the agents, the deterministic checks, the pending approval
request, and the separately audited human decision. Mocked LLM; no provider or key.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from fastapi.testclient import TestClient

from agents.testing import scenario_pdf
from backend.config import REPO_ROOT, get_settings
from backend.main import app

SCENARIO = "S12"
OUT = REPO_ROOT / "reports" / "audit_trail_example.json"
KEEP = ("actor", "actor_type", "action", "payload", "evidence_refs", "model_version")


def _tokens() -> dict[str, str]:
    users = json.loads((get_settings().synthetic_data_dir / "users.json").read_text("utf-8"))
    return {u["role"]: u["demo_token"] for u in users}


def main() -> int:
    tokens = _tokens()

    def auth(role: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {tokens[role]}"}

    client = TestClient(app)
    pdf = scenario_pdf(SCENARIO)
    r = client.post("/wf1/invoices", headers=auth("ap_officer"),
                    files={"file": (f"{SCENARIO}.pdf", pdf, "application/pdf")})  # fmt: skip
    if r.status_code != 200:
        print(f"upload failed: {r.status_code} {r.text}")
        return 1
    run: dict[str, Any] = r.json()
    decision = client.post(f"/approvals/{run['approval_id']}/decision",
                           headers=auth("finance_approver"),
                           json={"decision": "approve", "note": "Evidence reviewed (synthetic demo)."})  # fmt: skip
    trail = client.get(f"/audit/{run['correlation_id']}", headers=auth("auditor"))
    if trail.status_code != 200:
        print(f"audit read failed: {trail.status_code} {trail.text}")
        return 1
    events = [{k: e.get(k) for k in KEEP} for e in trail.json()]
    OUT.write_text(
        json.dumps(
            {
                "synthetic": True,
                "notice": "SYNTHETIC data and mocked LLM. Captured through the API against the "
                "local PostgreSQL database. Approval here does not release any payment.",
                "scenario": SCENARIO,
                "outcome": run["outcome"],
                "reused_existing_run": run.get("reused", False),
                "human_decision_http_status": decision.status_code,
                "agents": [
                    {k: a[k] for k in ("agent", "status", "tool_calls", "rejected_calls")}
                    for a in run["agents"]
                ],  # fmt: skip
                "event_count": len(events),
                "events": events,
            },
            indent=2,
        )
        + "\n",
        "utf-8",
        newline="\n",
    )
    print(f"wrote {OUT.relative_to(REPO_ROOT).as_posix()} ({len(events)} events, outcome "
          f"{run['outcome']}, decision HTTP {decision.status_code})")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
