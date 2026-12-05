"""Multi-replica verification on the local compose stack (`make stack-replicas`): two API replicas
behind nginx, queued mode, two or more workers, one PostgreSQL. SYNTHETIC data, mocked LLM.

Checks (results written to reports/performance/replica_check.json; tokens are never printed):
1. Shared state: jobs submitted through the load balancer are acknowledged by both replicas and
   their status is readable from either replica; every job succeeds exactly once.
2. Concurrent duplicates: one Idempotency-Key sent N times in parallel across replicas creates one
   job and one run.
3. Worker crash (SIGKILL) mid-job: the lease expires, another worker re-runs it, no duplicate run.
4. Graceful worker stop (SIGTERM) mid-job: running jobs finish on the stopping worker.
5. API replica stopped during load: requests keep being served by the other replica.
6. Connection budget: peak PostgreSQL connections versus the formula.

Run: `uv run python scripts/replica_check.py` (needs the stack from `make stack-replicas`,
which sets JOB_LEASE_S=20 so the crash test finishes in seconds; the wait is sized from
the workers' actual lease).
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import subprocess  # nosec B404 - fixed docker commands
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
LB = "http://127.0.0.1:8090"
PG = ["docker", "exec", "unifinops-postgres", "psql", "-U", "unifinops", "-d", "unifinops", "-Atc"]
USERS = {u["role"]: u["demo_token"] for u in
         json.loads((ROOT / "data/synthetic/users.json").read_text("utf-8"))}  # fmt: skip
PDFS = sorted((ROOT / "data/synthetic/invoices_pdf").glob("*.pdf"))


def h(role: str, key: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {USERS[role]}"}
    if key:
        headers["Idempotency-Key"] = key
    return headers


def sql(query: str) -> str:
    return subprocess.run([*PG, query], capture_output=True, text=True, check=True).stdout.strip()  # nosec B603


def docker(*args: str) -> str:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=False
    ).stdout.strip()  # nosec B603


def workers() -> list[str]:
    names = docker("ps", "--filter", "name=unifinops_starter_pack-worker", "--format", "{{.Names}}")
    return sorted(n for n in names.splitlines() if n)


def submit(client: httpx.Client, i: int, prefix: str) -> dict[str, Any]:
    pdf = PDFS[i % len(PDFS)]
    r = client.post("/wf1/invoices", headers=h("ap_officer", f"{prefix}-{i}"),
                    files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")})  # fmt: skip
    return {"status": r.status_code, "upstream": r.headers.get("x-upstream"),
            "body": r.json() if r.headers.get("content-type", "").startswith("application/json") else None}  # fmt: skip


def wait_jobs(client: httpx.Client, job_ids: list[str], timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    final: dict[str, Any] = {}
    readers: set[str] = set()
    while time.monotonic() < deadline and len(final) < len(job_ids):
        for jid in job_ids:
            if jid in final:
                continue
            r = client.get(f"/jobs/{jid}", headers=h("auditor"))
            readers.add(r.headers.get("x-upstream", "?"))
            if r.status_code == 200 and r.json()["status"] in ("succeeded", "dead"):
                final[jid] = r.json()
        time.sleep(1)
    return {"final": final, "readers": sorted(readers)}


class ConnSampler(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.stop, self.peak = threading.Event(), 0

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                n = int(sql("SELECT count(*) FROM pg_stat_activity WHERE datname = 'unifinops'"))
                self.peak = max(self.peak, n)
            except (subprocess.CalledProcessError, ValueError):
                pass
            time.sleep(0.5)


def check_shared_state(client: httpx.Client, n: int = 18) -> dict[str, Any]:
    """n stays below QUEUE_MAX_PER_USER (20): one SYNTHETIC ap_officer submits every job."""
    prefix = f"replica-{uuid.uuid4().hex[:8]}"
    with cf.ThreadPoolExecutor(8) as pool:
        subs = list(pool.map(lambda i: submit(client, i, prefix), range(n)))
    accepted = [s for s in subs if s["status"] == 202]
    by_upstream: dict[str, int] = {}
    for s in subs:
        by_upstream[s["upstream"] or "?"] = by_upstream.get(s["upstream"] or "?", 0) + 1
    done = wait_jobs(client, [s["body"]["job_id"] for s in accepted])
    statuses = [j["status"] for j in done["final"].values()]
    runs_per_key = sql(f"SELECT count(*), count(DISTINCT idempotency_key) FROM workflow_runs "
                       f"WHERE idempotency_key LIKE '{prefix}-%'")  # fmt: skip
    total, distinct = (int(x) for x in runs_per_key.split("|"))
    return {"submitted": n, "accepted_202": len(accepted), "acknowledged_by": by_upstream,
            "status_read_via": done["readers"], "succeeded": statuses.count("succeeded"),
            "dead": statuses.count("dead"), "runs": total, "distinct_keys": distinct,
            "pass": len(accepted) == n and statuses.count("succeeded") == n and total == distinct == n
            and len(by_upstream) >= 2}  # fmt: skip


def check_per_user_limit(client: httpx.Client, n: int = 30) -> dict[str, Any]:
    """More active jobs than QUEUE_MAX_PER_USER from one user: the excess is refused with 429 and
    Retry-After (fairness backpressure), never with a 5xx."""
    prefix = f"cap-{uuid.uuid4().hex[:8]}"
    with cf.ThreadPoolExecutor(10) as pool:
        subs = list(pool.map(lambda i: submit(client, i, prefix), range(n)))
    codes = [s["status"] for s in subs]
    wait_jobs(client, [s["body"]["job_id"] for s in subs if s["status"] == 202])
    return {"submitted": n, "accepted_202": codes.count(202), "refused_429": codes.count(429),
            "server_errors": sum(1 for c in codes if c >= 500),
            "pass": codes.count(429) > 0 and not any(c >= 500 for c in codes)}  # fmt: skip


def check_concurrent_duplicates(client: httpx.Client, copies: int = 12) -> dict[str, Any]:
    key = f"dup-{uuid.uuid4().hex[:8]}"
    pdf = PDFS[0].read_bytes()

    def send(_: int) -> httpx.Response:
        return client.post("/wf1/invoices", headers=h("ap_officer", key),
                           files={"file": ("S01.pdf", pdf, "application/pdf")})  # fmt: skip

    with cf.ThreadPoolExecutor(copies) as pool:
        responses = list(pool.map(send, range(copies)))
    jobs = {r.json().get("job_id") for r in responses if r.status_code == 202}
    upstreams = {r.headers.get("x-upstream") for r in responses}
    wait_jobs(client, [j for j in jobs if j])
    db_jobs = int(sql(f"SELECT count(*) FROM workflow_jobs WHERE idempotency_key = '{key}'"))
    db_runs = int(sql(f"SELECT count(*) FROM workflow_runs WHERE idempotency_key = '{key}'"))
    return {"copies": copies, "status_codes": sorted({r.status_code for r in responses}),
            "distinct_job_ids_returned": len(jobs), "replicas_hit": len(upstreams),
            "jobs_in_db": db_jobs, "runs_in_db": db_runs,
            "pass": db_jobs == 1 and db_runs == 1 and len(jobs) == 1}  # fmt: skip


def _running_on(worker: str) -> int:
    return int(sql("SELECT count(*) FROM workflow_jobs WHERE status = 'running' "
                   f"AND locked_by LIKE '{docker('inspect', '-f', '{{.Config.Hostname}}', worker)}%'"))  # fmt: skip


def _submit_batch(client: httpx.Client, n: int, prefix: str) -> list[str]:
    subs = [submit(client, i, prefix) for i in range(n)]
    return [s["body"]["job_id"] for s in subs if s["status"] == 202]


def worker_lease_s() -> float:
    """The lease the running workers use (the crash test must wait at least this long)."""
    value = docker("exec", workers()[0], "printenv", "JOB_LEASE_S")
    return float(value) if value else 300.0  # the Settings default


def check_worker_crash(client: httpx.Client) -> dict[str, Any]:
    lease_s = worker_lease_s()
    prefix = f"crash-{uuid.uuid4().hex[:8]}"
    victim = workers()[0]
    ids = _submit_batch(client, 16, prefix)
    deadline = time.monotonic() + 60
    while _running_on(victim) == 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    in_flight = _running_on(victim)
    docker("kill", "--signal", "KILL", victim)
    killed_at = time.monotonic()
    done = wait_jobs(client, ids, timeout=lease_s + 120)  # lease expiry + reaper + re-run
    recovered_s = round(time.monotonic() - killed_at, 1)
    docker("start", victim)
    statuses = [j["status"] for j in done["final"].values()]
    retried = sum(1 for j in done["final"].values() if j["attempts"] > 1)
    # (the result also records the lease, so a recovery time can be read against it)
    total, distinct = (int(x) for x in sql(
        f"SELECT count(*), count(DISTINCT idempotency_key) FROM workflow_runs "
        f"WHERE idempotency_key LIKE '{prefix}-%'").split("|"))  # fmt: skip
    return {"worker_killed": victim, "job_lease_s": lease_s,
            "jobs_running_on_it_when_killed": in_flight,
            "submitted": len(ids), "succeeded": statuses.count("succeeded"),
            "dead": statuses.count("dead"), "jobs_with_more_than_one_attempt": retried,
            "seconds_until_all_finished": recovered_s, "runs": total, "distinct_keys": distinct,
            "pass": in_flight > 0 and statuses.count("succeeded") == len(ids) and total == distinct
            == len(ids) and retried >= 1}  # fmt: skip


def check_graceful_stop(client: httpx.Client) -> dict[str, Any]:
    prefix = f"term-{uuid.uuid4().hex[:8]}"
    victim = workers()[-1]
    ids = _submit_batch(client, 16, prefix)
    deadline = time.monotonic() + 60
    while _running_on(victim) == 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    host = docker("inspect", "-f", "{{.Config.Hostname}}", victim)
    in_flight = sql("SELECT string_agg(id, ',') FROM workflow_jobs WHERE status = 'running' "
                    f"AND locked_by LIKE '{host}%'").split(",")  # fmt: skip
    stop_started = time.monotonic()
    docker("stop", "--time", "60", victim)  # SIGTERM, then up to 60 s to drain
    stop_s = round(time.monotonic() - stop_started, 1)
    done = wait_jobs(client, ids, timeout=240)
    docker("start", victim)
    drained = [done["final"].get(j, {}) for j in in_flight if j]
    clean = [j for j in drained if j.get("status") == "succeeded" and j.get("attempts") == 1]
    statuses = [j["status"] for j in done["final"].values()]
    return {"worker_stopped": victim, "jobs_running_on_it_at_sigterm": len(drained),
            "of_those_finished_by_it_in_one_attempt": len(clean), "docker_stop_seconds": stop_s,
            "batch_succeeded": statuses.count("succeeded"), "batch_dead": statuses.count("dead"),
            "pass": len(drained) > 0 and len(clean) == len(drained)
            and statuses.count("succeeded") == len(ids)}  # fmt: skip


def check_replica_loss(client: httpx.Client, seconds: float = 30) -> dict[str, Any]:
    results: list[int] = []
    phases: dict[str, set[str]] = {"before": set(), "during": set(), "after": set()}
    phase = ["before"]
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set():
            try:
                r = client.get("/runs", params={"limit": 5}, headers=h("auditor"))
                results.append(r.status_code)
                phases[phase[0]].add(r.headers.get("x-upstream", "?").split(",")[-1].strip())
            except httpx.HTTPError:
                results.append(0)

    threads = [threading.Thread(target=reader) for _ in range(8)]
    for t in threads:
        t.start()
    time.sleep(seconds / 3)
    phase[0] = "during"
    docker("stop", "unifinops-api-replica")  # SIGTERM: uvicorn drains in-flight requests
    time.sleep(seconds / 3)
    docker("start", "unifinops-api-replica")
    phase[0] = "after"
    time.sleep(seconds / 2)
    stop.set()
    for t in threads:
        t.join()
    failed = [s for s in results if s != 200]
    return {"requests": len(results), "non_200": len(failed), "codes": sorted(set(results)),
            "error_rate": round(len(failed) / max(len(results), 1), 4),
            "replicas_serving": {k: sorted(v) for k, v in phases.items()},
            "pass": len(results) > 0 and len(failed) / len(results) < 0.01
            and len(phases["before"]) >= 2}  # fmt: skip


def main() -> int:
    n_workers = len(workers())
    if worker_lease_s() > 60:
        print(f"note: workers use JOB_LEASE_S={worker_lease_s():.0f}; the crash test waits for the "
              "lease to expire. Start the stack with JOB_LEASE_S=20 for a quick run.")  # fmt: skip
    sampler = ConnSampler()
    sampler.start()
    out: dict[str, Any] = {"synthetic": True, "llm": "mock", "load_balancer": LB,
                           "api_replicas": 2, "api_processes_per_replica": 2,
                           "workers": n_workers}  # fmt: skip
    with httpx.Client(base_url=LB, timeout=60) as client:
        assert client.get("/ops/summary", headers=h("auditor")).json()["execution_mode"] == "queued"
        out["shared_state"] = check_shared_state(client)
        print("shared_state", out["shared_state"]["pass"])
        out["per_user_limit"] = check_per_user_limit(client)
        print("per_user_limit", out["per_user_limit"]["pass"])
        out["concurrent_duplicates"] = check_concurrent_duplicates(client)
        print("concurrent_duplicates", out["concurrent_duplicates"]["pass"])
        out["worker_crash"] = check_worker_crash(client)
        print("worker_crash", out["worker_crash"]["pass"])
        time.sleep(15)  # let the restarted worker become healthy
        out["graceful_stop"] = check_graceful_stop(client)
        print("graceful_stop", out["graceful_stop"]["pass"])
        time.sleep(15)
        out["replica_loss"] = check_replica_loss(client)
        print("replica_loss", out["replica_loss"]["pass"])
    sampler.stop.set()
    sampler.join()
    budget = 2 * 2 * 10 + n_workers * 5 + 5
    out["connections"] = {"peak_observed": sampler.peak, "budget_formula": budget,
                          "formula": "2 replicas x 2 processes x (5+5) + workers x min(4+1, 10) + 5",
                          "pass": sampler.peak <= budget}  # fmt: skip
    out["dead_jobs_total"] = int(sql("SELECT count(*) FROM workflow_jobs WHERE status = 'dead'"))
    out["all_pass"] = all(
        v.get("pass") for v in out.values() if isinstance(v, dict) and "pass" in v
    )
    target = ROOT / "reports/performance/replica_check.json"
    target.write_text(json.dumps(out, indent=1) + "\n", "utf-8", newline="\n")
    print(json.dumps({k: v.get("pass") for k, v in out.items() if isinstance(v, dict)}))
    print("REPLICA CHECK:", "PASS" if out["all_pass"] else "FAIL")
    return 0 if out["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
