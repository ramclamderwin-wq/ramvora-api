"""Invoices the customer SENT to their own customers (owner request 2026-12-11: "these are invoices
outgoing"; choice made on the upload page, "Choice when uploading").

Left on "Bills I received" (the default), every result, export and download is exactly as before.
"Invoices I sent": the customer's name is read from Bill To, the invoice counts as sales income
(not an expense), QuickBooks downloads of bills leave it out, and it downloads as a QuickBooks
sales invoice instead. The choice can be changed on one invoice later. Made-up invoices only.
"""
from __future__ import annotations

import csv
import io
import sqlite3
from pathlib import Path

import pytest

from app import invoice_store, jobs, quickbooks as qb, sales
from tests.test_background_jobs import big, ocr, storage_key  # noqa: F401 (fixtures)
from tests.test_quickbooks import doc, iif_rows, transactions
from tests.test_web_app import env, pdf_bytes, register, upload  # noqa: F401 (fixture)

SENT = ["Riverbend Repair Shop", "Tel: 555-0100", "Invoice No: 7012", "Date: 2026-11-10",
        "Bill To:", "Harbor View Bakery", "12 Coastal Road", "Qty Description Unit Price Amount",
        "2 Brake pads 50.00 100.00", "1 Labour 40.00 40.00", "Subtotal: 140.00", "Sales Tax: 17.50",
        "Total Due: USD 157.50"]


def send(c, lines=SENT, direction="sent", name="sent.pdf"):
    r = c.post("/web/api/invoices", files={"file": (name, pdf_bytes(lines), "application/pdf")}, data={"direction": direction})
    assert r.status_code == 200, r.text
    return r.json()


# ----------------------------------------------------------------- the rules

def test_the_choice_values():
    assert sales.valid("") is None and sales.valid(None) is None and sales.valid("received") is None
    assert sales.valid("sent") == "sent" and sales.valid(" Sales ") == "sent"
    with pytest.raises(ValueError):
        sales.valid("maybe")


@pytest.mark.parametrize("text,want,how", [
    ("Riverbend Repair Shop\nBill To:\nHarbor View Bakery\n12 Coastal Road\nTotal 10.00", "Harbor View Bakery", "label"),
    ("Riverbend Repair Shop\nSold To: Northgate Hauling LLC\nTotal 10.00", "Northgate Hauling LLC", "label"),
    # Scan where the "Bill To" label was lost: the first name after the letterhead's contact lines.
    ("Riverbend Repair Shop\nTel: 555-0100 Tin# 000123456\nMarcus Delgado\nCoastal Road, Seaside Village\n"
     "11/10/2026 7012\nBrakes 100.00", "Marcus Delgado", "position"),
])
def test_the_customer_is_read_from_bill_to(text, want, how):
    assert sales.customer_name(text, "Riverbend Repair Shop") == (want, how)


def test_the_seller_is_never_the_customer():
    name, _ = sales.customer_name("Riverbend Repair Shop\nBill To:\nRiverbend Repair Shop\nTotal 1.00", "Riverbend Repair Shop")
    assert name is None


def test_marking_and_unmarking_a_result():
    r = {"fields": {"supplier_name": "Riverbend Repair Shop"}, "bill_to": {"name": "Marcus Delgado", "found_by": "position"},
         "tax_category": {"category": "repairs", "status": "suggested"}, "fields_needing_review": [],
         "line_items": [{"line_no": 1, "tax_category": {"category": "repairs"}}]}
    sales.apply(r, "sent")
    assert r["direction"] == "sent" and r["fields"]["customer_name"] == "Marcus Delgado"
    assert r["tax_category"]["category"] == "sales_income" and r["line_items"][0]["tax_category"]["category"] == "sales_income"
    assert "customer_name" in r["fields_needing_review"]          # found by position, not by a label: check it
    sales.unapply(r)
    assert "direction" not in r and (r.get("tax_category") or {}).get("category") != "sales_income"
    assert "customer_name" not in r["fields_needing_review"]


def test_no_choice_changes_nothing():
    r = {"fields": {"total": "1.00"}}
    assert sales.apply(dict(r), None) == r


# ----------------------------------------------------------------- website

