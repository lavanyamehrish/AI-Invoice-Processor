"""Standalone synthetic-only demo for Streamlit Community Cloud."""

import json
import sqlite3

import streamlit as st

from invoice.extraction import extract
from invoice.ocr import PDF_LOCK, DocumentError, read_pages
from invoice.validation import validate
from scripts.synthetic import invoice_pdf, invoice_png

SAMPLES = {
    "Text PDF": invoice_pdf,
    "Scanned PDF with a total mismatch": lambda: invoice_pdf("INV-1043", "1200", scanned=True),
    "PNG invoice": invoice_png,
}


def session_database():
    if "demo_db" not in st.session_state:
        # Streamlit reruns may execute on different threads. The connection is
        # private to one browser session and stores nothing on disk.
        db = sqlite3.connect(":memory:", check_same_thread=False)
        with db:
            db.execute("CREATE TABLE results (sample TEXT PRIMARY KEY, report TEXT NOT NULL)")
        st.session_state.demo_db = db
    return st.session_state.demo_db


def process_sample(sample):
    with PDF_LOCK:
        data = SAMPLES[sample]()
    try:
        fields, evidence = extract(read_pages(data))
    except DocumentError as error:
        return {"status": "Failed", "fields": {}, "evidence": {}, "issues": [str(error)]}
    issues = validate(fields, evidence)
    return {
        "status": "Needs review" if issues else "Approved",
        "fields": fields.model_dump(mode="json", exclude_none=True),
        "evidence": {key: proof.model_dump() for key, proof in evidence.items()},
        "issues": issues,
    }


def main():
    st.set_page_config(page_title="Invoice Desk Demo", page_icon="🧾")
    st.title("Invoice Desk Demo")
    st.caption("Try PDF extraction and OCR on synthetic invoices. Uploads are disabled.")
    db = session_database()
    sample = st.selectbox("Sample invoice", list(SAMPLES))

    if st.button("Process sample", type="primary"):
        with st.spinner("Extracting and validating…"):
            report = process_sample(sample)
        with db:
            db.execute("INSERT OR REPLACE INTO results VALUES (?, ?)", (sample, json.dumps(report)))

    if st.button("Clear session results"):
        with db:
            db.execute("DELETE FROM results")

    stored = db.execute("SELECT report FROM results WHERE sample = ?", (sample,)).fetchone()
    if stored is None:
        return

    report = json.loads(stored[0])
    st.subheader(report["status"])
    for issue in report["issues"]:
        st.warning(issue.replace("_", " "))
    if report["fields"]:
        st.dataframe(
            [{"Field": key.replace("_", " ").title(), "Value": value}
             for key, value in report["fields"].items()],
            hide_index=True,
        )
    if report["evidence"]:
        with st.expander("Extraction evidence"):
            st.caption("Confidence scores are heuristic, not probabilities.")
            st.dataframe(
                [{"Field": key, **proof} for key, proof in report["evidence"].items()],
                hide_index=True,
            )


if __name__ == "__main__":
    main()
