"""Suggested categories for bank statement transactions (owner request 2026-12-08): rules, payee
memory per folder, the website endpoints and the downloads. Made-up statements only."""
from __future__ import annotations

import csv
import io

from app import statement_export as sx
from app import transaction_categories as tc
from tests import statement_samples as ss
from tests.test_saved_statements import folder, on, read  # noqa: F401 (fixture)
from tests.test_web_app import env, register  # noqa: F401 (fixture)


def cat(description, out=None, inn=None):
    return tc.suggest({"description": description, "money_out": out, "money_in": inn})[:2]


def test_rules_tell_expenses_from_money_that_is_not_an_expense():
    assert cat("COMCAST CABLE", out="89.99") == ("utilities", "suggested")
    assert cat("SHELL OIL 57442", out="61.20") == ("car_truck", "suggested")
    assert cat("ONLINE TRANSFER TO SAVINGS", out="1000.00") == ("transfer", "suggested")
    assert cat("Mobile Banking Payment To Credit Card ending 1111", out="150.00") == ("transfer", "suggested")
    assert cat("ONLINE PAYMENT THANK YOU", inn="300.00") == ("transfer", "suggested")
    assert cat("WIRE TRANSFER FEE", out="25.00") == ("bank_fees", "suggested")      # a fee, not a transfer
    assert cat("SERVICE CHARGE", out="5.00") == ("bank_fees", "suggested")
    assert cat("INTEREST PAYMENT", inn="1.25") == ("interest_income", "suggested")
    assert cat("STRIPE TRANSFER ST-ABC123", inn="950.00") == ("income", "suggested")
    assert cat("GUSTO PAYROLL 1234", out="2000.00") == ("wages", "suggested")


def test_unsure_cases_ask_the_customer_to_check_and_nothing_is_guessed():
    assert cat("ATM WITHDRAWAL MAIN ST", out="200.00") == ("owner_draw", "check")
    assert cat("DIRECT DEPOSIT ACME PAYROLL", inn="4500.00") == ("owner_contribution", "check")
    assert cat("INWARD TRANSFER FROM CLIENT HOLDINGS", inn="100.00") == ("transfer", "check")
    assert cat("Zelle Instant PMT From A SAMPLE PERSON", inn="60.00") == ("income", "check")
    assert cat("CHECK 1043", out="850.00") == ("uncategorised", "uncategorised")
    assert cat("GROCERY MART 0042", out="83.00") == ("uncategorised", "uncategorised")
    assert cat("SOMETHING RECEIVED", inn="10.00") == ("uncategorised", "uncategorised")


def test_payee_ignores_dates_numbers_and_banking_words():
    assert tc.payee("Debit Purchase - VISA On 121826 CORNER CAFE #42") == "corner cafe"
    assert tc.payee("POS PURCHASE CORNER CAFE 0099") == "corner cafe"
    assert tc.payee("CHECK 1043") == ""


def test_a_read_statement_comes_back_with_a_category_on_every_row(on):
    c = register(on)
    st = read(c, ss.layout_us).json()
    got = {t["description"]: (t["category"], t["category_status"]) for t in st["transactions"]}
    assert got["ONLINE TRANSFER TO SAVINGS"] == ("transfer", "suggested")
    assert got["INTEREST PAYMENT"] == ("interest_income", "suggested")
    assert got["CHECK 1043"] == ("uncategorised", "uncategorised")
    assert all(t["category_reason"] for t in st["transactions"])
    assert c.get("/web/api/me").json()["tax_categories"]["transactions"][0]["group"] == "expense"


