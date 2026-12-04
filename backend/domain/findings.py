"""Findings from deterministic checks and the fail-closed outcome rule."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, ConfigDict

Severity = Literal["blocking", "needs_information", "info"]
Outcome = Literal["ready_for_human_review", "needs_more_information", "blocked"]

BLOCKING_CODES = frozenset(
    {
        "duplicate_invoice",
        "vendor_inactive",
        "vendor_not_approved",
        "vendor_unknown",
        "insufficient_budget",
        "fund_restriction",
    }
)
INFO_CODES = frozenset({"high_value"})


class Finding(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    severity: Severity
    message: str
    evidence: list[str] = []


def severity_for(code: str) -> Severity:
    """Unknown codes are treated as needing information: never silently ready."""
    if code in BLOCKING_CODES:
        return "blocking"
    if code in INFO_CODES:
        return "info"
    return "needs_information"


def make_finding(code: str, message: str, evidence: list[str] | None = None) -> Finding:
    return Finding(code=code, severity=severity_for(code), message=message, evidence=evidence or [])


def merge_findings(findings: Iterable[Finding]) -> list[Finding]:
    """One finding per code; evidence from repeats is combined in order."""
    merged: dict[str, Finding] = {}
    for finding in findings:
        if finding.code in merged:
            prior = merged[finding.code]
            evidence = prior.evidence + [e for e in finding.evidence if e not in prior.evidence]
            merged[finding.code] = prior.model_copy(update={"evidence": evidence})
        else:
            merged[finding.code] = finding
    return list(merged.values())


def decide_outcome(findings: Iterable[Finding]) -> Outcome:
    severities = {f.severity for f in findings}
    if "blocking" in severities:
        return "blocked"
    if "needs_information" in severities:
        return "needs_more_information"
    return "ready_for_human_review"
