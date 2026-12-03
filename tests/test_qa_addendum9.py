"""QA addendum 9 (owner request): one PDF holding several invoices.

Before this change POST /v1/extract-file returned only the first invoice and dropped the
others without saying so. Every test here failed on cab8f1e (one result, no
multiple_invoices_detected, no invoices list). The benchmark files the reviewer used
(hard-multiple-invoices-2/3) are checked by the acceptance run in the report; the PDFs below
are built here with the same structure so the suite runs anywhere.
"""
from __future__ import annotations

import io
import os

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from reportlab.pdfgen import canvas

from app import invoice_store
from app.bundles import split_pages
from app.extraction import extract_invoice_fields
from tests.test_web_app import env, register  # noqa: F401 (fixture)


def invoice(supplier, number, date, sub, tax, total, cur="ZAR", extra=()):
    return [supplier, "12 Main Road, Pretoria", "TAX INVOICE", f"Invoice No: {number}", f"Date: {date}",
            "Description   Qty   Amount", "Brake pads   2   " + sub, *extra,
            f"Subtotal   {cur} {sub}", f"VAT 15%   {cur} {tax}", f"TOTAL   {cur} {total}"]


A = invoice("Klipspruit Industrial Supply CC", "IN0096554", "12 June 2025", "27,650.77", "4,147.62", "31,798.39")
B = invoice("Klipspruit Tyre & Parts (Pty) Ltd", "023634", "22 January 2025", "13,917.20", "2,087.58", "16,004.78")
C = invoice("Kransberg Office Supplies (Pty) Ltd", "021995", "20 April 2025", "14,978.11", "2,246.72", "17,224.83")


def pdf(*pages):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for lines in pages:
        for i, line in enumerate(lines):
            c.drawString(50, 780 - 18 * i, line)
        c.showPage()
    c.save()
    return buf.getvalue()


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "a9.db"))
    import app.main as main
    from app.security import create_api_key
    with TestClient(main.app) as c:
        key, meta = create_api_key("a9", 500)
        yield main, c, {"Authorization": f"Bearer {key}"}, meta["id"]


def send(c, headers, data, name="bundle.pdf"):
    return c.post("/v1/extract-file", headers=headers, files={"file": (name, data, "application/pdf")})


def used(key_id):
    from app.security import key_usage
    return key_usage(key_id, 500)["used"]


def test_two_invoices_in_one_pdf_are_both_returned(api):
    _, c, h, key_id = api
    r = send(c, h, pdf(A, B))
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["multiple_invoices_detected"] is True and j["invoice_count"] == 2 and j["review_required"] is True
    first, second = j["invoices"]
    assert (first["page_start"], first["page_end"], second["page_start"], second["page_end"]) == (1, 1, 2, 2)
    assert (first["fields"]["invoice_number"], first["fields"]["total"]) == ("IN0096554", "31798.39")
    assert (second["fields"]["invoice_number"], second["fields"]["total"]) == ("023634", "16004.78")
    assert second["fields"]["supplier_name"] == "Klipspruit Tyre & Parts (Pty) Ltd"
    # Existing integrations keep working: the top-level fields are the first invoice's.
    assert j["fields"]["invoice_number"] == "IN0096554"
    assert any("contains 2 invoices" in w for w in j["warnings"])
    # Billed once per page, not per invoice and not twice.
    assert j["source"]["pages"] == 2 and j["source"]["pages_charged"] == 2 and used(key_id) == 2


def test_three_invoices_one_per_page(api):
    _, c, h, _ = api
    j = send(c, h, pdf(A, B, C)).json()
    assert [i["fields"]["invoice_number"] for i in j["invoices"]] == ["IN0096554", "023634", "021995"]
    assert [i["page_start"] for i in j["invoices"]] == [1, 2, 3]


def test_bundle_results_match_each_invoice_uploaded_alone(api):
    _, c, h, _ = api
    alone = [send(c, h, pdf(p), "one.pdf").json()["fields"] for p in (A, B, C)]
    together = [i["fields"] for i in send(c, h, pdf(A, B, C)).json()["invoices"]]
    assert together == alone


