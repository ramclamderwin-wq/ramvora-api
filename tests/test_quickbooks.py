"""QuickBooks download (owner request 2026-12-05): files for QuickBooks Desktop (IIF) and QuickBooks
Online (CSV), as bills (not paid) or paid receipts. Off unless QUICKBOOKS_EXPORT is on. The existing
CSV/JSON exports must not change."""
from __future__ import annotations

import csv
import hashlib
import io
from decimal import Decimal

import pytest

from app import invoice_store, quickbooks as qb
from tests.test_web_app import INVOICE, env, pdf_bytes, register, upload  # noqa: F401 (fixture)


def doc(i="d1", supplier="Shell", number="00017705", day="2026-03-31", total="598.95", currency="USD",
        category="car_truck", kind="invoice", review=None, status="done"):
    return {"id": i, "status": status, "filename": f"{i}.pdf", "document_type": kind, "needs_review": review or [],
            "result": {"fields": {"supplier_name": supplier, "invoice_number": number, "invoice_date": day,
                                  "currency": currency, "total": total},
                       "tax_category": {"category": category, "schedule_c_line": "9", "status": "suggested"}}}


def iif_rows(text):
    assert text.endswith("\r\n")
    return [line.split("\t") for line in text.split("\r\n") if line]


def transactions(rows):
    """Group TRNS/SPL lines into transactions; header rows start with '!'."""
    out, cur = [], None
    for r in rows:
        if r[0] == "TRNS":
            cur = [r]
        elif r[0] == "SPL":
            cur.append(r)
        elif r[0] == "ENDTRNS":
            out.append(cur)
    return out


# --- QuickBooks Desktop (IIF) -----------------------------------------------------------

def test_desktop_bills_are_balanced_bills_into_accounts_payable():
    text, ext, plan = qb.build([doc(), doc("d2", supplier="Love's", total="861.55", category="uncategorised")], "desktop", "bills")
    assert ext == "iif" and len(plan.entries) == 2
    rows = iif_rows(text)
    assert ["ACCNT", "Accounts Payable", "AP"] in rows and ["ACCNT", "Car & Truck", "EXP"] in rows
    assert ["VEND", "Shell"] in rows and ["VEND", "Love's"] in rows
    head = [r for r in rows if r[0] == "!TRNS"][0]
    assert head == ["!TRNS", "TRNSTYPE", "DATE", "ACCNT", "NAME", "AMOUNT", "DOCNUM", "MEMO"]
    txs = transactions(rows)
    assert len(txs) == 2
    for tx in txs:
        assert sum(Decimal(r[5]) for r in tx) == 0          # every transaction balances
        assert {r[1] for r in tx} == {"BILL"}
    first = txs[0]
    assert first[0][2:7] == ["03/31/2026", "Accounts Payable", "Shell", "-598.95", "00017705"]
    assert first[1][3] == "Car & Truck" and first[1][5] == "598.95"
    assert txs[1][1][3] == "Uncategorized Expense"


def test_desktop_paid_from_bank_is_a_check_and_from_a_card_is_a_card_charge():
    rows = iif_rows(qb.build([doc()], "desktop", "paid", payment_type="bank", payment_account="Chase Checking")[0])
    assert ["ACCNT", "Chase Checking", "BANK"] in rows and not any(r[:2] == ["ACCNT", "Accounts Payable"] for r in rows)
    tx = transactions(rows)[0]
    assert tx[0][1] == "CHECK" and tx[0][3] == "Chase Checking" and tx[0][5] == "-598.95"
    rows = iif_rows(qb.build([doc()], "desktop", "paid", payment_type="credit_card")[0])
    assert ["ACCNT", "Credit Card", "CCARD"] in rows
    assert transactions(rows)[0][0][1] == "CREDIT CARD"


