"""Suggested US tax categories (IRS Schedule C lines), owner-approved plan of 2026-12-02.

Rules only; suggestions, never advice. Every test here failed before the feature existed
(no app.categories module, no tax_category in results, no category endpoint or columns)."""
from __future__ import annotations

import csv
import io
import sqlite3

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from app.categories import BY_ID, DISCLAIMER, catalogue, suggest
from tests.test_web_app import env, register  # noqa: F401 (fixture)


def res(supplier, *lines):
    return {"fields": {"supplier_name": supplier},
            "line_items": [{"line_no": i + 1, "description": d, "line_total": t} for i, (d, t) in enumerate(lines)]}


def test_the_approved_list():
    ids = [c["id"] for c in catalogue()]
    assert len(ids) == 19 and ids[-1] == "uncategorised"
    lines = {c["id"]: c["schedule_c_line"] for c in catalogue()}
    assert (lines["advertising"], lines["car_truck"], lines["office_expense"], lines["meals"], lines["utilities"]) == \
        ("8", "9", "18", "24b", "25")
    assert lines["rent_equipment"] == "20a" and lines["rent_property"] == "20b" and lines["software_subscriptions"] == "27b"  # recheck 13: 27a is the energy-efficient buildings deduction


@pytest.mark.parametrize("supplier,lines,want,status", [
    ("Shell Oil Co", [("Unleaded fuel 12.4 gal", "48.10")], "car_truck", "suggested"),
    ("Staples Inc", [("Copy paper, letter, case", "42.00"), ("Toner cartridge", "88.00")], "office_expense", "suggested"),
    ("Hilton Garden Inn", [("Room, 2 nights", "318.00")], "travel", "suggested"),
    ("Comcast Business", [("Internet service, monthly", "129.00")], "utilities", "suggested"),
    ("Acme Co", [("Business license renewal", "150.00")], "taxes_licenses", "suggested"),
    ("Acme Co", [("Software license, 5 seats", "250.00")], "software_subscriptions", "suggested"),
    ("Acme Co", [("Natural gas service", "80.00")], "utilities", "suggested"),
    ("Acme Co", [("Laser printer, color", "399.00")], "equipment", "suggested"),
    ("Acme Co", [("Printer paper 10 reams", "39.00")], "office_expense", "suggested"),
    ("Acme Co", [("Monthly security monitoring", "60.00")], None, None),
])
def test_rules(supplier, lines, want, status):
    block = suggest(res(supplier, *lines))
    if want is None:
        assert block["category"] != "equipment"   # "monitoring" is not a computer monitor
        return
    assert (block["category"], block["status"]) == (want, status)
    assert block["disclaimer"] == DISCLAIMER


def test_mixed_lines_ask_to_check_and_lines_keep_their_own_category():
    r = res("Acme Supplies LLC", ("Truck tyre 315/80R22.5", "300.00"), ("Nitrile gloves, box", "250.00"),
            ("Copy paper A4", "200.00"))
    block = suggest(r)
    assert block["status"] == "check"
    assert [i["tax_category"]["category"] for i in r["line_items"]] == ["car_truck", "supplies", "office_expense"]


def test_nothing_recognisable_is_uncategorised_never_guessed():
    r = res("Zeta Holdings", ("Item 4471-B", "90.00"))
    block = suggest(r)
    assert (block["category"], block["status"]) == ("uncategorised", "uncategorised")
    assert r["line_items"][0]["tax_category"]["status"] == "from_invoice"


def test_meals_and_equipment_carry_their_notes():
    assert "50%" in suggest(res("Chipotle Mexican Grill", ("Lunch catering", "120.00")))["note"]
    assert "depreciat" in suggest(res("Dell Technologies", ("Laptop 14in", "1200.00")))["note"]


# ------------------------------------------------------------------ API

def pdf(lines):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i, line in enumerate(lines):
        c.drawString(50, 780 - 18 * i, line)
    c.save()
    return buf.getvalue()


FUEL = ["Shell Oil Co", "100 Main St, Austin TX", "INVOICE", "Invoice No: S-1001", "Date: 2026-03-15",
        "Description   Qty   Amount", "Unleaded fuel   12   48.10", "Total   USD 48.10"]


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "tc.db"))
    monkeypatch.setenv("RESULTS_ENCRYPTION_KEY", "x" * 40)
    import app.main as main
    from app.security import create_api_key
    with TestClient(main.app) as c:
        key, _ = create_api_key("tc", 500)
        yield c, {"Authorization": f"Bearer {key}"}


