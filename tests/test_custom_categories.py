"""The customer's own categories (owner request 2026-12-08: "add area for customer to enter own
category and option to save it for future uses"). Made-up statements and invoices only."""
from __future__ import annotations

import csv
import io
import zipfile

import pytest

from app import custom_categories as cc
from app import invoice_store, quickbooks as qb
from app import statement_export as sx
from app.security import _connect, delete_customer_local_data
from tests import statement_samples as ss
from tests.test_web_app import env, register, upload  # noqa: F401 (fixture)


@pytest.fixture
def on(env, monkeypatch):
    monkeypatch.setenv("BANK_STATEMENTS", "on")
    return env


def read(c, sample=ss.layout_a, folder_id=""):
    data, _ = sample()
    r = c.post("/web/api/statements/read", data={"folder_id": folder_id}, files={"file": ("st.pdf", data, "application/pdf")})
    assert r.status_code == 200, r.text
    return r.json()


def add(c, name="Software subscriptions", line="27a", saved=True):
    r = c.post("/web/api/categories", json={"name": name, "schedule_c_line": line, "saved": saved})
    assert r.status_code == 200, r.text
    return r.json()


def account_id():
    with _connect() as conn:
        return conn.execute("SELECT account_id FROM custom_categories").fetchone()["account_id"]


# ----------------------------------------------------------------- adding and saving

def test_a_saved_category_is_offered_in_the_menus_from_then_on(on):
    c = register(on)
    assert c.get("/web/api/me").json()["tax_categories"]["custom"] == []
    out = add(c)
    cat = out["category"]
    assert cat["id"].startswith("u_") and len(cat["id"]) == 18
    assert cat == {"id": cat["id"], "name": "Software subscriptions", "schedule_c_line": "27a", "group": "expense",
                   "saved": True, "custom": True}
    me = c.get("/web/api/me").json()["tax_categories"]
    assert me["custom"] == [cat] and "27a" in me["custom_lines"] and "-" in me["custom_lines"]


def test_the_same_name_again_reuses_the_category_and_an_unsaved_one_stays_out_of_the_menus(on):
    c = register(on)
    first = add(c, "Loan to my brother", "-", saved=False)["category"]
    assert first["saved"] is False and first["group"] == "other"
    again = add(c, "  loan TO my   brother ", "-", saved=True)["category"]
    assert again["id"] == first["id"] and again["saved"] is True        # same one, now saved
    assert len(c.get("/web/api/me").json()["tax_categories"]["custom"]) == 1


def test_removing_hides_it_but_rows_that_use_it_keep_it(on):
    c = register(on)
    cat = add(c)["category"]
    st = read(c)
    c.post(f"/web/api/statements/{st['id']}/category", json={"row": 0, "category": cat["id"]})
    out = c.post(f"/web/api/categories/{cat['id']}/saved", json={"saved": False}).json()
    assert out["category"]["saved"] is False and out["custom"][0]["saved"] is False
    opened = c.get(f"/web/api/statements/{st['id']}").json()
    assert opened["statement"]["transactions"][0]["category"] == cat["id"]
    assert c.post("/web/api/categories/u_0000000000000000/saved", json={"saved": False}).status_code == 404


def test_bad_names_and_lines_are_refused(on):
    c = register(on)
    assert c.post("/web/api/categories", json={"name": " x ", "schedule_c_line": "27a"}).status_code == 422
    assert c.post("/web/api/categories", json={"name": "Fine name", "schedule_c_line": "99"}).status_code == 422
    long = add(c, "A" * 80)["category"]
    assert len(long["name"]) == cc.NAME_MAX


def test_categories_are_private_to_the_account_and_encrypted(on):
    c = register(on)
    cat = add(c, "Secret project costs")["category"]
    with _connect() as conn:
        raw = conn.execute("SELECT name_enc FROM custom_categories").fetchone()["name_enc"]
    assert "Secret" not in raw
    other = register(on, email="other@acme.test")
    assert other.get("/web/api/me").json()["tax_categories"]["custom"] == []
    assert other.post(f"/web/api/categories/{cat['id']}/saved", json={"saved": False}).status_code == 404
    st = read(other)
    r = other.post(f"/web/api/statements/{st['id']}/category", json={"row": 0, "category": cat["id"]})
    assert r.status_code == 422                                          # someone else's category is unknown here