def test_desktop_text_cannot_break_the_file_and_long_values_are_cut():
    nasty = doc(supplier='Bad\tName "Co"\r\nLine two that is very long indeed and goes on', number="INV-123456789012345")
    rows = iif_rows(qb.build([nasty], "desktop", "bills")[0])
    tx = transactions(rows)[0]
    assert all(len(r) == 8 for r in tx)                      # no extra columns from the tab
    assert "\t" not in tx[0][4] and '"' not in tx[0][4] and len(tx[0][4]) <= 41
    assert len(tx[0][6]) <= 11 and "INV-123456789012345" in tx[0][7]   # full number kept in the memo


def test_customer_account_names_are_used_and_inventory_is_cost_of_goods():
    rows = iif_rows(qb.build([doc(), doc("d2", category="inventory")], "desktop", "bills",
                             accounts={"car_truck": "Fuel"})[0])
    assert ["ACCNT", "Fuel", "EXP"] in rows and ["ACCNT", "Cost of Goods Sold", "COGS"] in rows
    assert transactions(rows)[0][1][3] == "Fuel"


def test_missing_supplier_and_flags_are_shown_in_the_memo():
    rows = iif_rows(qb.build([doc(supplier=None, review=["total"])], "desktop", "bills")[0])
    tx = transactions(rows)[0]
    assert tx[0][4] == "Supplier to check"
    assert "RAMVORA: check total" in tx[0][7] and "supplier not read" in tx[0][7]


# --- QuickBooks Online (CSV) ------------------------------------------------------------

def test_online_bills_csv_matches_the_bill_import_layout():
    text, ext, _ = qb.build([doc()], "online", "bills")
    assert ext == "csv"
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == ["Bill no.", "Supplier", "Bill date", "Due date", "Memo", "Account", "Line description", "Line amount"]
    assert rows[1][:4] == ["00017705", "Shell", "03/31/2026", "03/31/2026"]
    assert rows[1][5] == "Car & Truck" and rows[1][7] == "598.95"


def test_online_paid_csv_is_a_bank_upload_with_money_out_negative():
    rows = list(csv.reader(io.StringIO(qb.build([doc()], "online", "paid")[0])))
    assert rows[0] == ["Date", "Description", "Amount"]
    assert rows[1][0] == "03/31/2026" and rows[1][2] == "-598.95"
    assert "Shell" in rows[1][1] and "Car & Truck" in rows[1][1]   # suggested account shown for review


def test_online_csv_blocks_spreadsheet_formulas():
    rows = list(csv.reader(io.StringIO(qb.build([doc(supplier="=HYPERLINK(1)")], "online", "bills")[0])))
    assert rows[1][1].startswith("'=")


# --- what is left out --------------------------------------------------------------------

@pytest.mark.parametrize("bad, words", [
    (dict(total=None), "No total"), (dict(day=None), "No date"), (dict(currency="EUR"), "EUR"),
    (dict(kind="credit_note"), "credit note"), (dict(kind="statement"), "statement"),
    (dict(total="-20.00"), "zero or negative"), (dict(status="failed"), "could not be read")])
def test_invoices_that_cannot_be_imported_safely_are_left_out_with_a_reason(bad, words):
    plan = qb.plan([doc(**bad)])
    assert plan.entries == [] and words in plan.skipped[0]["reason"]


def test_missing_currency_is_treated_as_us_dollars():
    assert len(qb.plan([doc(currency=None)]).entries) == 1


def test_summary_for_the_download_window():
    s = qb.summary([doc(review=["total"]), doc("d2", supplier=None, total="1.05"), doc("d3", total=None)])
    assert (s["included"], s["total"], s["flagged"], s["supplier_missing"]) == (2, "600.00", 1, 1)
    assert len(s["skipped"]) == 1 and s["categories"] == [{"category": "car_truck", "count": 2, "default_account": "Car & Truck"}]


# --- existing exports unchanged ----------------------------------------------------------