def test_upload_without_a_choice_is_exactly_as_before(env):
    c = register(env)
    plain = upload(c, lines=SENT, name="sent.pdf").json()
    empty = send(c, direction="")
    assert plain["result"] == empty["result"] and "direction" not in plain["result"]
    assert plain["result"]["tax_category"]["category"] != "sales_income"
    rows = c.get("/web/api/invoices").json()["items"]
    assert all(r["direction"] == "received" for r in rows)


def test_an_invoice_i_sent_shows_the_customer_and_counts_as_income(env):
    c = register(env)
    d = send(c)
    r = d["result"]
    assert r["direction"] == "sent" and r["fields"]["supplier_name"] == "Riverbend Repair Shop"
    assert r["fields"]["customer_name"] == "Harbor View Bakery"
    assert r["tax_category"]["category"] == "sales_income"
    row = c.get("/web/api/invoices").json()["items"][0]
    assert row["direction"] == "sent" and row["customer_name"] == "Harbor View Bakery"


def test_an_unknown_choice_is_refused_before_anything_is_charged(env):
    c = register(env)
    before = c.get("/web/api/me").json()["usage"]["used"]
    r = c.post("/web/api/invoices", files={"file": ("a.pdf", pdf_bytes(SENT), "application/pdf")}, data={"direction": "maybe"})
    assert r.status_code == 422
    assert c.get("/web/api/me").json()["usage"]["used"] == before


def test_the_choice_can_be_changed_on_one_invoice_later(env):
    c = register(env)
    d = upload(c, lines=SENT).json()
    r = c.post(f"/web/api/invoices/{d['id']}/direction", json={"direction": "sent"})
    assert r.status_code == 200, r.text
    got = c.get(f"/web/api/invoices/{d['id']}").json()
    assert got["result"]["direction"] == "sent" and got["result"]["fields"]["customer_name"] == "Harbor View Bakery"
    assert got["result"]["tax_category"]["category"] == "sales_income"
    assert c.post(f"/web/api/invoices/{d['id']}/direction", json={"direction": "received"}).status_code == 200
    back = c.get(f"/web/api/invoices/{d['id']}").json()
    assert "direction" not in back["result"] and back["result"]["tax_category"]["category"] != "sales_income"
    assert back["result"]["fields"]["total"] == d["result"]["fields"]["total"]
    # Another account cannot change it.
    other = register(env, "other@corp.test")
    assert other.post(f"/web/api/invoices/{d['id']}/direction", json={"direction": "sent"}).status_code == 404


def test_the_customer_name_can_be_corrected(env):
    c = register(env)
    d = send(c)
    r = c.post(f"/web/api/invoices/{d['id']}/edit", json={"fields": {"customer_name": "Harbor View Bakery Ltd"}})
    assert r.status_code == 200, r.text
    assert c.get("/web/api/invoices").json()["items"][0]["customer_name"] == "Harbor View Bakery Ltd"


def test_large_file_read_in_the_background_keeps_the_choice(env, ocr):
    c = register(env)
    job = c.post("/web/api/invoices", files={"file": ("stack.pdf", big(18), "application/pdf")},
                 data={"direction": "sent"}).json()["job"]
    jobs.run_until_idle()
    rows = c.get("/web/api/invoices", params={"job": job["id"], "limit": 100}).json()["items"]
    done = [r for r in rows if r["status"] == "done"]
    assert done and all(r["direction"] == "sent" for r in done)


def test_csv_export_adds_type_and_customer_only_when_there_are_sales(env):
    c = register(env)
    bill = upload(c).json()
    plain = c.post("/web/api/invoices/export", json={"ids": [bill["id"]], "format": "csv"}).text
    assert "customer_name" not in plain.splitlines()[0]
    sale = send(c)
    text = c.post("/web/api/invoices/export", json={"ids": [bill["id"], sale["id"]], "format": "csv"}).text
    rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))
    by = {r["type"]: r for r in rows}
    assert by["sent"]["customer_name"] == "Harbor View Bakery" and by["received"]["customer_name"] == ""


def test_old_database_gets_the_new_column(tmp_path, monkeypatch):
    from app.security import init_db
    db = tmp_path / "old.db"
    monkeypatch.setenv("DATABASE_PATH", str(db))
    init_db()
    with sqlite3.connect(db) as conn:
        conn.execute("ALTER TABLE background_jobs DROP COLUMN direction")
        conn.execute("PRAGMA user_version=12")
    init_db()
    with sqlite3.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(background_jobs)")}
        assert "direction" in cols and conn.execute("PRAGMA user_version").fetchone()[0] >= 13
    init_db()  # running again is harmless