def test_a_choice_spreads_to_the_same_payee_and_is_remembered_in_that_folder(on):
    c = register(on)
    fa, fb = folder(c, "Client A"), folder(c, "Client B")
    st = read(c, ss.layout_us, folder_id=fa["id"]).json()
    i = next(n for n, t in enumerate(st["transactions"]) if t["description"] == "ONLINE PAYMENT CITY POWER")
    r = c.post(f"/web/api/statements/{st['id']}/category", json={"row": i, "category": "rent_property"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["remembered"] is True
    assert d["statement"]["transactions"][i]["category_status"] == "customer_set"
    # kept when the statement is opened again
    again = c.get(f"/web/api/statements/{st['id']}").json()["statement"]["transactions"][i]
    assert (again["category"], again["category_status"]) == ("rent_property", "customer_set")
    # next statement in the same folder: remembered
    nxt = read(c, ss.layout_us, folder_id=fa["id"]).json()["transactions"][i]
    assert (nxt["category"], nxt["category_status"]) == ("rent_property", "remembered")
    # another client's folder keeps its own memory
    other = read(c, ss.layout_us, folder_id=fb["id"]).json()["transactions"][i]
    assert other["category"] == "utilities"


def test_same_payee_rows_in_one_statement_follow_the_choice(on):
    c = register(on)
    st = read(c, ss.layout_d).json()
    rows = st["transactions"]
    pay = [n for n, t in enumerate(rows) if "Credit Card ending 1111" in t["description"]]
    assert len(pay) == 2
    d = c.post(f"/web/api/statements/{st['id']}/category", json={"row": pay[0], "category": "loan"}).json()
    assert d["statement"]["transactions"][pay[1]]["category"] == "loan" and d["also_changed"] == 1


def test_unknown_category_or_row_is_refused(on):
    c = register(on)
    st = read(c, ss.layout_us).json()
    assert c.post(f"/web/api/statements/{st['id']}/category", json={"row": 0, "category": "nope"}).status_code == 422
    assert c.post(f"/web/api/statements/{st['id']}/category", json={"row": 99, "category": "meals"}).status_code == 422
    other = register(on, email="other@acme.test")
    assert other.post(f"/web/api/statements/{st['id']}/category", json={"row": 0, "category": "meals"}).status_code == 404


def test_corrections_keep_the_customers_categories(on):
    c = register(on)
    st = read(c, ss.layout_us).json()
    rows = [dict(t) for t in st["transactions"]]
    rows[0].update(category="supplies", category_status="customer_set", category_reason="You chose this category.")
    rows[1].update(category="made_up", category_status="customer_set")           # unknown: back to the rules
    saved = c.post(f"/web/api/statements/{st['id']}/rows", json={"rows": rows}).json()["statement"]["transactions"]
    assert (saved[0]["category"], saved[0]["category_status"]) == ("supplies", "customer_set")
    assert saved[1]["category"] in tc.BY_ID and saved[1]["category"] != "made_up"


def test_statements_saved_before_categories_get_them_when_opened(on):
    c = register(on)
    st = read(c, ss.layout_us).json()
    from app import statement_store
    from app.invoice_store import _dec, _enc
    from app.security import _connect
    with _connect() as conn:
        raw = _dec(conn.execute("SELECT result_enc FROM bank_statements WHERE id=?", (st["id"],)).fetchone()["result_enc"])
        for t in raw["transactions"]:
            for k in ("category", "category_status", "category_reason"):
                t.pop(k, None)
        conn.execute("UPDATE bank_statements SET result_enc=? WHERE id=?", (_enc(raw), st["id"]))
    opened = c.get(f"/web/api/statements/{st['id']}").json()["statement"]["transactions"]
    assert all(t["category"] in tc.BY_ID for t in opened)
    assert statement_store is not None


def test_spreadsheet_has_category_and_schedule_c_line():
    rows = [{"date": "2026-11-02", "description": "COMCAST CABLE", "money_out": "89.99", "category": "utilities"},
            {"date": "2026-11-03", "description": "TRANSFER", "money_in": "10.00", "category": "transfer"}]
    text, _, n, _ = sx.build(rows, "excel", "mdy")
    got = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    assert got[1][-2:] == ["Utilities (incl. phone & internet)", "25"]
    assert got[2][-2:] == ["Transfer between your accounts", ""]


def test_quickbooks_desktop_books_rows_to_category_accounts_only_when_asked():
    rows = [{"date": "2026-11-02", "description": "COMCAST CABLE", "money_out": "89.99", "category": "utilities"},
            {"date": "2026-11-03", "description": "STRIPE", "money_in": "950.00", "category": "income"},
            {"date": "2026-11-04", "description": "TRANSFER TO SAVINGS", "money_out": "100.00", "category": "transfer"},
            {"date": "2026-11-05", "description": "ATM", "money_out": "40.00", "category": "owner_draw"}]
    plain, *_ = sx.build(rows, "desktop", "mdy")
    assert "Utilities" not in plain and "SPL\tCHECK\t11/02/2026\tUncategorized Expense" in plain   # unchanged default
    text, *_ = sx.build(rows, "desktop", "mdy", use_categories=True)
    assert "ACCNT\tUtilities\tEXP" in text and "ACCNT\tSales\tINC" in text and "ACCNT\tOwner's Draw\tEQUITY" in text
    assert "SPL\tCHECK\t11/02/2026\tUtilities\t\t89.99" in text
    assert "SPL\tDEPOSIT\t11/03/2026\tSales\t\t-950.00" in text
    assert "SPL\tCHECK\t11/04/2026\tUncategorized Expense\t\t100.00" in text      # a transfer keeps the default


def test_folder_export_carries_categories(on):
    import zipfile
    c = register(on)
    f = folder(c, "Client A")
    read(c, ss.layout_us, folder_id=f["id"])
    r = c.post("/web/api/statements/export-folder", json={"folder": f["id"], "target": "excel"})
    combined = zipfile.ZipFile(io.BytesIO(r.content)).read("all-statements-spreadsheet.csv").decode("utf-8-sig")
    assert "Transfer between your accounts" in combined and "Interest earned" in combined
    r = c.post("/web/api/statements/export-folder", json={"folder": f["id"], "target": "desktop", "use_categories": True})
    z = zipfile.ZipFile(io.BytesIO(r.content))
    iif = z.read(next(n for n in z.namelist() if n.endswith(".iif"))).decode()
    assert "ACCNT\tInterest Earned\tEXINC" in iif


def test_signing_in_on_another_tab_does_not_break_the_open_page(env):
    """Recheck 19: "Your session expired" after a second sign-in. The open page's token is stale,
    but the session cookie is the new one, so /web/api/me hands back a token that works and the page
    retries once with it (app.html api())."""
    from app.main import app
    from fastapi.testclient import TestClient
    from tests.test_web_app import PASSWORD
    c = register(env, "tabs@me.test")
    stale = c.headers["X-CSRF-Token"]
    other = TestClient(app)          # second tab signs in; this browser now holds the new cookie
    r = other.post("/web/api/login", json={"email": "tabs@me.test", "password": PASSWORD})
    c.cookies = other.cookies
    c.headers["X-CSRF-Token"] = stale
    r = c.post("/web/api/profile", json={"name": "A"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    c.headers["X-CSRF-Token"] = c.get("/web/api/me").json()["csrf"]
    assert c.post("/web/api/profile", json={"name": "A"}).status_code == 200
    page = open("app/static/app.html", encoding="utf-8").read()
    assert 'd.error.code === "csrf_failed"' in page and "_retried: true" in page


def test_unsure_category_reason_is_written_on_the_page_not_only_on_hover():
    """Recheck 19: the amber outline needed the "Please check" text visible, full category names in
    the dropdown, and a plain explanation of the non-expense choices."""
    page = open("app/static/app.html", encoding="utf-8").read()
    assert 'h("span", {class: "st-check"}' in page and '"Please check: "' in page
    assert "Schedule C line ${info.schedule_c_line}" in page
    assert 'h("option", {value: c.id, selected: c.id === current ? true : null}, c.name)' in page   # full names (also "Your categories")
    assert "money you took for yourself" in page and "None of these go on Schedule C" in page
