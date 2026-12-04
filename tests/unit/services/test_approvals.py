import datetime as dt

import pytest

from backend.services.approvals import Actor, ApprovalError, decide
from backend.store import ApprovalRec

NOW = dt.datetime(2026, 3, 31, tzinfo=dt.UTC)
APPROVER = Actor(id="SYN-U-FA1", role="finance_approver")


def approval(
    recommendation: str = "ready_for_human_review", status: str = "pending"
) -> ApprovalRec:
    return ApprovalRec(
        workflow_run_id="run", subject_type="invoice", subject_id="inv", recommendation=recommendation,
        required_role="finance_approver", packet={}, status=status, idempotency_key="k",  # type: ignore[arg-type]
    )  # fmt: skip


def test_authorized_role_can_approve_ready_item() -> None:
    out = decide(approval(), APPROVER, "approve", "ok", NOW)
    assert out.status == "approved" and out.decided_by == "SYN-U-FA1" and out.decided_at == NOW


def test_wrong_role_is_forbidden() -> None:
    with pytest.raises(ApprovalError) as exc:
        decide(approval(), Actor(id="SYN-U-AP1", role="ap_officer"), "approve", None, NOW)
    assert exc.value.status_code == 403


@pytest.mark.parametrize("recommendation", ["blocked", "needs_more_information"])
def test_cannot_approve_when_not_eligible(recommendation: str) -> None:
    with pytest.raises(ApprovalError) as exc:
        decide(approval(recommendation), APPROVER, "approve", None, NOW)
    assert exc.value.status_code == 409


def test_can_reject_blocked_item() -> None:
    assert decide(approval("blocked"), APPROVER, "reject", "dup", NOW).status == "rejected"


def test_cannot_decide_twice() -> None:
    with pytest.raises(ApprovalError) as exc:
        decide(approval(status="approved"), APPROVER, "reject", None, NOW)
    assert exc.value.status_code == 409
