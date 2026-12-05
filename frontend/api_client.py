"""Thin HTTP client for the dashboard. The UI holds no finance logic and no authority: every read
and every decision goes through the API, which enforces roles and eligibility."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
SYNTHETIC_DIR = REPO_ROOT / "data" / "synthetic"


@dataclass(frozen=True)
class DemoUser:
    id: str
    name: str
    role: str
    token: str


def demo_users(data_dir: Path = SYNTHETIC_DIR) -> list[DemoUser]:
    """SYNTHETIC demo identities from the seeded dataset (no real accounts exist)."""
    users = json.loads((data_dir / "users.json").read_text("utf-8"))
    return [DemoUser(u["id"], u["name"], u["role"], u["demo_token"]) for u in users]


class ApiError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{status}: {detail}")
        self.status, self.detail = status, detail


class Api:
    def __init__(
        self,
        base_url: str,
        token: str,
        transport: httpx.BaseTransport | None = None,
        job_timeout_s: float = 180.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._job_timeout_s, self._sleep = job_timeout_s, sleep
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=60.0,
            transport=transport,
        )

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            r = self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ApiError(0, f"API unreachable: {type(exc).__name__}") from exc
        if r.status_code >= 400:
            try:
                detail = str(r.json().get("detail", r.text))
            except ValueError:
                detail = r.text
            raise ApiError(r.status_code, detail)
        if r.status_code == 202:  # queued execution: wait for the worker, then load the run
            return self._finished(r.json())
        return r.json()

    def _finished(self, job: dict[str, Any]) -> Any:
        deadline = time.monotonic() + self._job_timeout_s
        while job.get("status") in ("queued", "running"):
            if time.monotonic() > deadline:
                raise ApiError(
                    504, f"workflow job {job.get('job_id')} is still {job.get('status')}"
                )
            self._sleep(1.0)
            job = self._call("GET", str(job["status_url"]))
        if job.get("status") != "succeeded" or not job.get("result_url"):
            raise ApiError(
                500, f"workflow job ended as {job.get('status')} ({job.get('last_error')})"
            )
        return self._call("GET", str(job["result_url"]))["result"]

    def me(self) -> dict[str, str]:
        result: dict[str, str] = self._call("GET", "/me")
        return result

    def approvals(self, status: str | None = "pending") -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": 200}
        if status:
            params["status"] = status
        result: list[dict[str, Any]] = self._call("GET", "/approvals", params=params)
        return result

    def decide(self, approval_id: str, decision: str, note: str) -> dict[str, Any]:
        result: dict[str, Any] = self._call(
            "POST", f"/approvals/{approval_id}/decision",
            json={"decision": decision, "note": note or None},
        )  # fmt: skip
        return result

    def run(self, run_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self._call("GET", f"/runs/{run_id}")
        return result

    def runs(self, workflow: str | None = None, subject_type: str | None = None) -> list[dict[str, Any]]:  # fmt: skip
        params = {k: v for k, v in (("workflow", workflow), ("subject_type", subject_type)) if v}
        result: list[dict[str, Any]] = self._call("GET", "/runs", params=params)
        return result

    def audit(self, correlation_id: str) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._call("GET", f"/audit/{correlation_id}")
        return result

    def upload_invoice(self, name: str, pdf: bytes) -> dict[str, Any]:
        result: dict[str, Any] = self._call(
            "POST", "/wf1/invoices", files={"file": (name, pdf, "application/pdf")}
        )
        return result

    def check_requisition(self, requisition_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self._call("POST", f"/wf2/requisitions/{requisition_id}/check")
        return result

    def fund_scan(self) -> dict[str, Any]:
        result: dict[str, Any] = self._call("POST", "/wf3/scans")
        return result


def packet_sections(packet: dict[str, Any]) -> dict[str, Any]:
    """The parts of an approval packet the dashboard shows, in display order."""
    keys = ("findings", "required_documents", "checklist", "citations", "budget", "risk", "funds",
            "reconciliation", "policy", "agent_briefing")  # fmt: skip
    return {k: packet[k] for k in keys if packet.get(k)}