def test_a_multipage_invoice_is_not_split():
    first = ["Wolds Engineering Supplies plc", "INVOICE", "Invoice #: IN0012893", "Date: 09/11/2025",
             "Code Description Qty Price Total", "SAF750 Safety boots 8 304.90 2,439.20", "Continued on next page", "Page 1 of 3"]
    middle = ["Wolds Engineering Supplies plc   INVOICE IN0012893 (continued)", "RAT364 Ratchet straps 3 177.71 533.13",
              "Page 2 of 3"]
    last = ["Wolds Engineering Supplies plc   INVOICE IN0012893 (continued)", "TRU210 Truck tyre 5 1,918.17 9,590.85",
            "Subtotal £12,563.18", "VAT 20% £2,512.64", "TOTAL £15,075.82", "Page 3 of 3"]
    split = split_pages(["\n".join(p) for p in (first, middle, last)], extract_invoice_fields)
    assert split.ranges == [(1, 3)] and not split.multiple
    # The same invoice number repeated in a full header on each page is still one invoice.
    again = invoice("Acme Supplies LLC", "INV-9", "2026-03-15", "10.00", "1.50", "11.50")
    no_total = again[:6]
    assert split_pages(["\n".join(no_total), "\n".join(again)], extract_invoice_fields).ranges == [(1, 2)]


def test_conflicting_signals_are_flagged_not_guessed(api):
    _, c, h, _ = api
    one = invoice("Acme Supplies LLC", "INV-77", "2026-03-15", "100.00", "15.00", "115.00")
    two = invoice("Acme Supplies LLC", "INV-77", "2026-03-15", "200.00", "30.00", "230.00")
    j = send(c, h, pdf(one, two)).json()
    assert j["multiple_invoices_detected"] is True and j["invoice_split"] == "uncertain"
    assert j["review_required"] is True and "invoices" not in j
    assert any("may contain more than one invoice" in w for w in j["warnings"])


def test_single_invoice_response_is_unchanged(api):
    _, c, h, _ = api
    j = send(c, h, pdf(A), "one.pdf").json()
    for key in ("multiple_invoices_detected", "invoices", "invoice_count", "invoice_split"):
        assert key not in j


def test_twenty_page_bundle_and_page_limit(api):
    main, c, h, _ = api
    pages = [invoice(f"Supplier {n} Ltd", f"INV-{1000 + n}", "2026-03-15", "10.00", "1.50", "11.50", "USD")
             for n in range(main.MAX_PDF_PAGES)]
    j = send(c, h, pdf(*pages)).json()
    assert j["invoice_count"] == main.MAX_PDF_PAGES
    assert [i["fields"]["invoice_number"] for i in j["invoices"]] == [f"INV-{1000 + n}" for n in range(main.MAX_PDF_PAGES)]
    too_many = send(c, h, pdf(*(pages + [pages[0]])))
    assert too_many.status_code == 413


def blank_scan_pdf(n):
    buf = io.BytesIO()
    imgs = [Image.new("RGB", (850, 1100), "white") for _ in range(n)]
    imgs[0].save(buf, "PDF", save_all=True, append_images=imgs[1:])
    return buf.getvalue()


def test_unreadable_invoice_in_a_scanned_bundle_is_named_and_not_billed(api, monkeypatch):
    main, c, h, key_id = api
    readings = iter(["~~ ;; ::: smudge ,,", "\n".join(B)])
    monkeypatch.setattr(main, "_ocr_image", lambda image: next(readings))
    monkeypatch.setattr(main, "_require_tesseract", lambda: None)
    j = send(c, h, blank_scan_pdf(2), "scan.pdf").json()
    assert j["invoice_count"] == 2
    bad, good = j["invoices"]
    assert bad["status"] == "unreadable" and "page 1" in bad["error"] and "fields" not in bad
    assert good["status"] == "ok" and good["fields"]["invoice_number"] == "023634"
    assert j["fields"]["invoice_number"] == "023634"  # top level = first readable invoice
    assert j["source"]["pages_charged"] == 1 and used(key_id) == 1


# ------------------------------------------------------------------ website