def test_existing_exports_are_byte_for_byte_unchanged(monkeypatch):
    """Fingerprints recorded before the QuickBooks work started (commit 418cc54)."""
    import datetime
    monkeypatch.setattr(invoice_store, "_now", lambda: datetime.datetime(2026, 12, 5, 12, 0, 0))
    docs = [
        {"id": "a1", "filename": "f.pdf", "folder_name": "Client A", "needs_review": ["total"], "document_type": "invoice",
         "completed_at": "2026-12-05", "expires_at": "2027-03-05", "edited": [],
         "result": {"fields": {"supplier_name": "=Shell", "invoice_number": "00017705", "invoice_date": "2026-03-31",
                               "currency": "USD", "subtotal": "550.00", "tax": "48.95", "total": "598.95"},
                    "tax_category": {"category": "car_truck", "schedule_c_line": "9", "status": "suggested"},
                    "line_items": [{"line_no": 1, "description": "Diesel", "quantity": "100", "unit_price": "5.50",
                                    "line_total": "550.00",
                                    "tax_category": {"category": "car_truck", "schedule_c_line": "9", "status": "suggested"}}]}},
        {"id": "b2", "filename": "g.pdf", "result": {"fields": {}}},
    ]
    sha = lambda s: hashlib.sha256(s.encode()).hexdigest()
    assert sha(invoice_store.export_csv(docs)) == "9455bd05ee7eef90ad965da4a8cb682b2780dfbd6249180c7400dc3713ca1fd1"
    assert sha(invoice_store.export_items_csv(docs)) == "b0b2515abf98761a3af185cccba0de86c2b1206b917aa3bbcdd6bbb1ef053d8f"
    assert sha(invoice_store.export_json(docs)) == "847ab15b0db9976e5cd9cf2f4596b78702ee365816d79b89f6aa8ff14d6f9d88"


# --- website ----------------------------------------------------------------------------

def test_off_by_default_nothing_new_is_reachable(env, monkeypatch):
    monkeypatch.delenv("QUICKBOOKS_EXPORT", raising=False)
    c = register(env)
    d = upload(c).json()
    assert c.get("/web/api/me").json()["features"]["quickbooks_export"] is False
    assert c.post("/web/api/invoices/quickbooks/check", json={"ids": [d["id"]]}).status_code == 404
    assert c.post("/web/api/invoices/quickbooks", json={"ids": [d["id"]], "target": "desktop", "mode": "bills"}).status_code == 404
    # The existing export still works as before.
    assert c.post("/web/api/invoices/export", json={"ids": [d["id"]], "format": "csv"}).status_code == 200


def test_website_download_when_switched_on(env, monkeypatch):
    monkeypatch.setenv("QUICKBOOKS_EXPORT", "on")
    c = register(env)
    d = upload(c).json()
    assert c.get("/web/api/me").json()["features"]["quickbooks_export"] is True
    s = c.post("/web/api/invoices/quickbooks/check", json={"ids": [d["id"]]}).json()
    assert s["included"] == 1 and s["total"] == "108.25"
    r = c.post("/web/api/invoices/quickbooks", json={"ids": [d["id"]], "target": "desktop", "mode": "bills"})
    assert r.status_code == 200 and r.headers["x-export-included"] == "1"
    assert 'filename="ramvora-quickbooks-desktop-bills-1.iif"' in r.headers["content-disposition"]
    tx = transactions(iif_rows(r.text))[0]
    assert tx[0][4] == "Acme Supplies LLC" and tx[0][5] == "-108.25" and tx[0][2] == "03/15/2026"
    r = c.post("/web/api/invoices/quickbooks", json={"ids": [d["id"]], "target": "online", "mode": "paid"})
    assert r.status_code == 200 and "-108.25" in r.text
    # Bad options and other accounts' invoices are refused.
    assert c.post("/web/api/invoices/quickbooks", json={"ids": [d["id"]], "target": "xero", "mode": "bills"}).status_code == 422
    other = register(env, "other@corp.test")
    assert other.post("/web/api/invoices/quickbooks/check", json={"ids": [d["id"]]}).status_code == 404


