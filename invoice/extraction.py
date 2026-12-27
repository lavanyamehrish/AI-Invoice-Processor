import re
from datetime import datetime
from typing import Protocol

from pydantic import ValidationError

from invoice.ocr import Page
from invoice.schema import Evidence, Fields

LABELS = {
    "vendor_name": r"vendor(?: name)?|supplier(?: name)?|seller",
    "invoice_number": r"invoice\s*(?:number|no\.?|#)|invoice\s*id",
    "invoice_date": r"invoice date|issue date|date",
    "due_date": r"due date|payment due",
    "subtotal": r"sub\s*total|taxable amount",
    "tax": r"tax(?: amount)?|total (?:tax|gst)|vat|gst",
    "total": r"grand total|invoice total|amount due|total(?: amount)?",
    "currency": r"currency",
    "gstin": r"(?:vendor |supplier )?gstin",
}
CURRENCY = re.compile(r"\b(?:INR|USD|EUR|GBP|CAD|AUD|JPY|CHF|AED|SGD)\b|[₹€£]", re.I)
SYMBOLS = {"₹": "INR", "€": "EUR", "£": "GBP"}


class Fallback(Protocol):
    def __call__(self, pages: list[Page], missing: set[str]) -> tuple[Fields, dict[str, Evidence]]: ...


def parse_value(field: str, raw: str):
    if field.endswith("_date"):
        for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y"):
            try:
                value = datetime.strptime(raw, pattern).date()
                if pattern in ("%d/%m/%Y", "%d-%m-%Y") and value.day <= 12 and value.day != value.month:
                    return None  # Ambiguous without a known locale.
                return value
            except ValueError:
                continue
        return None
    if field in {"subtotal", "tax", "total"}:
        amount = CURRENCY.sub("", raw).strip().lstrip("$").strip()
        if re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3})(?:\.\d{1,3})?", amount):
            return amount.replace(",", "")
        return None
    return raw


def extract(pages: list[Page], fallback: Fallback | None = None) -> tuple[Fields, dict[str, Evidence]]:
    candidates: dict[str, list[tuple[object, Evidence]]] = {}
    unreadable: dict[str, Evidence] = {}
    for page in pages:
        confidence = 0.94 if page.source == "pdf_text" else 0.74
        for line in page.text.splitlines():
            line = line.strip()
            for field, label in LABELS.items():
                match = re.fullmatch(rf"(?:{label})(?:\s*[:#]\s*|\s+)(.+)", line, re.I)
                if not match:
                    continue
                raw = match[1].strip()
                proof = Evidence(
                    page=page.number, source=page.source, excerpt=line.replace("\x00", "")[:300],
                    confidence=confidence,
                )
                try:
                    value = getattr(Fields.model_validate({field: parse_value(field, raw)}), field)
                except ValidationError:
                    value = None
                if value is None:
                    unreadable.setdefault(field, proof.model_copy(update={"confidence": 0.0}))
                    break
                candidates.setdefault(field, []).append((value, proof))
                currency = CURRENCY.search(raw) if field in {"subtotal", "tax", "total"} else None
                if currency:
                    code = SYMBOLS.get(currency[0], currency[0].upper())
                    candidates.setdefault("currency", []).append((code, proof))
                break

    values, evidence = {}, unreadable
    for field, choices in candidates.items():
        value, proof = max(choices, key=lambda choice: choice[1].confidence)
        if any(other != value for other, _ in choices):
            proof = proof.model_copy(update={"confidence": 0.45})
        values[field], evidence[field] = value, proof
    missing = set(Fields.model_fields) - values.keys()
    if fallback and missing.intersection({"vendor_name", "invoice_number", "invoice_date", "total", "currency"}):
        proposed, proofs = fallback(pages, missing)
        by_number = {page.number: page for page in pages}
        for field in missing & proofs.keys():
            proof = proofs[field]
            page = by_number.get(proof.page)
            value = getattr(proposed, field)
            if (value is not None and page and proof.excerpt.strip()
                    and "\x00" not in proof.excerpt and proof.excerpt in page.text):
                values[field] = value
                evidence[field] = proof.model_copy(update={"source": "fallback", "confidence": 0.5})
    return Fields(**values), evidence
