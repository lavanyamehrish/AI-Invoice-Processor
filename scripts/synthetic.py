"""Generate reproducible invoice fixtures without customer data."""

from pathlib import Path

import pymupdf


def invoice_pdf(number="INV-1042", total="1180.00", *, scanned=False):
    with pymupdf.open() as document:
        page = document.new_page()
        lines = [
            "TAX INVOICE", "Vendor: Fern & Finch Supplies", f"Invoice No: {number}",
            "Invoice Date: 2025-04-21", "Due Date: 2025-05-21", "Currency: INR",
            "GSTIN: 27ABCDE1234F1Z5", "Subtotal: 1000.00", "Tax: 180.00", f"Total: {total}",
        ]
        for index, line in enumerate(lines):
            page.insert_text((64, 85 + index * 30), line, fontsize=16)
        if not scanned:
            return document.tobytes()
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2, 2))
        with pymupdf.open() as raster:
            scan = raster.new_page()
            scan.insert_image(scan.rect, pixmap=pixmap)
            return raster.tobytes()


def invoice_png():
    with pymupdf.open(stream=invoice_pdf("IMG-1044"), filetype="pdf") as document:
        return document[0].get_pixmap(matrix=pymupdf.Matrix(2, 2)).tobytes("png")


if __name__ == "__main__":
    output = Path("samples")
    output.mkdir(exist_ok=True)
    (output / "text-invoice.pdf").write_bytes(invoice_pdf())
    (output / "review-invoice.pdf").write_bytes(invoice_pdf("INV-1043", "1200", scanned=True))
    (output / "image-invoice.png").write_bytes(invoice_png())
