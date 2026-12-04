from __future__ import annotations

from backend.domain.findings import Finding, make_finding
from backend.domain.models import VendorRec


def check_vendor(vendor: VendorRec | None, vendor_id: str) -> list[Finding]:
    if vendor is None:
        return [make_finding("vendor_unknown", f"Vendor {vendor_id} is not in the vendor master.")]
    findings: list[Finding] = []
    if vendor.status != "active":
        findings.append(
            make_finding(
                "vendor_inactive",
                f"Vendor {vendor.id} is {vendor.status}.",
                [f"vendor:{vendor.id}"],
            )
        )
    if not vendor.approved:
        findings.append(
            make_finding(
                "vendor_not_approved",
                f"Vendor {vendor.id} is not approved.",
                [f"vendor:{vendor.id}"],
            )
        )
    return findings