def test_api_returns_the_suggestion(api):
    c, h = api
    j = c.post("/v1/extract-file", headers=h, files={"file": ("f.pdf", pdf(FUEL), "application/pdf")}).json()
    tc = j["tax_category"]
    assert (tc["category"], tc["schedule_c_line"], tc["status"]) == ("car_truck", "9", "suggested")
    assert tc["disclaimer"] == DISCLAIMER and "Shell" in tc["reason"] or "shell" in tc["reason"].lower()
    t = c.post("/v1/extract-text", headers=h, json={"text": "\n".join(FUEL)}).json()
    assert t["tax_category"]["category"] == "car_truck"
    ci = c.post("/v1/commercial-invoice/extract-text", headers=h, json={"text": "\n".join(FUEL)}).json()
    assert all("tax_category" in item for item in ci["line_items"])


# ------------------------------------------------------------------ website

def upload(c, lines, name="inv.pdf"):
    r = c.post("/web/api/invoices", files={"file": (name, pdf(lines), "application/pdf")})
    assert r.status_code == 200, r.text
    return r.json()


ODD = ["Zeta Holdings", "1 Elm St, Dallas TX", "INVOICE", "Invoice No: Z-1", "Date: 2026-03-15",
       "Description   Qty   Amount", "Item 4471-B   1   90.00", "Total   USD 90.00"]


def test_customer_change_is_saved_and_remembered_for_that_supplier(env):
    c = register(env)
    doc = upload(c, ODD)
    assert doc["result"]["tax_category"]["category"] == "uncategorised"
    out = c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "supplies"}).json()
    assert out["result"]["tax_category"]["status"] == "customer_set" and out["tax_category"] == "supplies"
    assert out["remembered_for_supplier"] is True
    # The next invoice from the same supplier (spelled a little differently) uses the choice.
    nxt = upload(c, [ODD[0].upper() + " LLC"] + ODD[1:3] + ["Invoice No: Z-2"] + ODD[4:])
    assert (nxt["result"]["tax_category"]["category"], nxt["result"]["tax_category"]["status"]) == ("supplies", "remembered")
    # Another customer is not affected.
    other = register(env, "other@corp.test")
    assert upload(other, ODD)["result"]["tax_category"]["category"] == "uncategorised"
    # Only a keyed hash of the supplier is stored, never the name.
    import os
    with sqlite3.connect(os.environ["DATABASE_PATH"]) as conn:
        rows = conn.execute("SELECT supplier_key, category_id FROM supplier_categories").fetchall()
    assert rows and all("zeta" not in k.lower() for k, _ in rows)


def test_line_category_can_be_changed_and_bad_input_is_refused(env):
    c = register(env)
    doc = upload(c, FUEL)
    out = c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "repairs_maintenance", "line_no": 1}).json()
    assert out["result"]["line_items"][0]["tax_category"] == {"category": "repairs_maintenance", "schedule_c_line": "21",
                                                              "status": "customer_set"}
    # One line only: setting it sets every line, so the invoice follows and shows as set by the customer
    # (owner request 2026-12-22; before, the invoice kept its own category).
    assert (out["result"]["tax_category"]["category"], out["result"]["tax_category"]["status"]) == ("repairs_maintenance", "customer_set")
    assert c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "yachts"}).status_code == 422
    assert c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "meals", "line_no": 99}).status_code == 422
    other = register(env, "other@corp.test")
    assert other.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "meals"}).status_code == 404


def test_exports_add_category_columns_at_the_end(env):
    c = register(env)
    doc = upload(c, FUEL)
    r = c.post("/web/api/invoices/export", json={"ids": [doc["id"]], "format": "csv"})
    rows = list(csv.reader(io.StringIO(r.text)))
    head = rows[0]
    assert head[:13] == ["filename", "supplier_name", "invoice_number", "invoice_date", "currency", "subtotal", "tax",
                         "total", "needs_review", "document_type", "processed_at", "delete_after", "id"]
    assert head[13:17] == ["tax_category", "schedule_c_line", "tax_category_status", "tax_category_note"]
    assert rows[1][13:16] == [BY_ID["car_truck"].name, "9", "suggested"] and "not tax advice" in rows[1][16]
    items = list(csv.reader(io.StringIO(
        c.post("/web/api/invoices/export", json={"ids": [doc["id"]], "format": "items_csv"}).text)))
    assert items[0][12:15] == ["tax_category", "schedule_c_line", "tax_category_status"]
    me = c.get("/web/api/me").json()
    assert len(me["tax_categories"]["items"]) == 19 and me["tax_categories"]["disclaimer"] == DISCLAIMER


def test_deleting_the_account_removes_its_supplier_memory(env):
    import os
    c = register(env)
    doc = upload(c, ODD)
    c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "supplies"})
    from tests.test_web_app import PASSWORD
    assert c.post("/web/api/account/delete", json={"password": PASSWORD, "confirm": "DELETE"}).status_code == 200
    with sqlite3.connect(os.environ["DATABASE_PATH"]) as conn:
        assert conn.execute("SELECT COUNT(*) FROM supplier_categories").fetchone()[0] == 0


