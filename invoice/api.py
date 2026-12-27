import csv
import hashlib
import io
import logging
from collections import Counter
from datetime import timezone
from pathlib import PurePosixPath
from typing import Literal

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from sqlalchemy import or_, select
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from invoice.extraction import extract
from invoice.fallback import local_model
from invoice.ocr import MAX_BYTES, DocumentError, read_pages
from invoice.schema import Evidence, Fields, Review
from invoice.storage import Audit, Invoice, Session, lock_writes
from invoice.validation import validate

app = FastAPI(title="Invoice Processing API", version="1.0.0")
logger = logging.getLogger(__name__)
Status = Literal["approved", "needs_review", "failed"]
MAX_BATCH = 5
MAX_REQUEST = 26 * 1024 * 1024


class LimitBody:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/invoices" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        length = dict(scope["headers"]).get(b"content-length", b"")
        if length.isdigit() and int(length) > MAX_REQUEST:
            response = JSONResponse({"detail": "Upload request exceeds 26 MiB."}, status_code=413)
            await response(scope, receive, send)
            return
        size = 0

        async def bounded_receive():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_REQUEST:
                raise HTTPException(413, "Upload request exceeds 26 MiB.")
            return message

        await self.app(scope, bounded_receive, send)


app.add_middleware(LimitBody)


def summary(row):
    return {
        "id": row.id, "filename": row.filename, "status": row.status,
        "version": row.version, "created_at": utc_timestamp(row.created_at),
        "fields": row.fields, "issues": row.issues,
    }


def utc_timestamp(value):
    if value.tzinfo is None:  # SQLite stores timestamps without offsets.
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def key_for(fields):
    if not fields.vendor_name or not fields.invoice_number:
        return None
    parts = (" ".join(fields.vendor_name.casefold().split()), fields.invoice_number.casefold())
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def has_duplicate(session, row):
    match = Invoice.digest == row.digest
    if row.identity:
        match = or_(match, Invoice.identity == row.identity)
    statement = select(Invoice.id).where(match, Invoice.status != "failed")
    if row.id is not None:
        # A later flagged copy cannot prevent review of the first submission.
        statement = statement.where(
            Invoice.id != row.id, or_(Invoice.id < row.id, Invoice.status == "approved")
        )
    return session.scalar(statement.limit(1)) is not None


def audit(session, row, actor, action):
    session.add(Audit(invoice_id=row.id, actor=actor, action=action, snapshot={
        "version": row.version, "status": row.status, "fields": row.fields, "issues": row.issues,
    }))


def process(data, filename):
    filename = PurePosixPath(filename.replace("\\", "/")).name
    filename = "".join(char for char in filename if char.isprintable())[:200] or "invoice"
    fields, evidence = Fields(), {}
    failure = None
    try:
        fields, evidence = extract(read_pages(data), local_model)
    except DocumentError as error:
        failure = str(error)
        logger.info("Invoice processing failed: %s", failure)
    with Session.begin() as session:
        lock_writes(session)
        row = Invoice(
            filename=filename, original=data, digest=hashlib.sha256(data).hexdigest(),
            identity=key_for(fields), fields=fields.model_dump(mode="json"),
            evidence={key: proof.model_dump() for key, proof in evidence.items()},
        )
        row.issues = [failure] if failure else validate(fields, evidence, duplicate=has_duplicate(session, row))
        row.status = "failed" if failure else ("needs_review" if row.issues else "approved")
        session.add(row)
        session.flush()
        audit(session, row, "system", "processed")
        return summary(row)


@app.post("/invoices", status_code=201)
async def upload(files: list[UploadFile] = File(...)):
    if not 1 <= len(files) <= MAX_BATCH:
        raise HTTPException(400, "Submit 1–5 files per batch.")
    for file in files:
        if file.size is None or not 1 <= file.size <= MAX_BYTES:
            raise HTTPException(413, "Each file must be nonempty and at most 12 MiB.")
    results = []
    for file in files:
        results.append(await run_in_threadpool(process, await file.read(), file.filename or "invoice"))
    return results


