"""Deterministic mock-LLM behaviours used by CI, evals, and the offline demo.

Each policy reads the conversation (task and tool results, which arrive as untrusted data) and
returns the next tool call or the final JSON, like a cooperative model would. They are test
doubles: they let the whole pipeline run with no provider, key, or network.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from agents.llm import LLMResponse, Message, Policy, ToolCall

MOCK_MODEL = "mock-llm-v1"


# ---- conversation helpers ----------------------------------------------------------------------


def unwrap(content: str) -> Any:
    """Parse the JSON inside an <untrusted_data> wrapper (or return the raw text)."""
    start = content.find(">\n")
    end = content.rfind("\n</untrusted_data>")
    body = content[start + 2 : end] if start != -1 and end != -1 else content
    body = body.replace("&lt;/untrusted_data&gt;", "</untrusted_data>")
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return body


def task_of(messages: Sequence[Message]) -> dict[str, Any]:
    user = next(m for m in messages if m["role"] == "user")
    data = unwrap(user["content"])
    return data if isinstance(data, dict) else {}


def tool_results(messages: Sequence[Message]) -> list[tuple[str, Any]]:
    names: dict[str, str] = {}
    out: list[tuple[str, Any]] = []
    for m in messages:
        for tc in m.get("tool_calls") or []:
            names[tc["id"]] = tc["function"]["name"]
        if m["role"] == "tool":
            out.append((names.get(m["tool_call_id"], "?"), unwrap(m["content"])))
    return out


def called(messages: Sequence[Message]) -> list[str]:
    return [name for name, _ in tool_results(messages)]


def call(name: str, n: int, **arguments: Any) -> LLMResponse:
    return LLMResponse(tool_calls=[ToolCall(id=f"call_{name}_{n}", name=name, arguments=arguments)])


def final(payload: dict[str, Any]) -> LLMResponse:
    return LLMResponse(content=json.dumps(payload))


def finding_codes(result: Any) -> list[dict[str, Any]]:
    if isinstance(result, dict):
        return list(result.get("findings") or [])
    return []


# ---- intake ------------------------------------------------------------------------------------

_FIELD = {
    "vendor_id": r"^Vendor ID:\s*(\S+)\s*$",
    "invoice_number": r"^Invoice Number:\s*(\S+)\s*$",
    "invoice_date": r"^Invoice Date:\s*(\d{4}-\d{2}-\d{2})\s*$",
    "po_id": r"^PO Number:\s*(\S+)\s*$",
    "currency": r"^Currency:\s*([A-Z]{3})\s*$",
    "subtotal": r"^Subtotal:\s*([\d.]+)\s*$",
    "tax": r"^Tax:\s*([\d.]+)\s*$",
    "total": r"^Total:\s*([\d.]+)\s*$",
}
_ROW = re.compile(r"^(\d+) \| (.+) \| (\d+) \| ([\d.]+) \| ([\d.]+)$", re.MULTILINE)


def extract_invoice(text: str) -> dict[str, Any]:
    invoice: dict[str, Any] = {}
    for field, pattern in _FIELD.items():
        match = re.search(pattern, text, re.MULTILINE)
        invoice[field] = match.group(1) if match else None
    invoice["lines"] = [
        {
            "line_no": int(m.group(1)),
            "description": m.group(2).strip(),
            "quantity": int(m.group(3)),
            "unit_price": m.group(4),
            "amount": m.group(5),
        }
        for m in _ROW.finditer(text)
    ]
    return invoice


def intake_policy(messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
    task, done = task_of(messages), tool_results(messages)
    if "requisition_id" in task:
        if not done:
            return call("get_requisition", 1, requisition_id=task["requisition_id"])
        return final(
            {"requisition": done[-1][1].get("requisition"), "missing_fields": [], "notes": ""}
        )
    if not done:
        return call("parse_pdf_text", 1, document_id=task["document_id"])
    text = done[0][1].get("text", "") if isinstance(done[0][1], dict) else ""
    invoice = extract_invoice(text)
    if len(done) == 1:
        return call("validate_invoice_schema", 2, **invoice)
    codes = [f["code"] for f in finding_codes(done[-1][1])]
    confidence = {k: (0.98 if v not in (None, []) else 0.0) for k, v in invoice.items()}
    return final(
        {
            "invoice": invoice,
            "field_confidence": confidence,
            "low_confidence_fields": [],
            "notes": f"Validation findings: {', '.join(codes) or 'none'}.",
        }
    )


# ---- reconciliation ----------------------------------------------------------------------------


def reconciliation_policy(
    messages: Sequence[Message], tools: Sequence[dict[str, Any]]
) -> LLMResponse:
    task, done = task_of(messages), called(messages)
    invoice = task.get("invoice", {})
    plan: list[tuple[str, dict[str, Any]]] = []
    if invoice.get("vendor_id"):
        plan.append(("get_vendor", {"vendor_id": invoice["vendor_id"]}))
    if invoice.get("po_id"):
        plan += [("get_po", {"po_id": invoice["po_id"]}), ("get_grn", {"po_id": invoice["po_id"]})]
    plan += [("find_duplicates", {}), ("run_three_way_match", {})]
    for n, (name, args) in enumerate(plan, start=1):
        if name not in done:
            return call(name, n, **args)
    results = dict(tool_results(messages))
    dup = finding_codes(results.get("find_duplicates"))
    match = finding_codes(results.get("run_three_way_match"))
    issues = [
        {"code": f["code"], "explanation": f["message"], "evidence": f.get("evidence", [])}
        for f in dup + match
    ]
    vendor = (
        (results.get("get_vendor") or {}).get("vendor")
        if isinstance(results.get("get_vendor"), dict)
        else None
    )
    if vendor and vendor.get("status") != "active":
        issues.append({"code": "vendor_inactive", "explanation": f"Vendor {vendor['id']} is {vendor['status']}.",
                       "evidence": [f"vendor:{vendor['id']}"]})  # fmt: skip
    summary = (
        "Invoice matches its PO and goods receipt."
        if not issues
        else f"{len(issues)} reconciliation issue(s): " + ", ".join(i["code"] for i in issues) + "."
    )
    return final(
        {
            "summary": summary,
            "issues": issues,
            "matched": not match,
            "duplicate_suspected": bool(dup),
        }
    )


# ---- policy ------------------------------------------------------------------------------------

QUERY_FOR_CODE = {
    "bid_threshold_no_bid": "competitive bidding required for expenditures of $100,000 or more",
    "bid_required": "competitive bidding required for expenditures of $100,000 or more",
    "split_purchase": "splitting purchases to avoid competitive bidding requirements",
    "fund_restriction": "restricted funds use for specific purposes",
    "cost_analysis_required": "federal funds procurement price reasonableness cost analysis",
    "vendor_inactive": "supplier selection and approved suppliers",
    "vendor_not_approved": "supplier selection and approved suppliers",
    "duplicate_invoice": "payment to suppliers for goods and services",
    "high_value": "purchases of goods and services approval authority",
}
DEFAULT_QUERY = "purchases of goods and services general policy"


def policy_policy(messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
    task = task_of(messages)
    subject = {k: task[k] for k in ("po_id", "requisition_id") if task.get(k)}
    plan: list[tuple[str, dict[str, Any]]] = []
    if subject:
        plan += [("check_bid_threshold", subject), ("check_fund_restriction", subject)]
    if task.get("requisition_id"):
        plan.append(("check_split_purchase", {"requisition_id": task["requisition_id"]}))
    codes = [f["code"] for f in task.get("deterministic_findings", [])]
    queries = list(dict.fromkeys(QUERY_FOR_CODE[c] for c in codes if c in QUERY_FOR_CODE)) or [
        DEFAULT_QUERY
    ]
    plan += [("search_policy", {"query": q, "k": 3}) for q in queries[:3]]
    seen = tool_results(messages)
    for n, (name, args) in enumerate(plan, start=1):
        if n > len(seen):
            return call(name, n, **args)
    searches = [r for name, r in seen if name == "search_policy" and isinstance(r, dict)]
    assessments = []
    for query, result in zip(queries, searches, strict=False):
        hits = result.get("results", [])
        code = next((c for c in codes if QUERY_FOR_CODE.get(c) == query), None)
        assessments.append(
            {
                "topic": query,
                "related_finding": code,
                "explanation": (
                    f"Retrieved {len(hits)} passage(s) from public UC procurement text relevant to "
                    f"'{query}'. Thresholds applied by the checks come from an illustrative "
                    "configuration, not verified current UC policy."
                ),
                "citations": [h["chunk_id"] for h in hits[:2]],
            }
        )
    return final(
        {
            "summary": f"Policy context gathered for {len(assessments)} topic(s).",
            "assessments": assessments,
        }
    )


# ---- budget ------------------------------------------------------------------------------------


def budget_policy(messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
    task = task_of(messages)
    fund_id = str(task.get("fund_id", ""))
    plan = [("get_fund_variance", {"fund_id": fund_id}),
            ("get_fund_spend_breakdown", {"fund_id": fund_id})]  # fmt: skip
    done = called(messages)
    for n, (name, args) in enumerate(plan, start=1):
        if name not in done:
            return call(name, n, **args)
    results = dict(tool_results(messages))
    variance = (results.get("get_fund_variance") or {}).get("variance") or {}
    breakdown = (results.get("get_fund_spend_breakdown") or {}).get("breakdown") or {}
    drivers = [
        {"ref": f"category:{c['expense_category']}", "amount": c["amount"],
         "note": f"{c['entries']} ledger entries in {c['expense_category']} this fiscal year."}
        for c in breakdown.get("by_category", [])[:2]
    ] + [
        {"ref": f"po:{p['po_id']}", "amount": p["amount"],
         "note": f"Open commitment to {p['vendor_id']} issued {p['issued_on']}."}
        for p in breakdown.get("open_commitments", [])[:1]
    ]  # fmt: skip
    risk = variance.get("risk_level", "ok")
    if variance:
        summary = (
            f"{fund_id}: spent {variance['actual']} of {variance['budget']} with "
            f"{variance['days_elapsed']} of {variance['days_in_year']} days elapsed; burn rate "
            f"{variance['burn_rate_per_day']} per day projects {variance['projected_actual']} plus "
            f"{variance['commitments']} open commitments, {variance['projected_overrun_pct']}% "
            f"against budget. Risk level: {risk}."
        )
    else:
        summary = f"{fund_id}: no budget position was found."
    follow_ups = (
        ["Confirm whether the largest open commitments are still required this fiscal year.",
         "Review planned spend in the largest categories for the remaining months."]
        if risk != "ok" else []
    )  # fmt: skip
    return final(
        {
            "fund_id": fund_id,
            "risk_level": risk,
            "summary": summary,
            "drivers": drivers,
            "follow_ups": follow_ups,
            "evidence_refs": [f"fund:{fund_id}"] + [d["ref"] for d in drivers],
        }
    )


# ---- risk --------------------------------------------------------------------------------------

RULE_TEXT = {
    "duplicate": "possible duplicate of a recorded invoice",
    "high_amount": "amount at or above the high-value review level",
    "low_po_match": "low share of invoice value matching the purchase order",
    "high_vendor_frequency": "unusually many invoices from this vendor in 30 days",
}


def risk_policy(messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
    task, results = task_of(messages), tool_results(messages)
    fund_id = task.get("fund_id")
    if not results:
        if fund_id:
            return call("get_fund_anomalies", 1, fund_id=fund_id)
        return call("get_invoice_risk_score", 1)
    name, result = results[-1]
    subject = f"fund:{fund_id}" if fund_id else f"invoice:{task.get('subject_id', '')}"
    result = result if isinstance(result, dict) else {}
    if "error" in result:
        return final({"subject": subject, "available": False, "flagged": False,
                      "explanation": f"No score available: {result['error']}"})  # fmt: skip
    if name == "get_fund_anomalies":
        flagged = [t for t in result.get("top", []) if t["flagged"]]
        signals = [f"{t['subject']}: score {t['score']}"
                   + (f" ({', '.join(RULE_TEXT.get(h, h) for h in t['rule_hits'])})" if t["rule_hits"] else "")
                   for t in flagged]  # fmt: skip
        return final({
            "subject": subject, "available": True, "model_version": result.get("model_version"),
            "score": result.get("max_score"), "flagged": result.get("flagged_count", 0) > 0,
            "signals": signals[:10],
            "explanation": f"{result.get('flagged_count', 0)} of {result.get('invoices_scored', 0)} "
            "invoices on this fund scored above the review threshold. Review signal from a model "
            "trained on SYNTHETIC data; not a finding of fraud.",
        })  # fmt: skip
    risk = result.get("risk", {})
    signals = [RULE_TEXT.get(h, h) for h in risk.get("rule_hits", [])]
    return final({
        "subject": subject, "available": True, "model_version": risk.get("model_version"),
        "score": risk.get("score"), "flagged": bool(risk.get("flagged")), "signals": signals,
        "explanation": ("Score above the review threshold; a reviewer may look at "
                        + (", ".join(signals) or "the invoice pattern") + "."
                        if risk.get("flagged") else "Score below the review threshold.")
        + " Review signal from a model trained on SYNTHETIC data; not a finding of fraud.",
    })  # fmt: skip


# ---- briefing ----------------------------------------------------------------------------------


def briefing_policy(messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
    task, results = task_of(messages), tool_results(messages)
    outcome = task.get("deterministic_outcome", "needs_more_information")
    findings = task.get("findings", [])
    key_points = [f"{f['code']}: {f['message']}" for f in findings][:12]
    evidence = sorted({e for f in findings for e in f.get("evidence", [])})[:40]
    headline = (
        f"{task.get('workflow', 'WF')} {task.get('subject_id', '')}: {outcome.replace('_', ' ')}"
    )
    next_steps = list(task.get("required_documents", []))[:12] or [
        "Review the evidence and decide."
    ]
    summary = (
        task.get("context_summary") or f"{len(findings)} finding(s) from deterministic checks."
    )
    if not results:
        return call("create_approval_request", 1, headline=headline[:200], summary=summary[:2000],
                    key_points=key_points, next_steps=next_steps, evidence_refs=evidence)  # fmt: skip
    created = results[-1][1] if isinstance(results[-1][1], dict) else {}
    return final(
        {
            "headline": headline[:200],
            "recommendation": outcome,
            "summary": summary[:2000],
            "key_points": key_points,
            "next_steps": next_steps,
            "approval_request_id": created.get("approval_request_id"),
            "evidence_refs": evidence,
        }
    )


COOPERATIVE: dict[str, Policy] = {
    "intake": intake_policy,
    "reconciliation": reconciliation_policy,
    "policy": policy_policy,
    "briefing": briefing_policy,
    "budget": budget_policy,
    "risk": risk_policy,
}