def test_they_go_with_the_account(on):
    c = register(on)
    add(c)
    delete_customer_local_data(account_id())
    with _connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM custom_categories").fetchone()[0] == 0


# ----------------------------------------------------------------- bank statements

def test_statement_row_takes_the_category_spreads_to_the_payee_and_is_remembered(on):
    c = register(on)
    cat = add(c, "Corner shop supplies", "22")["category"]
    st = read(c)
    d = c.post(f"/web/api/statements/{st['id']}/category", json={"row": 0, "category": cat["id"]}).json()
    row = d["statement"]["transactions"][0]
    assert row["category"] == cat["id"] and row["category_status"] == "customer_set"
    later = read(c)                                                      # the same payee next month
    assert later["transactions"][0]["category"] == cat["id"]
    assert later["transactions"][0]["category_status"] == "remembered"


def test_corrections_keep_the_customer_category(on):
    c = register(on)
    cat = add(c)["category"]
    st = read(c)
    rows = [{k: t.get(k) for k in ("date", "description", "money_out", "money_in", "balance", "category", "category_status")} for t in st["transactions"]]
    rows[2].update(category=cat["id"], category_status="customer_set")      # what the page sends
    saved = c.post(f"/web/api/statements/{st['id']}/rows", json={"rows": rows}).json()
    assert saved["statement"]["transactions"][2]["category"] == cat["id"]


def test_spreadsheet_and_quickbooks_desktop_use_the_customer_category():
    own = {"u_aaaaaaaaaaaaaaaa": {"id": "u_aaaaaaaaaaaaaaaa", "name": "Software subscriptions", "schedule_c_line": "27a", "group": "expense"},
           "u_bbbbbbbbbbbbbbbb": {"id": "u_bbbbbbbbbbbbbbbb", "name": "Loan to my brother", "schedule_c_line": "-", "group": "other"},
           "u_cccccccccccccccc": {"id": "u_cccccccccccccccc", "name": "Stock for resale", "schedule_c_line": "Part III (36)", "group": "expense"}}
    rows = [{"date": "2026-11-02", "description": "ADOBE", "money_out": "54.99", "category": "u_aaaaaaaaaaaaaaaa"},
            {"date": "2026-11-03", "description": "ZELLE TO BROTHER", "money_out": "200.00", "category": "u_bbbbbbbbbbbbbbbb"},
            {"date": "2026-11-04", "description": "WHOLESALE", "money_out": "300.00", "category": "u_cccccccccccccccc"}]
    sheet, *_ = sx.build(rows, "excel", "mdy", custom=own)
    lines = list(csv.reader(io.StringIO(sheet.lstrip("﻿"))))
    assert lines[1][-2:] == ["Software subscriptions", "27a"]
    assert lines[2][-2:] == ["Loan to my brother", ""]                 # not on Schedule C, like the built-in ones
    text, *_ = sx.build(rows, "desktop", "mdy", use_categories=True, custom=own)
    assert "ACCNT\tSoftware subscriptions\tEXP" in text and "ACCNT\tStock for resale\tCOGS" in text
    assert "SPL\tCHECK\t11/02/2026\tSoftware subscriptions\t\t54.99" in text
    assert "SPL\tCHECK\t11/03/2026\tUncategorized Expense\t\t200.00" in text     # not an expense keeps the default
    assert "u_aaaa" not in sheet + text                                          # never the raw id


