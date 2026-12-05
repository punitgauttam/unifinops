"""Pure helpers for the dashboard (no Streamlit import, unit-tested): workflow input specs and
validation, execution timelines from audit events, and metric summaries from Prometheus text.

Nothing here decides a finance outcome; the API and its deterministic services do.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prometheus_client.parser import text_string_to_metric_families

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # same limit as POST /wf1/invoices
REQUISITION_ID = re.compile(r"^SYN-REQ-[A-Z0-9]{1,12}$")  # same pattern as the API path
TERMINAL_JOB_STATUSES = frozenset({"succeeded", "dead"})
OUTCOME_LABEL = {
    "ready_for_human_review": "Ready for human review",
    "needs_more_information": "Needs more information",
    "blocked": "Blocked",
}


@dataclass(frozen=True)
class WorkflowSpec:
    code: str
    title: str
    summary: str
    roles: tuple[str, ...]
    input_help: str
    output_help: str


WORKFLOWS: dict[str, WorkflowSpec] = {
    "WF1": WorkflowSpec(
        "WF1",
        "Invoice to approval",
        "Reads a text-based invoice PDF, validates it, matches it against the purchase order and "
        "goods receipt, checks budget and policy, scores anomaly risk, and prepares an approval "
        "packet for a human. It never approves or pays.",
        ("ap_officer",),
        "One invoice PDF with a text layer (no scans; there is no OCR), at most 5 MB. Use a "
        "SYNTHETIC scenario invoice or upload your own text PDF.",
        "A recommendation (ready for human review, needs more information, or blocked), the "
        "deterministic findings, policy citations, a risk signal, and an approval request.",
    ),  # fmt: skip
    "WF2": WorkflowSpec(
        "WF2",
        "Purchase requisition check",
        "Checks a submitted pre-purchase requisition: budget availability, approved vendor, "
        "competitive-bidding threshold, and documentation, then prepares a packet for a "
        "procurement reviewer.",
        ("dept_admin", "procurement_reviewer"),
        "The id of a requisition already in the system (format SYN-REQ-XXXX).",
        "A recommendation, a missing-documents checklist, findings, citations and an approval "
        "request for a procurement reviewer.",
    ),  # fmt: skip
    "WF3": WorkflowSpec(
        "WF3",
        "Fund and budget monitoring",
        "Scans every fund for overspend and commitment risk as of the dataset date, ranks the "
        "funds at risk, and writes a brief for each fund owner. Advisory only.",
        ("fund_owner", "finance_approver"),
        "No input: the scan covers all funds as of the dataset's as-of date.",
        "Ranked at-risk funds with projections and variance, and one brief per fund owner.",
    ),  # fmt: skip
}


def validate_pdf(data: bytes) -> str | None:
    """The same checks the API applies, done first so the user gets a clear message."""
    if not data:
        return "The file is empty."
    if len(data) > MAX_UPLOAD_BYTES:
        return f"The file is {len(data) / 1_048_576:.1f} MB; the limit is 5 MB."
    if not data.startswith(b"%PDF"):
        return "This is not a PDF (it does not start with %PDF)."
    return None


def validate_requisition_id(value: str) -> str | None:
    if not REQUISITION_ID.match(value.strip()):
        return "A requisition id looks like SYN-REQ-0101 (letters and digits after SYN-REQ-)."
    return None


def load_requisitions(data_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = json.loads((data_dir / "requisitions.json").read_text("utf-8"))
    return rows


def load_scenarios(data_dir: Path) -> dict[str, str]:
    """Invoice scenario id -> short description (SYNTHETIC evaluation scenarios)."""
    rows = json.loads((data_dir / "scenarios.json").read_text("utf-8"))
    return {
        r["id"]: r["description"] for r in rows if r.get("input", {}).get("type") == "invoice_pdf"
    }


# ---- execution timeline ------------------------------------------------------------------------

# Only factual, non-content fields of audit payloads are shown (no model text, no arguments).
_TIMELINE_FIELDS = ("tool", "from", "to", "status", "iterations", "tool_calls", "rejected_calls",
                    "outcome", "required_role", "recommendation", "codes", "error_type", "reason",
                    "decision", "role")  # fmt: skip


def _when(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def timeline(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Audit events as a readable timeline with offsets from the first event."""
    if not events:
        return []
    start = _when(events[0]["occurred_at"])
    rows = []
    for e in events:
        payload = e.get("payload") or {}
        facts = {k: payload[k] for k in _TIMELINE_FIELDS if k in payload}
        rows.append({
            "t+ms": round((_when(e["occurred_at"]) - start).total_seconds() * 1000),
            "actor": e["actor"], "action": e["action"],
            "details": ", ".join(f"{k}={v}" for k, v in facts.items()),
        })  # fmt: skip
    return rows


