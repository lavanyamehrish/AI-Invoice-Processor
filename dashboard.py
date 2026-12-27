import os

import httpx
import streamlit as st

from invoice.schema import Fields

API = os.getenv("INVOICE_API_URL", "http://127.0.0.1:8000")
STATUSES = ["needs_review", "approved", "failed"]
LABELS = {"needs_review": "Needs review", "approved": "Approved", "failed": "Failed"}


def api(method, path, **kwargs):
    try:
        response = httpx.request(method, API + path, timeout=1350, **kwargs)
        response.raise_for_status()
        return response
    except httpx.HTTPStatusError as error:
        try:
            detail = error.response.json().get("detail", "Unexpected server response.")
        except ValueError:
            detail = "Unexpected server response."
        st.error(detail if isinstance(detail, str) else str(detail))
    except httpx.RequestError:
        st.error("The invoice API is unavailable. Check that it is running.")
    return None


def overview():
    response = api("GET", "/stats")
    if response is None:
        return
    stats = response.json()
    for column, label, value in zip(st.columns(4), ["Invoices", *LABELS.values()], [
        stats["total"], *(stats["statuses"].get(status, 0) for status in STATUSES),
    ]):
        column.metric(label, value)
    st.subheader("Validation and processing failures")
    if stats["issues"]:
        counts = sorted(stats["issues"].items(), key=lambda item: item[1], reverse=True)
        st.dataframe([{"Issue": issue.replace("_", " "), "Invoices": count} for issue, count in counts],
                     hide_index=True, width="stretch")
    else:
        st.info("No failures recorded.")


def upload():
    with st.form("upload", clear_on_submit=True):
        files = st.file_uploader("Invoices", type=["pdf", "png", "jpg", "jpeg", "tiff", "tif"],
                                 accept_multiple_files=True, help="Up to 5 files, 12 MiB each and 25 MiB combined.")
        submitted = st.form_submit_button("Process invoices", type="primary")
    if submitted:
        if not 1 <= len(files) <= 5 or sum(file.size for file in files) > 25 * 1024 * 1024:
            st.error("Choose 1–5 invoices totaling at most 25 MiB.")
            return
        with st.spinner("Extracting and validating invoices…"):
            response = api("POST", "/invoices", files=[
                ("files", (file.name, file.getvalue(), file.type)) for file in files
            ])
        if response is not None:
            st.session_state.upload_results = response.json()
    if results := st.session_state.get("upload_results"):
        st.dataframe([{"ID": row["id"], "File": row["filename"], "Status": LABELS[row["status"]],
                       "Issues": ", ".join(row["issues"])} for row in results], hide_index=True)


def review(invoice_id):
    response = api("GET", f"/invoices/{invoice_id}")
    if response is None:
        return
    row = response.json()
    st.subheader(f'Invoice #{invoice_id} · {LABELS[row["status"]]}')
    st.text(row["filename"])
    for issue in row["issues"]:
        st.warning(issue.replace("_", " "))
    if st.button("Prepare original download", key=f"original-{invoice_id}"):
        original = api("GET", f"/invoices/{invoice_id}/original")
        if original is not None:
            st.download_button("Download original", original.content, file_name=row["filename"])
    with st.expander("Original extraction evidence"):
        st.caption("Scores are heuristic rankings, not probabilities.")
        if row["evidence"]:
            st.dataframe([{"Field": key, **proof} for key, proof in row["evidence"].items()], hide_index=True)
        else:
            st.info("No fields were extracted.")
    with st.expander("Audit history"):
        st.json(row["audit"])
    if row["status"] == "failed":
        return
    with st.form(f"review-{invoice_id}-{row['version']}"):
        left, right = st.columns(2)
        values = {}
        for index, field in enumerate(Fields.model_fields):
            column = left if index % 2 == 0 else right
            values[field] = column.text_input(field.replace("_", " ").title(),
                                              value=row["fields"].get(field) or "")
        reviewer = st.text_input("Reviewer name")
        save = st.form_submit_button("Save corrections")
        approve = st.form_submit_button("Approve invoice", type="primary")
    if save or approve:
        response = api("POST", f"/invoices/{invoice_id}/review", json={
            "fields": {key: value.strip() or None for key, value in values.items()},
            "reviewer": reviewer, "approve": approve, "version": row["version"],
        })
        if response is not None:
            st.session_state.review_notice = "Invoice approved." if approve else "Corrections saved."
            st.rerun()


def browse():
    if notice := st.session_state.pop("review_notice", None):
        st.success(notice)
    left, right = st.columns(2)
    q = left.text_input("Search by vendor, invoice number or filename", max_chars=200)
    status = right.selectbox("Status", [None, *STATUSES], format_func=lambda value: LABELS.get(value, "All statuses"))
    offset = (st.number_input("Page", min_value=1, step=1) - 1) * 25
    params = {"q": q, **({"status": status} if status else {})}
    if st.button("Prepare CSV"):
        response = api("GET", "/invoices/export", params=params)
        if response is not None:
            st.download_button("Download CSV", response.content, "invoices.csv", "text/csv")
    response = api("GET", "/invoices", params={**params, "offset": offset, "limit": 25})
    if response is None:
        return
    rows = response.json()
    if not rows:
        st.info("No invoices match this page and filter.")
        return
    st.dataframe([{"ID": row["id"], "Vendor": row["fields"].get("vendor_name"),
                   "Invoice": row["fields"].get("invoice_number"), "File": row["filename"],
                   "Total": row["fields"].get("total"), "Currency": row["fields"].get("currency"),
                   "Status": LABELS[row["status"]]} for row in rows], hide_index=True, width="stretch")
    row_by_id = {row["id"]: row for row in rows}
    selected = st.selectbox("Open invoice", row_by_id, index=None,
                            format_func=lambda value: f"#{value} — {row_by_id[value]['filename']}")
    if selected is not None:
        review(selected)


st.set_page_config(page_title="Invoice Desk", page_icon="🧾", layout="wide")
st.title("Invoice Desk")
view = st.sidebar.radio("Workspace", ["Overview", "Upload", "Invoices"])
{"Overview": overview, "Upload": upload, "Invoices": browse}[view]()