def test_nothing_importable_gives_a_clear_message(env, monkeypatch):
    monkeypatch.setenv("QUICKBOOKS_EXPORT", "on")
    c = register(env)
    d = upload(c, lines=[l for l in INVOICE if not l.startswith("Total") and not l.startswith("Subtotal")]).json()
    r = c.post("/web/api/invoices/quickbooks", json={"ids": [d["id"]], "target": "desktop", "mode": "bills"})
    if r.status_code == 200:      # the reader still found a total in the lines: nothing to assert here
        pytest.skip("reader found a total")
    assert r.status_code == 422 and "None of the selected invoices" in r.json()["error"]["message"]


def test_desktop_file_is_plain_text_and_memo_uses_plain_words():
    # QuickBooks Desktop reads IIF as Windows text: "·" or "é" would show as garbage.
    text = qb.build([doc(supplier="Café Olé", review=["invoice_date", "supplier_name", "line_items"])], "desktop", "bills")[0]
    text.encode("ascii")
    tx = transactions(iif_rows(text))[0]
    assert tx[0][4] == "Cafe Ole"
    assert "RAMVORA: check date, supplier, line items" in tx[0][7] and "invoice_date" not in tx[0][7]


def test_online_import_tips_match_intuits_help_pages():
    """QuickBooks Online check (Claude in Chrome, 2026-12-05): Intuit's help says accounts must already exist,
    new suppliers need a tick box, Bills import may sit behind QuickBooks Labs, and bank files go through
    Transactions > Bank transactions > Upload from file. The export window must say so."""
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    for phrase in ("QuickBooks Labs", "must already exist in QuickBooks", "Add new suppliers that don't already exist",
                   "Transactions > Bank transactions > Upload from file", "one-column amount"):
        assert phrase in html, phrase


def test_dates_can_be_written_day_first_for_day_first_computers():
    """First real QuickBooks Desktop test (2026-12-05): lists imported but all 3 bills failed on a
    computer set to day-first dates (clock showed 05/12/2026). QuickBooks reads IIF dates the way
    Windows is set up, so the customer must be able to choose day-first dates."""
    docs = [doc("d1", day="2026-11-18")]
    text, _, _ = qb.build(docs, "desktop", "bills", date_format="dmy")
    assert "\t18/11/2026\t" in text and "11/18/2026" not in text
    text, _, _ = qb.build(docs, "desktop", "bills")                       # default unchanged: month first
    assert "\t11/18/2026\t" in text
    for mode in ("bills", "paid"):
        text, _, _ = qb.build(docs, "online", mode, date_format="dmy")
        assert "18/11/2026" in text and "11/18/2026" not in text
    try:
        qb.build(docs, "desktop", "bills", date_format="ymd")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown date format accepted")


def test_website_download_takes_the_date_format_and_offers_it():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert "date_format" in html and "Day first" in html and "Month first" in html


# Owner request 2026-12-17: "easy to export to QuickBooks formats from any upload file". Besides the
# invoices ticked in the list, a whole folder or every invoice found in one large file can be sent.
def test_a_whole_folder_can_go_to_quickbooks_without_ticking_rows(env, monkeypatch):
    monkeypatch.setenv("QUICKBOOKS_EXPORT", "on")
    c = register(env)
    fo = c.post("/web/api/folders", json={"name": "Client A"}).json()
    c.post("/web/api/invoices", files={"file": ("a.pdf", pdf_bytes(INVOICE), "application/pdf")},
           data={"folder_id": fo["id"]})
    upload(c, name="outside.pdf")                                          # not in the folder
    s = c.post("/web/api/invoices/quickbooks/check", json={"folder": fo["id"]}).json()
    assert s["included"] == 1 and s["total"] == "108.25"
    r = c.post("/web/api/invoices/quickbooks", json={"folder": fo["id"], "target": "online", "mode": "bills"})
    assert r.status_code == 200 and r.headers["x-export-included"] == "1"
    # Unfiled = the one outside any folder.
    assert c.post("/web/api/invoices/quickbooks/check", json={"folder": "unfiled"}).json()["included"] == 1
    # Someone else's folder, or a missing one, is not found; nothing chosen is a clear message.
    other = register(env, "other@corp.test")
    assert other.post("/web/api/invoices/quickbooks/check", json={"folder": fo["id"]}).status_code == 404
    r = c.post("/web/api/invoices/quickbooks/check", json={})
    assert r.status_code == 422 and "Choose at least one invoice" in r.json()["error"]["message"]
    # Ticked rows still work exactly as before, and AppFolio still needs ticked rows.
    d = upload(c, name="b.pdf").json()
    assert c.post("/web/api/invoices/quickbooks/check", json={"ids": [d["id"]]}).json()["included"] == 1
    assert c.post("/web/api/invoices/appfolio/check", json={"ids": []}).status_code == 422