def test_upload_page_and_invoice_page_offer_the_choice():
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert 'h("option", {value: ""}, "Bills I received (expenses)")' in html            # default first
    assert '"Invoices I sent (sales to my customers)"' in html and 'if (opts.direction) fd.append("direction", opts.direction);' in html
    assert "/direction`" in html and '"Customer"' in html and '"Invoices I sent (sales)"' in html


# ----------------------------------------------------------------- QuickBooks

def sale(i="s1", customer="Harbor View Bakery", total="157.50", tax="17.50", number="7012"):
    d = doc(i=i, supplier="Riverbend Repair Shop", number=number, day="2026-11-10", total=total, category="sales_income")
    d["result"]["direction"] = "sent"
    d["result"]["fields"]["customer_name"] = customer
    d["result"]["fields"]["tax"] = tax
    return d


def test_bill_downloads_leave_out_invoices_i_sent():
    p = qb.plan([doc(), sale()], "bills")
    assert [e.doc_id for e in p.entries] == ["d1"]
    assert "Invoices I sent" in p.skipped[0]["reason"]
    s = qb.plan([doc(), sale()], "sales")
    assert [e.doc_id for e in s.entries] == ["s1"] and "bill you received" in s.skipped[0]["reason"]


def test_desktop_sales_file_is_a_balanced_invoice_into_accounts_receivable():
    text, ext, plan = qb.build([sale()], "desktop", "sales", accounts={"sales_income": "Service Income"})
    assert ext == "iif" and len(plan.entries) == 1
    rows = iif_rows(text)
    tx = transactions(rows)[0]
    assert tx[0][1] == "INVOICE" and "Accounts Receivable" in tx[0] and "157.50" in tx[0] and "Harbor View Bakery" in tx[0]
    total = sum(float(x) for r in tx for x in r if x.replace("-", "").replace(".", "").isdigit() and "." in x)
    assert abs(total) < 0.001                                            # debits equal credits
    assert any("Service Income" in r for r in tx[1:]) and any("Sales Tax Payable" in r for r in tx[1:])
    assert any(r[0] == "CUST" and "Harbor View Bakery" in r for r in rows)


def test_online_sales_csv_uses_the_invoice_import_columns():
    text, ext, _ = qb.build([sale(), sale("s2", customer=None, number="7013")], "online", "sales")
    assert ext == "csv"
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    assert rows[0][:3] == ["Invoice no.", "Customer", "Invoice date"]
    assert rows[1][1] == "Harbor View Bakery" and rows[2][1] == qb.UNKNOWN_CUSTOMER


def test_summary_counts_sales_separately():
    s = qb.summary([doc(), sale(), sale("s2", customer=None, number="7013")])
    assert s["included"] == 1 and s["sales"]["included"] == 2 and s["sales"]["customer_missing"] == 1
    assert s["sales"]["total"] == "315.00" and s["sales"]["default_account"] == "Sales"


def test_existing_bill_downloads_are_unchanged_without_sales():
    docs = [doc(), doc("d2", supplier="Staples", category="office_expense")]
    assert qb.build(docs, "desktop", "bills")[0] == qb.build(docs + [sale()], "desktop", "bills")[0]


def test_website_sales_download(env, monkeypatch):
    monkeypatch.setenv("QUICKBOOKS_EXPORT", "on")
    c = register(env)
    d = send(c)
    s = c.post("/web/api/invoices/quickbooks/check", json={"ids": [d["id"]]}).json()
    assert s["included"] == 0 and s["sales"]["included"] == 1
    r = c.post("/web/api/invoices/quickbooks", json={"ids": [d["id"]], "target": "desktop", "mode": "sales"})
    assert r.status_code == 200 and 'filename="ramvora-quickbooks-desktop-sales-1.iif"' in r.headers["content-disposition"]
    assert "Harbor View Bakery" in r.text
    assert c.post("/web/api/invoices/quickbooks", json={"ids": [d["id"]], "target": "desktop", "mode": "bills"}).status_code == 422