def agent_breakdown(agents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per-agent latency share from the run result (measured by the orchestrator)."""
    total = sum(float(a.get("latency_s") or 0) for a in agents) or 1.0
    return [{"agent": a["agent"], "status": a["status"], "seconds": round(float(a["latency_s"]), 3),
             "share %": round(100 * float(a["latency_s"]) / total, 1),
             "model calls (iterations)": a["iterations"], "tool calls": a["tool_calls"],
             "rejected tool calls": a["rejected_calls"]} for a in agents]  # fmt: skip


# ---- metrics ----------------------------------------------------------------------------------


def parse_metrics(text: str) -> dict[str, list[tuple[str, dict[str, str], float]]]:
    """Prometheus text -> sample name -> [(name, labels, value)]."""
    out: dict[str, list[tuple[str, dict[str, str], float]]] = defaultdict(list)
    for family in text_string_to_metric_families(text):
        for s in family.samples:
            out[s.name].append((s.name, dict(s.labels), float(s.value)))
    return out


def _sum(samples: list[tuple[str, dict[str, str], float]], **match: str) -> float | None:
    vals = [v for _, lab, v in samples if all(lab.get(k) == x for k, x in match.items())]
    return sum(vals) if vals else None


def histogram_quantile(buckets: list[tuple[float, float]], q: float) -> float | None:
    """Linear interpolation inside the bucket, as PromQL's histogram_quantile does."""
    buckets = sorted(buckets)
    if not buckets or buckets[-1][1] <= 0:
        return None
    total = buckets[-1][1]
    rank = q * total
    prev_le, prev_count = 0.0, 0.0
    for le, count in buckets:
        if count >= rank:
            if math.isinf(le):
                return prev_le
            if count == prev_count:
                return le
            return prev_le + (le - prev_le) * (rank - prev_count) / (count - prev_count)
        prev_le, prev_count = le, count
    return None


def bucket_series(
    metrics: dict[str, list[tuple[str, dict[str, str], float]]], name: str, **match: str
) -> list[tuple[float, float]]:
    agg: dict[float, float] = defaultdict(float)
    for _, lab, v in metrics.get(f"{name}_bucket", []):
        if all(lab.get(k) == x for k, x in match.items()):
            agg[float(lab["le"])] += v
    return sorted(agg.items())


def quantiles_ms(
    metrics: dict[str, list[tuple[str, dict[str, str], float]]], name: str, **match: str
) -> dict[str, float | None]:
    b = bucket_series(metrics, name, **match)
    count = b[-1][1] if b else 0.0
    out: dict[str, float | None] = {"count": count}
    for label, q in (("p50", 0.5), ("p95", 0.95), ("p99", 0.99)):
        v = histogram_quantile(b, q) if count else None
        out[f"{label}_ms"] = None if v is None else round(v * 1000, 1)
    return out


def snapshot(text: str) -> dict[str, Any]:
    """Cumulative view of one /metrics scrape (since each process started)."""
    m = parse_metrics(text)
    req = m.get("unifinops_http_requests_total", [])
    total = _sum(req)
    errors = _sum(req, status_class="5xx")
    stages = sorted(
        {lab["stage"] for _, lab, _ in m.get("unifinops_stage_duration_seconds_bucket", [])}
    )
    return {
        "http_requests_total": total,
        "http_5xx_total": errors,
        "http_error_ratio": (errors or 0.0) / total if total else None,
        "http_rejected_total": _sum(m.get("unifinops_http_rejected_total", [])),
        "http_inflight": _sum(m.get("unifinops_http_inflight_requests", [])),
        "http_latency": quantiles_ms(m, "unifinops_http_request_duration_seconds"),
        "stages": {s: quantiles_ms(m, "unifinops_stage_duration_seconds", stage=s) for s in stages},
        "workflow_runs": {f"{lab['workflow']} {lab['mode']} {lab['outcome']}": v
                          for _, lab, v in m.get("unifinops_workflow_runs_total", [])},
        "llm_latency": quantiles_ms(m, "unifinops_llm_call_duration_seconds"),
        "llm_tokens": {lab.get("kind", "?"): v for _, lab, v in m.get("unifinops_llm_tokens_total", [])},
        "llm_events": {lab.get("event", "?"): v for _, lab, v in m.get("unifinops_llm_events_total", [])},
        "db_pool_checked_out": _sum(m.get("unifinops_db_pool_checked_out", [])),
        "db_pool_wait": quantiles_ms(m, "unifinops_db_pool_wait_seconds"),
        "db_pool_timeouts": _sum(m.get("unifinops_db_pool_events_total", []), event="timeout"),
        "db_query": quantiles_ms(m, "unifinops_db_query_duration_seconds"),
        "queue_jobs": {lab["status"]: v for _, lab, v in m.get("unifinops_queue_jobs", [])},
        "queue_oldest_age_s": _sum(m.get("unifinops_queue_oldest_queued_age_seconds", [])),
        "tool_calls": {f"{lab['outcome']}": v for _, lab, v in m.get("unifinops_tool_calls_total", [])},
        "rag_chunks": quantiles_ms(m, "unifinops_rag_retrieved_chunks"),
    }  # fmt: skip


# PromQL used when a Prometheus server is reachable (rates need two scrapes over time).
PROMQL: dict[str, tuple[str, str]] = {
    "Request rate": ("sum(rate(unifinops_http_requests_total[5m]))", "req/s"),
    "5xx error ratio": (
        'sum(rate(unifinops_http_requests_total{status_class="5xx"}[5m])) / '
        "sum(rate(unifinops_http_requests_total[5m]))", "ratio"),
    "API p50": ("histogram_quantile(0.5, sum by (le) (rate(unifinops_http_request_duration_seconds_bucket[5m])))", "s"),
    "API p95": ("histogram_quantile(0.95, sum by (le) (rate(unifinops_http_request_duration_seconds_bucket[5m])))", "s"),
    "API p99": ("histogram_quantile(0.99, sum by (le) (rate(unifinops_http_request_duration_seconds_bucket[5m])))", "s"),
    "Admission refusals": ("sum(rate(unifinops_http_rejected_total[5m]))", "req/s"),
    "Queued job end-to-end p95": ("histogram_quantile(0.95, sum by (le) (rate(unifinops_job_end_to_end_seconds_bucket[5m])))", "s"),
    "Queue wait p95": ("histogram_quantile(0.95, sum by (le) (rate(unifinops_job_queue_wait_seconds_bucket[5m])))", "s"),
    "Job execution p95": ("histogram_quantile(0.95, sum by (le) (rate(unifinops_job_execution_seconds_bucket[5m])))", "s"),
    "LLM call p95": ("histogram_quantile(0.95, sum by (le) (rate(unifinops_llm_call_duration_seconds_bucket[5m])))", "s"),
    "LLM tokens rate": ("sum(rate(unifinops_llm_tokens_total[5m]))", "tokens/s"),
    "DB pool checked out": ("sum(unifinops_db_pool_checked_out)", "connections"),
    "DB pool wait p95": ("histogram_quantile(0.95, sum by (le) (rate(unifinops_db_pool_wait_seconds_bucket[5m])))", "s"),
    "Queue depth (queued)": ('max(unifinops_queue_jobs{status="queued"})', "jobs"),
    "Active jobs (running)": ('max(unifinops_queue_jobs{status="running"})', "jobs"),
    "Worker CPU": ('sum(rate(process_cpu_seconds_total{job="unifinops-worker"}[5m]))', "cores"),
    "Worker memory": ('sum(process_resident_memory_bytes{job="unifinops-worker"})', "bytes"),
}  # fmt: skip


def fmt(value: float | None, unit: str = "") -> str:
    """Formats a metric; missing values are shown as unavailable, never as zero."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "unavailable"
    if unit == "s":
        return f"{value * 1000:.0f} ms" if value < 1 else f"{value:.2f} s"
    if unit == "ratio":
        return f"{value * 100:.2f} %"
    if unit == "bytes":
        return f"{value / 1_048_576:.0f} MiB"
    if unit == "ms":
        return f"{value:.0f} ms"
    if unit == "count" or (not unit and float(value).is_integer()):
        return f"{value:,.0f}"  # counters and gauges of whole things: no decimals
    return f"{value:,.2f} {unit}".strip()