def test_a_statement_gets_no_expense_category():
    """Recheck 12: hard-statement-za was suggested 'Car & truck' (word 'Tyre')."""
    r = res("Vaalrand Tyre & Parts CC", ("Invoice TI096007", "6810.75"))
    r["extraction_metadata"] = {"document_type": "statement"}
    block = suggest(r, remembered="car_truck")
    assert (block["category"], block["status"]) == ("uncategorised", "not_applicable")
    assert "statement of account" in block["reason"]
    assert r["line_items"][0]["tax_category"]["status"] == "not_applicable"


def test_software_says_it_belongs_under_other_expenses():
    assert "Other expenses (line 27b)" in suggest(res("Adobe Inc", ("Creative Cloud subscription", "659.88")))["note"]


# ----------------------------------------------------------------- all at once (owner request 2026-12-12:
# "there needs to be an option where i can change all tax categories at once")

def _two_line_invoice(c, name="a.pdf"):
    from tests.test_web_app import upload
    d = upload(c, name=name).json()
    assert len(d["result"]["line_items"]) >= 2
    return d


def test_many_invoices_and_all_their_lines_at_once(env):
    c = register(env)
    a, b = _two_line_invoice(c), _two_line_invoice(c, "b.pdf")
    # One line was set by hand before: "all at once" changes it too.
    c.post(f"/web/api/invoices/{a['id']}/category", json={"category": "advertising", "line_no": 1})
    r = c.post("/web/api/invoices/category", json={"ids": [a["id"], b["id"]], "category": "repairs_maintenance"})
    assert r.status_code == 200, r.text and r.json() == {"changed": 2, "skipped": 0}
    for d in (a, b):
        res = c.get(f"/web/api/invoices/{d['id']}").json()["result"]
        assert res["tax_category"]["category"] == "repairs_maintenance" and res["tax_category"]["status"] == "customer_set"
        assert {i["tax_category"]["category"] for i in res["line_items"]} == {"repairs_maintenance"}
    rows = c.get("/web/api/invoices").json()["items"]
    assert {r["tax_category"] for r in rows} == {"repairs_maintenance"}
    # Unknown categories and other accounts' invoices are refused.
    assert c.post("/web/api/invoices/category", json={"ids": [a["id"]], "category": "nope"}).status_code == 422
    other = register(env, "other@corp.test")
    assert other.post("/web/api/invoices/category", json={"ids": [a["id"]], "category": "advertising"}).status_code == 404
    assert c.get(f"/web/api/invoices/{a['id']}").json()["result"]["tax_category"]["category"] == "repairs_maintenance"


def test_apply_to_all_lines_on_one_invoice(env):
    c = register(env)
    d = _two_line_invoice(c)
    c.post(f"/web/api/invoices/{d['id']}/category", json={"category": "advertising", "line_no": 1})
    # Without all_lines the hand-set line keeps its own category (as before) ...
    res = c.post(f"/web/api/invoices/{d['id']}/category", json={"category": "supplies"}).json()["result"]
    assert res["line_items"][0]["tax_category"]["category"] == "advertising"
    # ... with it, every line takes the invoice's category.
    res = c.post(f"/web/api/invoices/{d['id']}/category", json={"category": "supplies", "all_lines": True}).json()["result"]
    assert {i["tax_category"]["category"] for i in res["line_items"]} == {"supplies"}


def test_changing_the_invoice_category_leaves_the_lines_alone(env):
    # Owner report 2026-12-14: "when i change the category ... it changes all the fields without me
    # clicking on the button apply to all lines". Lines that still had the invoice's first suggestion
    # used to follow every change of the invoice's category.
    c = register(env)
    d = _two_line_invoice(c)
    before = [i["tax_category"] for i in c.get(f"/web/api/invoices/{d['id']}").json()["result"]["line_items"]]
    res = c.post(f"/web/api/invoices/{d['id']}/category", json={"category": "advertising"}).json()["result"]
    assert res["tax_category"]["category"] == "advertising"
    assert [i["tax_category"] for i in res["line_items"]] == before          # no line changed
    res = c.post(f"/web/api/invoices/{d['id']}/category", json={"category": "advertising", "all_lines": True}).json()["result"]
    assert {i["tax_category"]["category"] for i in res["line_items"]} == {"advertising"}   # only on request

def test_the_pages_offer_it():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert '"Set tax category…"' in html and '"/web/api/invoices/category"' in html and '"Apply to all lines")' in html
