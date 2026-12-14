"""POST /v1/statements/extract-file (readiness review 2026-12-14: "If statements only work inside the
app, expose and document the endpoint too"). Made-up statements only."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.security import create_api_key, key_usage

SAMPLE = Path(__file__).resolve().parents[1] / "app" / "static" / "sample-bank-statement.pdf"
URL = "/v1/statements/extract-file"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "s.db"))
    monkeypatch.setenv("BANK_STATEMENTS", "on")
    monkeypatch.delenv("PRODUCT_STATUS_OVERRIDES", raising=False)
    with TestClient(app) as c:
        yield c


def key(limit=100, scopes=None):
    raw, record = create_api_key("statements@example.test", limit, scopes=scopes)
    return raw, record


def send(client, raw, data=None, name="statement.pdf"):
    return client.post(URL, headers={"Authorization": f"Bearer {raw}"},
                       files={"file": (name, SAMPLE.read_bytes() if data is None else data, "application/pdf")})


def test_reads_the_sample_statement_and_charges_one_page(client):
    raw, record = key()
    r = send(client, raw)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["transaction_count"] == 7 and body["check"]["balance_matches"] is True
    assert body["opening_balance"] == "2400.00" and body["closing_balance"] == "4473.25"
    assert body["review_required"] is False
    assert body["source"] == {"type": "pdf", "filename": "statement.pdf", "ocr_used": False,
                              "pages": 1, "pages_charged": 1, "stored": False}
    assert key_usage(record["id"], 100, "invoices")["used"] == 1


def test_an_old_key_without_scopes_can_use_it(client):
    raw, _ = key(scopes=None)        # keys made before scopes existed, and every account key
    assert send(client, raw).status_code == 200


def test_a_read_only_key_cannot(client):
    raw, _ = key(scopes=["invoices:read"])
    r = send(client, raw)
    assert r.status_code == 403 and r.json()["error"]["code"] == "insufficient_scope"


def test_needs_a_key(client):
    r = client.post(URL, files={"file": ("s.pdf", SAMPLE.read_bytes(), "application/pdf")})
    assert r.status_code == 401


def test_nothing_is_stored(client):
    from app import statement_store
    raw, record = key()
    send(client, raw)
    with statement_store._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM bank_statements").fetchone()[0] == 0


def test_not_a_pdf_and_no_transactions_are_not_charged(client):
    raw, record = key()
    r = send(client, raw, b"hello", name="statement.txt")
    assert r.status_code == 415 and r.json()["error"]["code"] == "unsupported_file"
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument.new()
    doc.new_page(612, 792)
    import io
    buf = io.BytesIO()
    doc.save(buf)
    r = send(client, raw, buf.getvalue())
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_transactions", r.text
    assert key_usage(record["id"], 100, "invoices")["used"] == 0


def test_switched_off_means_not_found(client, monkeypatch):
    monkeypatch.setenv("BANK_STATEMENTS", "off")
    raw, _ = key()
    assert send(client, raw).status_code == 404


def test_listed_in_the_api_reference_under_its_own_heading(client):
    spec = client.get("/openapi.json").json()
    op = spec["paths"][URL]["post"]
    assert "RAMVORA Bank Statements" in op["tags"]
    assert any(t["name"] == "RAMVORA Bank Statements" for t in spec["tags"])


def test_docs_example_matches_what_the_endpoint_returns(client):
    raw, _ = key()
    body = send(client, raw).json()
    doc = (Path(__file__).resolve().parents[1] / "app" / "content" / "docs" / "bank-statements.md").read_text()
    example = json.loads(re.search(r"```json\n(.*?)```", doc, re.S).group(1))
    for k in ("document_type", "currency", "opening_balance", "closing_balance", "total_money_in", "total_money_out",
              "transaction_count", "flagged_count", "check", "review_required"):
        assert example[k] == body[k], k
    first = body["transactions"][0]
    for k, v in example["transactions"][0].items():
        assert first[k] == v, k
    for k in ("type", "pages", "pages_charged", "stored"):
        assert example["source"][k] == body["source"][k]


def test_docs_and_pages_show_the_endpoint(client):
    docs = client.get("/docs/bank-statements", headers={"accept": "text/html"}).text
    assert "<code>/v1/statements/extract-file</code>" in docs        # generated endpoint list
    assert "POST /v1/statements/extract-file" in client.get("/bank-statements", headers={"accept": "text/html"}).text


def test_request_logs_drop_search_words():
    import logging
    from app.main import _NoQueryStrings
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                               ("1.2.3.4:0", "GET", "/web/api/invoices?q=Acme+Supplies&limit=25", "1.1", 200), None)
    assert _NoQueryStrings().filter(record)
    assert record.getMessage() == '1.2.3.4:0 - "GET /web/api/invoices HTTP/1.1" 200'
    assert any(isinstance(f, _NoQueryStrings) for f in logging.getLogger("uvicorn.access").filters)