def query(status, q):
    statement = select(Invoice)
    if status:
        statement = statement.where(Invoice.status == status)
    if q:
        if not q.isprintable():
            raise HTTPException(422, "Search must not contain control characters.")
        statement = statement.where(or_(
            Invoice.filename.icontains(q, autoescape=True),
            Invoice.fields["vendor_name"].as_string().icontains(q, autoescape=True),
            Invoice.fields["invoice_number"].as_string().icontains(q, autoescape=True),
        ))
    return statement.order_by(Invoice.id.desc())


@app.get("/invoices")
def invoices(status: Status | None = None, q: str = Query("", max_length=200),
             limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    with Session() as session:
        return [summary(row) for row in session.scalars(query(status, q).limit(limit).offset(offset))]


def csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    if isinstance(value, str) and value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


@app.get("/invoices/export")
def export(status: Status | None = None, q: str = Query("", max_length=200)):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["id", "filename", "status", *Fields.model_fields, "issues"])
    with Session() as session:
        for row in session.scalars(query(status, q).execution_options(yield_per=200)):
            writer.writerow(map(csv_cell, [
                row.id, row.filename, row.status, *(row.fields.get(key) for key in Fields.model_fields),
                "; ".join(row.issues),
            ]))
    return Response(buffer.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="invoices.csv"'})


@app.get("/stats")
def stats():
    statuses, issues = Counter(), Counter()
    with Session() as session:
        for status, failures in session.execute(select(Invoice.status, Invoice.issues)):
            statuses[status] += 1
            issues.update(failures)
    return {"total": sum(statuses.values()), "statuses": dict(statuses), "issues": dict(issues)}


def get_invoice(session, invoice_id):
    row = session.get(Invoice, invoice_id)
    if not row:
        raise HTTPException(404, "Invoice not found.")
    return row


@app.get("/invoices/{invoice_id}")
def detail(invoice_id: int):
    with Session() as session:
        row = get_invoice(session, invoice_id)
        changes = session.scalars(select(Audit).where(Audit.invoice_id == invoice_id).order_by(Audit.id))
        return {**summary(row), "evidence": row.evidence, "audit": [
            {"actor": entry.actor, "action": entry.action, "created_at": utc_timestamp(entry.created_at),
             **entry.snapshot} for entry in changes
        ]}


@app.get("/invoices/{invoice_id}/original")
def original(invoice_id: int):
    with Session() as session:
        row = get_invoice(session, invoice_id)
        return Response(row.original, media_type="application/octet-stream", headers={
            "Content-Disposition": f'attachment; filename="invoice-{row.id}.bin"',
            "X-Content-Type-Options": "nosniff",
        })


@app.post("/invoices/{invoice_id}/review")
def review(invoice_id: int, request: Review):
    with Session.begin() as session:
        lock_writes(session)
        row = get_invoice(session, invoice_id)
        if row.status == "failed" or row.version != request.version:
            raise HTTPException(409, "Invoice failed processing or changed; reload before reviewing.")
        updated = request.fields.model_dump(mode="json")
        row.identity = key_for(request.fields)
        initial = session.scalar(select(Audit).where(Audit.invoice_id == row.id).order_by(Audit.id).limit(1))
        remaining_evidence = {
            key: Evidence.model_validate(proof) for key, proof in row.evidence.items()
            if updated.get(key) == initial.snapshot["fields"].get(key)
        }
        issues = validate(request.fields, {} if request.approve else remaining_evidence,
                          duplicate=has_duplicate(session, row))
        if request.approve and issues:
            raise HTTPException(422, {"issues": issues})
        row.fields = updated
        row.issues = issues
        row.status = "approved" if request.approve else "needs_review"
        row.version += 1
        audit(session, row, request.reviewer, "approved" if request.approve else "corrected")
        return summary(row)