def test_website_saves_one_row_per_invoice_sharing_one_original(env):
    c = register(env)
    r = c.post("/web/api/invoices", files={"file": ("stack.pdf", pdf(A, B, C), "application/pdf")})
    assert r.status_code == 200, r.text
    doc = r.json()
    assert [b["invoice_number"] for b in doc["bundle"]] == ["IN0096554", "023634", "021995"]
    listing = c.get("/web/api/invoices").json()
    assert listing["total"] == 3
    rows = sorted(listing["items"], key=lambda d: d["page_start"])
    assert [(d["page_start"], d["page_end"], d["file_pages"], d["bundle_index"], d["bundle_count"]) for d in rows] == \
        [(1, 1, 3, 1, 3), (2, 2, 3, 2, 3), (3, 3, 3, 3, 3)]
    assert [d["total"] for d in rows] == ["31798.39", "16004.78", "17224.83"]
    # One stored file, reachable from every row.
    assert len(os.listdir(invoice_store.originals_dir())) == 1
    for d in rows:
        assert d["original"]["type"] == "application/pdf"
        assert c.get(f"/web/api/invoices/{d['id']}/original").status_code == 200
        assert c.get(f"/web/api/invoices/{d['id']}/preview?page={d['page_start']}").status_code == 200
    # Usage: 3 pages, once.
    assert c.get("/web/api/me").json()["usage"]["used"] == 3
    # Deleting one invoice keeps the file for the others; deleting the last removes it.
    c.post("/web/api/invoices/delete", json={"ids": [rows[0]["id"]]})
    assert len(os.listdir(invoice_store.originals_dir())) == 1
    assert c.get(f"/web/api/invoices/{rows[1]['id']}/original").status_code == 200
    c.post("/web/api/invoices/delete", json={"ids": [rows[1]["id"], rows[2]["id"]]})
    assert os.listdir(invoice_store.originals_dir()) == []


def test_invoice_followed_by_a_statement_or_credit_note_is_not_dropped():
    statement = ["Klipspruit Industrial Supply CC", "STATEMENT OF ACCOUNT", "Date: 30 June 2025",
                 "Invoice IN0096554   12 June 2025   31,798.39", "Invoice IN0096601   20 June 2025   1,200.00",
                 "Amount due   ZAR 32,998.39"]
    credit = ["Klipspruit Industrial Supply CC", "CREDIT NOTE", "Credit Note No: CN0001", "Date: 14 June 2025",
              "Returned gloves   939.96", "Total   ZAR 939.96"]
    texts = ["\n".join(p) for p in (A, statement)]
    assert split_pages(texts, extract_invoice_fields).ranges == [(1, 1), (2, 2)]
    texts = ["\n".join(p) for p in (A, credit)]
    assert split_pages(texts, extract_invoice_fields).ranges == [(1, 1), (2, 2)]
    # A two-page statement stays one document even though it lists many invoice numbers.
    page2 = ["STATEMENT OF ACCOUNT (continued)", "Invoice IN0096700   25 June 2025   500.00"]
    assert split_pages(["\n".join(statement), "\n".join(page2)], extract_invoice_fields).ranges == [(1, 2)]


def test_allowance_reset_date_is_the_utc_calendar_day():
    """Recheck 9 note: a free plan resets at 2027-01-01T00:00Z; viewers in US time zones saw
    "Dec 31". Checked in a browser set to America/Los_Angeles: Dec 31 before, Jan 1 after."""
    html = open(os.path.join(os.path.dirname(__file__), "..", "app", "static", "app.html")).read()
    assert 'const resetDay = iso' in html and 'timeZone: "UTC"' in html
    assert "day(u.resets_at)" not in html.replace("resetDay(u.resets_at)", "")
    assert "day(ME.usage.resets_at)" not in html.replace("resetDay(ME.usage.resets_at)", "")


def test_a_statement_is_labelled_statement_not_invoice():
    """Recheck 10 note: hard-statement-za/na were labelled document_type "invoice"."""
    statement = ("Vaalrand Tyre & Parts CC\n165 Voortrekker Road\nSTATEMENT\nDate:   23 April 2025   Account No:   ACC1534\n"
                 "Date   Type   Reference   Amount\n02 Apr 2025   Invoice   IN0012   1,200.00\n"
                 "09 Apr 2025   Invoice   IN0019   3,400.00\nBalance due   ZAR 4,600.00\n"
                 "Please remit the balance due. This statement is not a tax invoice.")
    r = extract_invoice_fields(statement)
    assert r["extraction_metadata"]["document_type"] == "statement"
    assert any("statement of account" in w for w in r["warnings"])
    # Recheck 11: a statement has no invoice number; that alone must not send it for review.
    assert r["fields"]["invoice_number"] is None and r["review_required"] is False
    assert not any("Invoice number was not confidently identified" in w for w in r["warnings"])
    # An invoice is still an invoice, even when it mentions a statement.
    inv = "\n".join(A + ["Your monthly statement will follow."])
    assert extract_invoice_fields(inv)["extraction_metadata"]["document_type"] == "invoice"
    # Two different statements in one file are two documents; a statement's second page is not.
    other = statement.replace("Vaalrand Tyre & Parts CC", "Brandkop Packaging (Pty) Ltd")
    assert split_pages([statement, other], extract_invoice_fields).ranges == [(1, 1), (2, 2)]
