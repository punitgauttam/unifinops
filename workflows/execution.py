"""One entry point that runs a queued workflow job with the existing state machines (WF1-WF3).

Payloads carry references only (document SHA-256, requisition id). Errors that retrying cannot fix
are PermanentJobError and go straight to the dead-letter state."""

from __future__ import annotations

from typing import Any

from backend.observability import span
from workflows.common import Deps, WorkflowResult
from workflows.wf1_invoice import run_wf1
from workflows.wf2_requisition import run_wf2
from workflows.wf3_funds import run_wf3

WORKFLOWS = ("WF1", "WF2", "WF3")


class PermanentJobError(Exception):
    """The job can never succeed as submitted (for example its document is missing)."""


def execute(
    deps: Deps, workflow: str, payload: dict[str, Any], requested_by: str, idempotency_key: str
) -> WorkflowResult:
    if workflow not in WORKFLOWS:
        raise PermanentJobError(f"unknown workflow {workflow!r}")
    with span("workflow_total", workflow):
        if workflow == "WF1":
            pdf = deps.documents.get(str(payload.get("document_id", "")))
            if pdf is None:
                raise PermanentJobError("document not found in the shared store")
            return run_wf1(deps, pdf, requested_by, idempotency_key)
        if workflow == "WF2":
            requisition_id = str(payload.get("requisition_id", ""))
            if deps.repo.get_requisition(requisition_id) is None:
                raise PermanentJobError("requisition not found")
            return run_wf2(deps, requisition_id, requested_by, idempotency_key)
        try:
            return run_wf3(deps, requested_by, idempotency_key=idempotency_key)
        except ValueError as exc:  # as-of date mismatch: retrying cannot fix it
            raise PermanentJobError(str(exc)) from exc
