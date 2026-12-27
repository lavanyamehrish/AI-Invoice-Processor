import re
from datetime import date
from decimal import Decimal

from invoice.schema import Evidence, Fields

REQUIRED = ("vendor_name", "invoice_number", "invoice_date", "subtotal", "tax", "total", "currency")


def validate(fields: Fields, evidence: dict[str, Evidence], *, duplicate: bool = False) -> list[str]:
    issues = [f"missing:{key}" for key in REQUIRED if getattr(fields, key) is None]
    issues.extend(f"uncertain:{key}" for key, proof in evidence.items() if proof.confidence < 0.8)
    if fields.invoice_date and fields.invoice_date > date.today():
        issues.append("invoice_date_in_future")
    if fields.due_date and fields.invoice_date and fields.due_date < fields.invoice_date:
        issues.append("due_before_invoice")
    if fields.gstin and not re.fullmatch(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]", fields.gstin):
        issues.append("invalid_gstin")
    if fields.subtotal is not None and fields.tax is not None and fields.total is not None:
        tolerance = {"JPY": Decimal("0"), "KWD": Decimal("0.001"), "BHD": Decimal("0.001")}.get(
            fields.currency, Decimal("0.01")
        )
        if abs(fields.subtotal + fields.tax - fields.total) > tolerance:
            issues.append("total_mismatch")
    if duplicate:
        issues.append("duplicate_invoice")
    return issues
