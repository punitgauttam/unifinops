"""The dashboard client follows a queued (202) workflow to its finished run."""

from __future__ import annotations

import httpx
import pytest

from frontend.api_client import Api, ApiError


def _transport(final_status: str) -> httpx.MockTransport:
    polls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(202, json={"job_id": "j1", "status": "queued",
                                             "status_url": "/jobs/j1", "result_url": None})  # fmt: skip
        if request.url.path == "/jobs/j1":
            polls["n"] += 1
            done = polls["n"] >= 2
            return httpx.Response(200, json={
                "job_id": "j1", "status": final_status if done else "running", "status_url": "/jobs/j1",
                "result_url": "/runs/r1" if done and final_status == "succeeded" else None,
                "last_error": "RuntimeError" if final_status == "dead" else None,
            })  # fmt: skip
        if request.url.path == "/runs/r1":
            return httpx.Response(
                200, json={"id": "r1", "result": {"run_id": "r1", "outcome": "blocked"}}
            )
        return httpx.Response(404, json={"detail": "nope"})

    return httpx.MockTransport(handler)


def test_queued_submission_returns_the_finished_workflow_result() -> None:
    api = Api("http://api", "SYNTHETIC", transport=_transport("succeeded"), sleep=lambda _: None)
    assert api.check_requisition("SYN-REQ-0101") == {"run_id": "r1", "outcome": "blocked"}


def test_dead_job_is_reported_not_hidden() -> None:
    api = Api("http://api", "SYNTHETIC", transport=_transport("dead"), sleep=lambda _: None)
    with pytest.raises(ApiError, match="dead"):
        api.fund_scan()


def test_waiting_is_bounded() -> None:
    api = Api("http://api", "SYNTHETIC", transport=_transport("succeeded"), job_timeout_s=-1,
              sleep=lambda _: None)  # fmt: skip
    with pytest.raises(ApiError, match="still"):
        api.fund_scan()
