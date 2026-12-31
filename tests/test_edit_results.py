"""Owner request 2026-12-02: customers can correct extracted results. The first reading is kept,
a corrected field no longer needs review, and exports use the corrected values."""
from __future__ import annotations

import csv
import io

from tests.test_web_app import env, register, upload  # noqa: F401 (fixture)


def test_customer_corrects_fields_and_the_first_reading_is_kept(env):
    c = register(env)
    doc = upload(c).json()
    before = doc["result"]["fields"]
    r = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"fields": {
        "supplier_name": "Acme Supplies Ltd", "total": "$1,108.25", "invoice_date": "2026-03-16", "currency": "usd"}})
    assert r.status_code == 200, r.text
    d = r.json()
    f = d["result"]["fields"]
    assert (f["supplier_name"], f["total"], f["invoice_date"], f["currency"]) == ("Acme Supplies Ltd", "1108.25", "2026-03-16", "USD")
    assert d["result"]["edits"]["total"]["original"] == before["total"]
    assert d["supplier_name"] == "Acme Supplies Ltd" and d["total"] == "1108.25"   # list/summary updated
    # Currency was already USD, so "usd" is not a change and is not marked as edited.
    assert set(d["edited"]) == {"invoice_date", "supplier_name", "total"}
    # Editing again keeps the very first reading.
    d2 = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"fields": {"total": "1200.00"}}).json()
    assert d2["result"]["edits"]["total"]["original"] == before["total"]


def test_correcting_a_flagged_field_clears_its_flag(env):
    c = register(env)
    doc = c.post("/web/api/invoices", files={"file": ("x.pdf", __import__("tests.test_web_app", fromlist=["pdf_bytes"]).pdf_bytes(
        ["Acme Supplies LLC", "Date: 2026-03-15", "Total Due: USD 108.25"]), "application/pdf")}).json()
    assert "invoice_number" in doc["result"]["fields_needing_review"]
    d = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"fields": {"invoice_number": "INV-1001"}}).json()
    assert "invoice_number" not in d["result"]["fields_needing_review"]
    assert d["review_count"] == len(d["result"]["fields_needing_review"])


def test_line_items_can_be_corrected(env):
    c = register(env)
    doc = upload(c).json()
    line = doc["result"]["line_items"][0]
    d = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"line_items": [
        {"line_no": line["line_no"], "description": "Extra virgin olive oil", "line_total": "90.00"}]}).json()
    edited = d["result"]["line_items"][0]
    assert edited["description"] == "Extra virgin olive oil" and edited["line_total"] == "90.00"
    assert edited["edits"]["line_total"]["original"] == line["line_total"]


def test_bad_values_and_other_accounts_are_refused(env):
    c = register(env)
    doc = upload(c).json()
    for fields in ({"total": "abc"}, {"invoice_date": "15/03/2026"}, {"currency": "DOLLARS"}, {"owner": "x"}):
        r = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"fields": fields})
        assert r.status_code == 422, fields
    assert c.post(f"/web/api/invoices/{doc['id']}/edit", json={"line_items": [{"line_no": 99, "description": "x"}]}).status_code == 422
    other = register(env, "other@corp.test")
    assert other.post(f"/web/api/invoices/{doc['id']}/edit", json={"fields": {"total": "1.00"}}).status_code == 404


def test_exports_use_corrected_values_and_list_edited_fields(env):
    c = register(env)
    doc = upload(c).json()
    c.post(f"/web/api/invoices/{doc['id']}/edit", json={"fields": {"total": "999.99"}})
    rows = list(csv.reader(io.StringIO(c.post("/web/api/invoices/export", json={"ids": [doc["id"]], "format": "csv"}).text)))
    head, row = rows[0], rows[1]
    assert row[head.index("total")] == "999.99" and "total" in row[head.index("edited_fields")]
    assert head.index("edited_fields") == 17  # folders (v8) added "folder" after it, never before


def test_an_invalid_date_is_refused_never_blanked(env):
    """Recheck 14: the browser date picker turned 2024-13-45 into '' and the date was erased.
    The edit box is now plain text, so the server sees what was typed and refuses it."""
    import os
    c = register(env)
    doc = upload(c).json()
    before = doc["result"]["fields"]["invoice_date"]
    for bad in ("2024-13-45", "2024-02-30", "banana"):
        r = c.post(f"/web/api/invoices/{doc['id']}/edit", json={"fields": {"invoice_date": bad}})
        assert r.status_code == 422 and "real date" in r.json()["error"]["message"], bad
    assert c.get(f"/web/api/invoices/{doc['id']}").json()["result"]["fields"]["invoice_date"] == before
    html = open(os.path.join(os.path.dirname(__file__), "..", "app", "static", "app.html")).read()
    assert 'type: k === "invoice_date" ? "date"' not in html   # no browser date picker in the edit form
