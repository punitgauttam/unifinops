"""Stepped k6 load against an isolated local UniFinOps stack, with resource sampling.

For each VU step it runs one k6 container (grafana/k6) on the compose network, samples the API and
PostgreSQL containers (docker stats) and PostgreSQL connections (pg_stat_activity) while the step
runs, and writes per-step raw k6 summaries plus a combined JSON/CSV. It stops increasing load when
the error rate or p95 latency crosses a safety limit.

SYNTHETIC demo tokens are read from data/synthetic/users.json and passed to k6 through the process
environment only; they are never printed or written to results. Local isolated stack only.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import statistics
import subprocess  # nosec B404 - fixed docker commands, no shell
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
RESULTS = REPO / "reports" / "performance" / "loadtest_results"
ROLE_ENV = {"ap_officer": "TOKEN_AP", "dept_admin": "TOKEN_DA", "finance_approver": "TOKEN_FA",
            "auditor": "TOKEN_AU", "fund_owner": "TOKEN_FO"}  # fmt: skip
K6_IMAGE = os.environ.get("K6_IMAGE", "grafana/k6:latest")


def token_env() -> dict[str, str]:
    users = json.loads((REPO / "data" / "synthetic" / "users.json").read_text("utf-8"))
    env: dict[str, str] = {}
    for u in users:
        name = ROLE_ENV.get(u["role"])
        if name and name not in env and u.get("synthetic", True):
            env[name] = u["demo_token"]
    return env


def _mem_mib(text: str) -> float:
    m = re.match(r"([\d.]+)\s*([KMG]i?B)", text.strip())
    if not m:
        return 0.0
    scale = {"KiB": 1 / 1024, "KB": 1 / 1024, "MiB": 1, "MB": 1, "GiB": 1024, "GB": 1024}
    return float(m.group(1)) * scale[m.group(2)]


class Sampler(threading.Thread):
    """Samples docker stats and PostgreSQL connections every `interval` seconds."""

    def __init__(self, containers: list[str], pg: str | None, interval: float = 2.0) -> None:
        super().__init__(daemon=True)
        self.containers, self.pg, self.interval = containers, pg, interval
        self.samples: list[dict[str, Any]] = []
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.is_set():
            row: dict[str, Any] = {"t": time.time()}
            try:
                out = "" if not self.containers else subprocess.run(  # nosec B603 B607
                    ["docker", "stats", "--no-stream", "--format", "{{json .}}", *self.containers],
                    capture_output=True, text=True, timeout=15, check=False,
                ).stdout  # fmt: skip
                for line in out.splitlines():
                    s = json.loads(line)
                    row[f"{s['Name']}.cpu_pct"] = float(s["CPUPerc"].rstrip("%") or 0)
                    row[f"{s['Name']}.mem_mib"] = _mem_mib(s["MemUsage"].split("/")[0])
                if self.pg:
                    q = ("select count(*), count(*) filter (where state='active'), "
                         "count(*) filter (where state like 'idle in transaction%') "
                         "from pg_stat_activity where datname=current_database()")  # fmt: skip
                    res = subprocess.run(  # nosec B603 B607
                        ["docker", "exec", self.pg, "psql", "-U", "unifinops", "-d", "unifinops",
                         "-Atc", q], capture_output=True, text=True, timeout=10, check=False,
                    ).stdout.strip()  # fmt: skip
                    if res:
                        total, active, idle_tx = (int(x) for x in res.split("|"))
                        row.update(db_conns=total, db_active=active, db_idle_in_tx=idle_tx)
            except (subprocess.SubprocessError, ValueError, KeyError):
                pass
            self.samples.append(row)
            self.stop.wait(self.interval)

    def summary(self) -> dict[str, float]:
        keys = {k for s in self.samples for k in s if k != "t"}
        out: dict[str, float] = {}
        for k in sorted(keys):
            vals = [float(s[k]) for s in self.samples if k in s]
            if vals:
                out[f"{k}.avg"] = round(statistics.fmean(vals), 1)
                out[f"{k}.max"] = round(max(vals), 1)
        return out


def scrape(url: str | None) -> dict[str, float]:
    """Selected unifinops_* gauges/counters from a Prometheus text endpoint (if exposed)."""
    if not url:
        return {}
    try:
        with urllib.request.urlopen(url, timeout=5) as r:  # nosec B310 - local metrics URL
            text = r.read().decode()
    except OSError:
        return {}
    vals: dict[str, float] = {}
    for line in text.splitlines():
        if line.startswith("unifinops_") and not line.startswith("#"):
            name, _, value = line.rpartition(" ")
            try:
                vals[name] = float(value)
            except ValueError:
                continue
    return vals


def wait_drain(url: str | None, timeout_s: float) -> float | None:
    """Seconds until no job is queued or running (read from /metrics); None if never drained."""
    if not url:
        return None
    started = time.time()
    while time.time() - started < timeout_s:
        vals = scrape(url)
        active = vals.get('unifinops_queue_jobs{status="queued"}', 0.0) + vals.get(
            'unifinops_queue_jobs{status="running"}', 0.0
        )
        if active == 0:
            return round(time.time() - started, 1)
        time.sleep(2)
    return None


def metric(summary: dict[str, Any], name: str, stat: str) -> float | None:
    v = summary.get("metrics", {}).get(name, {}).get("values", {})
    return round(float(v[stat]), 2) if stat in v else None


def k6_cpus(requested: float) -> float:
    """Docker refuses --cpus above the CPUs it has (2 on a private-repo CI runner)."""
    return max(0.5, min(requested, float(os.cpu_count() or 1)))


def run_step(args: argparse.Namespace, vus: int, label_dir: Path) -> dict[str, Any]:
    result_name = f"{Path(args.script).stem}_{args.tag + '_' if args.tag else ''}{vus}vu.json"
    env = {**os.environ, **token_env()}
    cmd = ["docker", "run", "--rm", "--network", args.network, "--cpus", str(k6_cpus(args.k6_cpus)),
           "-v", f"{REPO / 'loadtests' / 'k6'}:/scripts:ro",
           "-v", f"{REPO / 'data' / 'synthetic'}:/data:ro",
           "-v", f"{label_dir}:/results"]  # fmt: skip
    for name in (*ROLE_ENV.values(),):
        cmd += ["-e", name]  # value passed through the process environment, never on the CLI
    extra = {"BASE_URL": args.base_url, "VUS": str(vus), "DURATION": args.duration,
             "RESULT_FILE": f"/results/{result_name}", **dict(kv.split("=", 1) for kv in args.env)}  # fmt: skip
    for k, v in extra.items():
        cmd += ["-e", f"{k}={v}"]
    cmd += [K6_IMAGE, "run", "--quiet", f"/scripts/{args.script}"]
    sampler = Sampler(args.containers, args.pg or None)
    before = scrape(args.metrics_url)
    sampler.start()
    started = time.time()
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)  # nosec B603
    elapsed = time.time() - started
    sampler.stop.set()
    sampler.join(timeout=20)
    drain_s = wait_drain(args.metrics_url, args.drain_timeout_s) if args.wait_drain else None
    after = scrape(args.metrics_url)
    raw = label_dir / result_name
    summary = json.loads(raw.read_text("utf-8")) if raw.exists() else {}
    reqs = metric(summary, "http_reqs", "count") or 0
    row: dict[str, Any] = {
        "label": args.label, "script": args.script, "tag": args.tag, "vus": vus,
        "duration_s": round(elapsed, 1), "k6_exit": proc.returncode,
        "requests": reqs, "rps": metric(summary, "http_reqs", "rate"),
        "error_rate": metric(summary, "http_req_failed", "rate"),
        "p50_ms": metric(summary, "http_req_duration", "med"),
        "p90_ms": metric(summary, "http_req_duration", "p(90)"),
        "p95_ms": metric(summary, "http_req_duration", "p(95)"),
        "p99_ms": metric(summary, "http_req_duration", "p(99)"),
        "max_ms": metric(summary, "http_req_duration", "max"),
        "ack_p95_ms": metric(summary, "workflow_ack_ms", "p(95)"),
        "e2e_p50_ms": metric(summary, "workflow_e2e_ms", "med"),
        "e2e_p95_ms": metric(summary, "workflow_e2e_ms", "p(95)"),
        "queue_wait_p95_ms": metric(summary, "workflow_queue_wait_ms", "p(95)"),
        "exec_p95_ms": metric(summary, "workflow_exec_ms", "p(95)"),
        "server_workflow_p95_ms": metric(summary, "workflow_server_latency_ms", "p(95)"),
        "workflow_failed_rate": metric(summary, "workflow_failed", "rate"),
        "backpressure_rejections": metric(summary, "workflow_backpressure_rejections", "count"),
        "replay_p95_ms": metric(summary, "workflow_replay_ms", "p(95)"),
        "queue_drain_s_after_load": drain_s,
        "raw": str(raw.relative_to(REPO)).replace("\\", "/"),
    }  # fmt: skip
    row.update(sampler.summary())
    if after:
        row["metrics_delta"] = {k: round(v - before.get(k, 0.0), 3) for k, v in after.items()
                                if "pool" in k or "queue" in k or "llm" in k}  # fmt: skip
    if proc.returncode not in (0, 99):  # 99 = thresholds crossed (recorded, not hidden)
        row["k6_stderr_tail"] = proc.stderr[-800:]
    return row


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--script", required=True)
    p.add_argument("--steps", default="1,5,10,25,50,100")
    p.add_argument("--duration", default="30s")
    p.add_argument("--label", required=True, help="results subfolder, e.g. baseline or after")
    p.add_argument("--tag", default="", help="extra name part for the raw files")
    p.add_argument("--network", default="unifinops_starter_pack_default")
    p.add_argument("--base-url", default="http://unifinops-api:8000")
    p.add_argument("--containers", nargs="*", default=["unifinops-api", "unifinops-postgres"])
    p.add_argument("--pg", default="unifinops-postgres")
    p.add_argument("--metrics-url", default=None)
    p.add_argument("--k6-cpus", type=float, default=4)
    p.add_argument("--stop-error-rate", type=float, default=0.05)
    p.add_argument("--stop-p95-ms", type=float, default=15000)
    p.add_argument("--env", nargs="*", default=[], help="extra k6 env K=V")
    p.add_argument(
        "--wait-drain", action="store_true", help="after each step, time the queue drain"
    )
    p.add_argument("--drain-timeout-s", type=float, default=600)
    p.add_argument(
        "--strict",
        action="store_true",
        help="exit 1 if any step's k6 run failed (errors, checks or thresholds)",
    )
    args = p.parse_args(argv)
    label_dir = RESULTS / args.label
    label_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for vus in (int(s) for s in args.steps.split(",")):
        row = run_step(args, vus, label_dir)
        rows.append(row)
        print(json.dumps({k: row[k] for k in ("script", "tag", "vus", "rps", "error_rate",
              "p50_ms", "p95_ms", "p99_ms", "ack_p95_ms", "e2e_p95_ms", "k6_exit")}), flush=True)  # fmt: skip
        if (row["error_rate"] or 0) > args.stop_error_rate or (
            row["p95_ms"] or 0
        ) > args.stop_p95_ms:
            print(f"STOP: safety limit crossed at {vus} VUs; not increasing load further.")
            row["stopped_here"] = True
            break
    stem = f"{Path(args.script).stem}{'_' + args.tag if args.tag else ''}"
    (label_dir / f"{stem}_steps.json").write_text(json.dumps(rows, indent=1), "utf-8")
    flat = [{k: v for k, v in r.items() if not isinstance(v, dict)} for r in rows]
    fields = sorted({k for r in flat for k in r})
    with (label_dir / f"{stem}_steps.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(flat)
    failed = [r["vus"] for r in rows if r["k6_exit"] != 0]
    if args.strict and failed:
        print(f"FAIL: k6 reported failures at {failed} VUs (see {label_dir})")
        for r in rows:
            if r.get("k6_stderr_tail"):
                print(f"k6 stderr at {r['vus']} VUs: {r['k6_stderr_tail']}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
