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
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=60.0,
            transport=transport,
        )

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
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
        return r

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        r = self._request(method, path, **kwargs)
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


class Submission(dict[str, Any]):
    """A workflow submission: kind 'result' (inline run finished) or 'job' (queued, poll it)."""

    @property
    def kind(self) -> str:
        return str(self["kind"])

    @property
    def body(self) -> dict[str, Any]:
        body: dict[str, Any] = self["body"]
        return body


class DashboardApi(Api):
    """Non-blocking calls for the dashboard: submissions return immediately (the page polls the
    job), plus the read-only operational endpoints."""

    def _submit(self, path: str, key: str | None = None, **kwargs: Any) -> Submission:
        headers = {"Idempotency-Key": key} if key else None
        r = self._request("POST", path, headers=headers, **kwargs)
        return Submission(kind="job" if r.status_code == 202 else "result", body=r.json())

    def submit_invoice(self, name: str, pdf: bytes, key: str | None = None) -> Submission:
        return self._submit("/wf1/invoices", key, files={"file": (name, pdf, "application/pdf")})

    def submit_requisition(self, requisition_id: str, key: str | None = None) -> Submission:
        return self._submit(f"/wf2/requisitions/{requisition_id}/check", key)

    def submit_fund_scan(self, key: str | None = None) -> Submission:
        return self._submit("/wf3/scans", key)

    def job(self, status_url: str) -> dict[str, Any]:
        result: dict[str, Any] = self._request("GET", status_url).json()
        return result

    def recent_runs(self, workflow: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": limit}
        if workflow:
            params["workflow"] = workflow
        result: list[dict[str, Any]] = self._call("GET", "/runs", params=params)
        return result

    def approval(self, approval_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self._call("GET", f"/approvals/{approval_id}")
        return result

    def approvals_page(self, status: str, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        params = {"status": status, "limit": limit, "offset": offset}
        result: list[dict[str, Any]] = self._call("GET", "/approvals", params=params)
        return result

    def ops_summary(self) -> dict[str, Any]:
        result: dict[str, Any] = self._call("GET", "/ops/summary")
        return result

    def knowledge(self, query: str, k: int = 5) -> dict[str, Any]:
        result: dict[str, Any] = self._call("GET", "/knowledge/search", params={"q": query, "k": k})
        return result

    def ready(self) -> dict[str, Any]:
        """Readiness without raising: the dashboard shows the state either way."""
        try:
            r = self._client.get("/health/ready")
        except httpx.HTTPError as exc:
            return {"status": "unreachable", "database": type(exc).__name__}
        result: dict[str, Any] = r.json()
        return result

    def metrics_text(self) -> str:
        return self._request("GET", "/metrics").text


def prometheus_query(base_url: str, promql: str, timeout_s: float = 3.0) -> float | None:
    """One instant PromQL query; None when Prometheus is unreachable or returns no sample."""
    try:
        r = httpx.get(f"{base_url.rstrip('/')}/api/v1/query", params={"query": promql},
                      timeout=timeout_s)  # fmt: skip
        data = r.json()["data"]["result"]
    except (httpx.HTTPError, ValueError, KeyError):
        return None
    if not data:
        return None
    try:
        return float(data[0]["value"][1])
    except (KeyError, IndexError, ValueError):
        return None


def packet_sections(packet: dict[str, Any]) -> dict[str, Any]:
    """The parts of an approval packet the dashboard shows, in display order."""
    keys = ("findings", "required_documents", "checklist", "citations", "budget", "risk", "funds",
            "reconciliation", "policy", "agent_briefing")  # fmt: skip
    return {k: packet[k] for k in keys if packet.get(k)}
