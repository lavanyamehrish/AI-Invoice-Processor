import os

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from invoice import storage
from invoice import api
from invoice.api import app
from scripts.synthetic import invoice_pdf


@pytest.fixture
def client(tmp_path, monkeypatch):
    url = os.getenv("TEST_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    engine = create_engine(url)
    monkeypatch.setattr(storage, "engine", engine)
    monkeypatch.setattr(storage.Session, "kw", {"bind": engine, "expire_on_commit": False})
    config = Config("alembic.ini")
    command.upgrade(config, "head")
    try:
        with TestClient(app) as client:
            yield client
    finally:
        command.downgrade(config, "base")
        engine.dispose()


def test_batch_review_export_and_audit(client):
    good = invoice_pdf()
    response = client.post("/invoices", files=[
        ("files", ("good.pdf", good, "application/pdf")),
        ("files", ("review.pdf", invoice_pdf("REV-1", "1200"), "application/pdf")),
        ("files", ("invalid.pdf", b"invalid", "application/pdf")),
    ])
    assert response.status_code == 201, response.text
    approved, flagged, failed = response.json()
    assert [row["status"] for row in response.json()] == ["approved", "needs_review", "failed"]
    assert flagged["issues"] == ["total_mismatch"]
    assert client.get(f"/invoices/{approved['id']}/original").content == good
    assert client.get("/invoices", params={"q": "fern", "status": "needs_review"}).json() == [flagged]

    path = f"/invoices/{flagged['id']}"
    review = {"fields": flagged["fields"], "version": flagged["version"], "reviewer": "Portfolio Demo", "approve": True}
    assert client.post(path + "/review", json=review).status_code == 422
    review["fields"]["total"] = "1180"
    assert client.post(path + "/review", json=review).json()["status"] == "approved"
    assert client.post(path + "/review", json=review).status_code == 409
    detail = client.get(path).json()
    assert detail["evidence"]["total"]["excerpt"] == "Total: 1200"
    assert [item["action"] for item in detail["audit"]] == ["processed", "approved"]

    duplicate = client.post("/invoices", files=[("files", ("=duplicate.pdf", good, "application/pdf"))]).json()[0]
    assert duplicate["issues"] == ["duplicate_invoice"]
    assert "'=duplicate.pdf" in client.get("/invoices/export", params={"status": "needs_review"}).text
    assert client.get("/stats").json()["statuses"] == {"approved": 2, "failed": 1, "needs_review": 1}


def test_invalid_batch_size(client):
    response = client.post("/invoices", files=[("files", ("x.pdf", b"x"))] * 6)
    assert response.status_code == 400
    assert client.get("/stats").json()["total"] == 0


def test_request_limit(client, monkeypatch):
    monkeypatch.setattr(api, "MAX_REQUEST", 100)
    response = client.post("/invoices", files=[("files", ("large.pdf", b"x" * 101))])
    assert response.status_code == 413
    response = client.post(
        "/invoices", content=iter([b"--invoice\r\n", b"x" * 101]),
        headers={"Content-Type": "multipart/form-data; boundary=invoice"},
    )
    assert response.status_code == 413
    assert client.get("/stats").json()["total"] == 0


def test_review_canonical_invoice_when_later_copy_exists(client):
    original = invoice_pdf(total="1200")
    rows = client.post("/invoices", files=[("files", ("same.pdf", original))] * 2).json()
    assert rows[1]["issues"] == ["total_mismatch", "duplicate_invoice"]
    fields = {**rows[0]["fields"], "total": "1180"}
    result = client.post(f"/invoices/{rows[0]['id']}/review", json={
        "fields": fields, "version": 1, "reviewer": "Tester", "approve": True,
    })
    assert result.status_code == 200, result.text