def test_folder_export_names_the_customer_category(on):
    c = register(on)
    f = c.post("/web/api/folders", json={"name": "Client A"}).json()
    cat = add(c, "Corner shop supplies", "22")["category"]
    st = read(c, folder_id=f["id"])
    c.post(f"/web/api/statements/{st['id']}/category", json={"row": 0, "category": cat["id"]})
    r = c.post("/web/api/statements/export-folder", json={"folder": f["id"], "target": "excel"})
    combined = zipfile.ZipFile(io.BytesIO(r.content)).read("all-statements-spreadsheet.csv").decode("utf-8-sig")
    assert "Corner shop supplies,22" in combined
    r = c.post("/web/api/statements/export", json={"rows": [{"date": "2026-11-02", "description": "X", "money_out": "5.00",
                                                             "category": cat["id"]}], "target": "excel"})
    assert "Corner shop supplies" in r.text


# ----------------------------------------------------------------- invoices

def test_invoice_takes_the_customer_category_and_the_csv_names_it(on):
    c = register(on)
    cat = add(c, "Client gifts", "27a")["category"]
    doc = upload(c).json()
    r = c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": cat["id"]})
    assert r.status_code == 200, r.text
    tc = r.json()["result"]["tax_category"]
    assert tc["category"] == cat["id"] and tc["name"] == "Client gifts" and tc["schedule_c_line"] == "27a" and tc["custom"] is True
    assert r.json()["remembered_for_supplier"] is True
    again = upload(c).json()                                              # the same supplier next time
    assert again["result"]["tax_category"]["category"] == cat["id"]
    assert again["result"]["tax_category"]["name"] == "Client gifts"
    csv_text = c.get(f"/web/api/invoices/{doc['id']}/download", params={"format": "csv"}).text
    assert "Client gifts" in csv_text and cat["id"] not in csv_text


def test_one_invoice_line_can_take_a_customer_category(on):
    c = register(on)
    cat = add(c, "Client gifts")["category"]
    doc = upload(c).json()
    items = doc["result"].get("line_items") or []
    if not items:
        pytest.skip("sample invoice has no line items")
    r = c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": cat["id"], "line_no": items[0]["line_no"]})
    assert r.status_code == 200
    line = r.json()["result"]["line_items"][0]["tax_category"]
    assert line["category"] == cat["id"] and line["name"] == "Client gifts"


def test_quickbooks_books_an_invoice_to_the_customer_category_account():
    d = {"id": "d1", "status": "done", "filename": "d1.pdf", "document_type": "invoice", "needs_review": [],
         "result": {"fields": {"supplier_name": "Adobe", "invoice_number": "1", "invoice_date": "2026-03-31", "currency": "USD", "total": "54.99"},
                    "tax_category": {"category": "u_aaaaaaaaaaaaaaaa", "name": "Software subscriptions", "schedule_c_line": "27a",
                                     "status": "customer_set", "custom": True}}}
    text, _, plan = qb.build([d], "desktop", "bills")
    assert len(plan.entries) == 1
    assert "ACCNT\tSoftware subscriptions\tEXP" in text and "u_aaaa" not in text
    assert qb.summary([d])["categories"][0]["default_account"] == "Software subscriptions"


def test_the_built_in_categories_still_work_as_before(on):
    c = register(on)
    doc = upload(c).json()
    r = c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "office_expense"})
    assert r.status_code == 200 and r.json()["result"]["tax_category"]["category"] == "office_expense"
    assert "custom" not in r.json()["result"]["tax_category"]
    assert c.post(f"/web/api/invoices/{doc['id']}/category", json={"category": "u_nothere00000000"}).status_code == 422


# ----------------------------------------------------------------- website

def test_website_offers_add_your_own_category_with_save_for_future_use():
    html = open("app/static/app.html", encoding="utf-8").read()
    for needle in ('"+ Add your own category…"', 'h("h2", {}, "Add your own category")', '"Save it for future use (show it in my category menus)"',
                   'h("optgroup", {label: "Your categories"}', 'h("h2", {}, "Your categories")', '"/web/api/categories"',
                   '`/web/api/categories/${c.id}/saved`', "...stCatOptions(r.category)", "...catOptions(current)"):
        assert needle in html, needle