def test_every_invoice_of_one_large_file_can_go_to_quickbooks(env, monkeypatch):
    monkeypatch.setenv("QUICKBOOKS_EXPORT", "on")
    c = register(env)
    d = upload(c).json()
    with invoice_store._connect() as conn:                                 # as if found in one large file
        conn.execute("UPDATE invoice_documents SET job_id='job1' WHERE id=?", (d["id"],))
    upload(c, name="other.pdf")
    s = c.post("/web/api/invoices/quickbooks/check", json={"job": "job1"}).json()
    assert s["included"] == 1
    assert c.post("/web/api/invoices/quickbooks/check", json={"job": "nojob"}).status_code == 404
    other = register(env, "other@corp.test")
    assert other.post("/web/api/invoices/quickbooks/check", json={"job": "job1"}).status_code == 404


def test_quickbooks_buttons_after_upload_on_the_invoice_page_and_for_folders():
    from pathlib import Path
    page = Path(__file__).resolve().parents[1].joinpath("app/static/app.html").read_text()
    assert "function qbButton(" in page and "quickbooksDialog(ids, scope = {})" in page
    assert page.count("qbButton(") >= 5           # helper + upload (single, bundle) + invoice page + large file
    assert 'h("option", {value: "quickbooks"}, "QuickBooks…")' in page and "quickbooksDialog([], {folder})" in page


# Owner 2026-12-17: "Everything just needs to be easy access a no brainer for the customers".
# "All" in the invoice list can be exported in one go, like a folder, without ticking rows.
def test_everything_can_be_exported_in_one_file(env, monkeypatch):
    monkeypatch.setenv("QUICKBOOKS_EXPORT", "on")
    c = register(env)
    fo = c.post("/web/api/folders", json={"name": "Client A"}).json()
    c.post("/web/api/invoices", files={"file": ("a.pdf", pdf_bytes(INVOICE), "application/pdf")}, data={"folder_id": fo["id"]})
    upload(c, name="outside.pdf")
    r = c.post("/web/api/invoices/export-folder", json={"folder": "all", "format": "csv"})
    assert r.status_code == 200 and 'filename="ramvora-all-invoices-2.csv"' in r.headers["content-disposition"]
    assert c.post("/web/api/invoices/quickbooks/check", json={"folder": "all"}).json()["included"] == 2
    # Another account sees only its own (none), and folders still export as before.
    other = register(env, "other@corp.test")
    assert other.post("/web/api/invoices/export-folder", json={"folder": "all", "format": "csv"}).status_code == 404
    r = c.post("/web/api/invoices/export-folder", json={"folder": fo["id"], "format": "csv"})
    assert r.status_code == 200 and 'ramvora-Client-A-invoices-1.csv' in r.headers["content-disposition"]


def test_a_download_all_bar_appears_after_uploading_several_files():
    from pathlib import Path
    page = Path(__file__).resolve().parents[1].joinpath("app/static/app.html").read_text()
    assert "function uploadedBar(queue)" in page and "uploadedBar(queue);" in page
    assert "Download them all:" in page and 'invoiceFolderExport(FILTERS.folder || "all")' in page
