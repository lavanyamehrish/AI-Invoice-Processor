from datetime import date
from decimal import Decimal
import shutil

import pytest

from invoice.extraction import extract
from invoice.ocr import Page, read_pages
from invoice.schema import Evidence, Fields
from invoice.validation import validate
from scripts.synthetic import invoice_pdf, invoice_png


def test_extract_financial_fields_from_pdf():
    fields, evidence = extract(read_pages(invoice_pdf()))
    assert fields.vendor_name == "Fern & Finch Supplies"
    assert fields.invoice_number == "INV-1042"
    assert fields.invoice_date == date(2025, 4, 21)
    assert fields.due_date == date(2025, 5, 21)
    assert fields.gstin == "27ABCDE1234F1Z5"
    assert (fields.subtotal, fields.tax, fields.total, fields.currency) == (
        Decimal(1000), Decimal(180), Decimal(1180), "INR",
    )
    assert evidence["total"].source == "pdf_text"
    assert validate(fields, evidence) == []


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="requires Tesseract")
@pytest.mark.parametrize("data", [invoice_pdf(scanned=True), invoice_png()])
def test_real_ocr_detects_nontext_documents(data):
    fields, evidence = extract(read_pages(data))
    assert fields.total == Decimal(1180)
    assert evidence["total"].source == "ocr"
    assert "uncertain:total" in validate(fields, evidence)


def test_conflict_and_ambiguous_date_are_flagged():
    fields, evidence = extract([Page(
        1, "pdf_text", "Total: INR 10\nTotal: INR 20\nDate: 02/03/2025\nDue Date: 2025-02-30"
    )])
    assert fields.invoice_date is None
    assert fields.currency == "INR"
    assert "uncertain:total" in validate(fields, evidence)
    assert "uncertain:due_date" in validate(fields, evidence)


def test_validation_flags_dates_amount_and_gstin():
    fields = Fields(invoice_date="2025-04-21", due_date="2025-04-20", subtotal=100, tax=18,
                    total=119, gstin="AAAAAAAAAAAAAAA")
    assert {"total_mismatch", "due_before_invoice", "invalid_gstin", "duplicate_invoice"} <= set(
        validate(fields, {}, duplicate=True)
    )


def test_optional_fallback_only_uses_missing_fields_with_real_evidence():
    def fallback(pages, missing):
        assert "total" not in missing
        return Fields(total=20, vendor_name="Fern", invoice_number="XYZ"), {
            "vendor_name": Evidence(page=1, source="model", excerpt="Fern", confidence=1),
            "invoice_number": Evidence(page=1, source="model", excerpt="XYZ", confidence=1),
        }

    fields, evidence = extract([Page(1, "pdf_text", "Fern\nTotal: INR 10")], fallback)
    assert (fields.total, fields.vendor_name, fields.invoice_number) == (Decimal(10), "Fern", None)
    assert evidence["vendor_name"].confidence == 0.5
