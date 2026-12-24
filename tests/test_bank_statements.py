"""Bank statement reader (owner request 2026-12-05, for a bookkeeper who imports statements into
QuickBooks Online and Desktop). Switched off unless BANK_STATEMENTS=on. Made-up statements only."""
from __future__ import annotations

import csv
import io
import shutil
import re
import threading
from decimal import Decimal

import pypdfium2 as pdfium
import pytest

from app import bank_statements as bs, statement_export as sx
from tests import statement_samples as ss
from tests.test_web_app import env, pdf_bytes, register  # noqa: F401 (fixture)


def read(data):
    st, _, _ = bs.read_pdf(data, max_pages=50, max_scanned=15, lock=threading.Lock(), render_scan=None, ocr_words=None)
    return st


def as_rows(st):
    return [(t["date"], t["description"], t["money_out"], t["money_in"], t["balance"]) for t in st["transactions"]]


def expected(key):
    f = lambda v: None if v is None else f"{Decimal(v):.2f}"
    return [(r["date"], r["description"], f(r["money_out"]), f(r["money_in"]), r["balance"]) for r in key["rows"]]


@pytest.mark.parametrize("layout", sorted(ss.ALL))
def test_each_layout_is_read_exactly_and_the_totals_check(layout):
    data, key = ss.ALL[layout]()
    st = read(data)
    assert as_rows(st) == expected(key)
    assert st["opening_balance"] == f"{Decimal(key['opening']):.2f}" and st["closing_balance"] == key["closing"]
    assert st["check"] == {"balance_matches": True, "difference": "0.00"}
    assert st["flagged_count"] == 0 and not st["warnings"]


def test_currency_is_taken_from_the_statement():
    assert read(ss.layout_a()[0])["currency"] == "CAD"
    assert read(ss.layout_c()[0])["currency"] == "GBP"
    for code in ("USD", "EUR", "TTD", "JMD"):       # other currency codes are read the same way
        assert read(ss.layout_a(code)[0])["currency"] == code


def test_dates_without_a_year_cross_into_the_new_year():
    st = read(ss.layout_c()[0])
    assert [t["date"][:7] for t in st["transactions"]] == ["2026-12", "2026-12", "2027-01", "2027-01"]


def test_wrapped_descriptions_are_joined():
    st = read(ss.layout_c()[0])
    assert st["transactions"][0]["description"] == "DIRECT DEBIT CITY ELECTRIC ACCOUNT 55120"


def test_a_missing_transaction_is_caught_by_the_balance_check(monkeypatch):
    data, key = ss.layout_a()
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import letter
    # Same statement, but the closing balance printed is 100.00 higher than the transactions allow.
    buf = io.BytesIO(); c = canvas.Canvas(buf, pagesize=letter); c.setFont("Helvetica", 9)
    c.drawString(50, 700, "Date"); c.drawString(120, 700, "Description"); c.drawString(360, 700, "Debit")
    c.drawString(440, 700, "Credit"); c.drawString(520, 700, "Balance")
    c.drawString(120, 685, "Opening Balance"); c.drawRightString(560, 685, "1,000.00")
    c.drawString(50, 670, "02/11/2026"); c.drawString(120, 670, "SHOP"); c.drawRightString(390, 670, "200.00")
    c.drawRightString(560, 670, "800.00")
    c.drawString(120, 655, "Closing Balance"); c.drawRightString(560, 655, "900.00")
    c.save()
    st = read(buf.getvalue())
    assert st["check"]["balance_matches"] is False and st["check"]["difference"] == "-100.00"
    assert any("off by 100.00" in w for w in st["warnings"])


def test_a_row_that_disagrees_with_the_running_balance_is_flagged():
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import letter
    buf = io.BytesIO(); c = canvas.Canvas(buf, pagesize=letter); c.setFont("Helvetica", 9)
    for x, t in ((50, "Date"), (120, "Description"), (360, "Debit"), (440, "Credit"), (520, "Balance")):
        c.drawString(x, 700, t)
    c.drawString(120, 685, "Opening Balance"); c.drawRightString(560, 685, "1,000.00")
    c.drawString(50, 670, "02/11/2026"); c.drawString(120, 670, "SHOP"); c.drawRightString(390, 670, "200.00")
    c.drawRightString(560, 670, "750.00")       # should be 800.00
    c.save()
    st = read(buf.getvalue())
    assert st["transactions"][0]["needs_review"] and "running balance" in st["transactions"][0]["notes"][0]


def test_day_and_month_order_is_worked_out():
    assert bs._date_order([bs.RawDate("num", 18, 11, 2026, ""), bs.RawDate("num", 3, 12, 2026, "")]) == "dmy"
    assert bs._date_order([bs.RawDate("num", 11, 18, 2026, ""), bs.RawDate("num", 12, 3, 2026, "")]) == "mdy"


def test_a_page_that_is_not_a_statement_gives_no_transactions():
    st = read(pdf_bytes(["Acme Supplies LLC", "Invoice No: INV-1001", "Total Due: $108.25"]))
    assert st["transactions"] == []


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs Tesseract")
def test_a_scanned_statement_is_read_by_ocr():
    from PIL import Image  # noqa: F401
    from app import main as core
    from app.layout import words_from_image
    data, key = ss.layout_a()
    img = pdfium.PdfDocument(data)[0].render(scale=200 / 72).to_pil().convert("L")
    buf = io.BytesIO(); img.save(buf, "PDF", resolution=200)
    st, _, used = bs.read_pdf(buf.getvalue(), max_pages=50, max_scanned=15, lock=core._PDFIUM_LOCK,
                              render_scan=core._render_scan, ocr_words=words_from_image)
    assert used and st["check"]["balance_matches"] is True
    assert [(t["date"], t["money_out"], t["money_in"]) for t in st["transactions"]] == [(d, o, i) for d, _, o, i, _ in expected(key)]


# --- files ---------------------------------------------------------------------------------------

def rows_a():
    return read(ss.layout_a()[0])["transactions"]


def test_spreadsheet_file():
    text, ext, n, skipped = sx.build(rows_a(), "excel", "dmy")
    got = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    assert ext == "csv" and n == 7 and not skipped
    assert got[0] == ["Date", "Description", "Money out", "Money in", "Balance", "Category", "Schedule C line"]
    assert got[1] == ["02/11/2026", "POS PURCHASE CORNER MARKET", "245.60", "", "2954.40", "", ""]


def test_quickbooks_online_file_has_money_out_negative():
    text, ext, n, _ = sx.build(rows_a(), "online", "mdy")
    got = list(csv.reader(io.StringIO(text)))
    assert got[0] == ["Date", "Description", "Amount"]
    assert got[1] == ["11/02/2026", "POS PURCHASE CORNER MARKET", "-245.60"] and got[2][2] == "8500.00"


def test_quickbooks_desktop_file_is_balanced_cheques_and_deposits():
    text, ext, n, _ = sx.build(rows_a(), "desktop", "dmy", account="Republic Chequing")
    assert ext == "iif" and "\r\n" in text and text.isascii()
    rows = [l.split("\t") for l in text.split("\r\n") if l]
    trns = [r for r in rows if r[0] == "TRNS"]
    spl = [r for r in rows if r[0] == "SPL"]
    assert [r[1] for r in trns] == ["CHECK", "DEPOSIT", "CHECK", "CHECK", "DEPOSIT", "CHECK", "CHECK"]
    assert all(Decimal(t[5]) + Decimal(s[5]) == 0 for t, s in zip(trns, spl))
    assert trns[0][2] == "02/11/2026" and trns[0][3] == "Republic Chequing" and spl[0][3] == "Uncategorized Expense"
    assert ["ACCNT", "Republic Chequing", "BANK"] in rows and spl[1][3] == "Uncategorized Income"


def test_credit_card_statement_uses_card_transactions():
    text, _, _, _ = sx.build(rows_a(), "desktop", "mdy", account_type="credit_card")
    assert "\tCREDIT CARD\t" in text and "\tCCARD REFUND\t" in text and "ACCNT\tCredit Card\tCCARD" in text


def test_rows_without_a_date_or_amount_are_left_out_with_a_reason():
    rows = rows_a()[:2] + [{"date": None, "description": "x", "money_out": "1.00"},
                           {"date": "2026-11-30", "description": "y", "money_out": None, "money_in": None}]
    _, _, n, skipped = sx.build(rows, "online", "mdy")
    assert n == 2 and skipped == ["Row 3: no date.", "Row 4: no amount."]


def test_formula_text_is_neutralised():
    text, _, _, _ = sx.build([{"date": "2026-11-02", "description": "=HYPERLINK(1)", "money_out": "1.00"}], "excel", "mdy")
    assert "'=HYPERLINK" in text


# --- website -------------------------------------------------------------------------------------

def test_switched_off_by_default(env):
    c = register(env)
    assert c.get("/web/api/me").json()["features"]["bank_statements"] is False
    data, _ = ss.layout_a()
    assert c.post("/web/api/statements/read", files={"file": ("s.pdf", data, "application/pdf")}).status_code == 404
    assert c.post("/web/api/statements/export", json={"rows": [{"date": "2026-11-02", "money_out": "1.00"}], "target": "excel"}).status_code == 404


def test_website_reads_and_downloads_when_switched_on(env, monkeypatch):
    monkeypatch.setenv("BANK_STATEMENTS", "on")
    c = register(env)
    before = c.get("/web/api/me").json()["usage"]["used"]
    data, key = ss.layout_c()
    r = c.post("/web/api/statements/read", files={"file": ("dec.pdf", data, "application/pdf")})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["transaction_count"] == 4 and st["check"]["balance_matches"] and st["pages_charged"] == 1
    assert c.get("/web/api/me").json()["usage"]["used"] == before + 1
    for target, ext in (("excel", "csv"), ("online", "csv"), ("desktop", "iif")):
        f = c.post("/web/api/statements/export", json={"rows": st["transactions"], "target": target, "date_format": "dmy",
                                                      "filename": "dec.pdf"})
        assert f.status_code == 200 and f.headers["x-export-included"] == "4"
        assert f'dec-' in f.headers["content-disposition"] and f.headers["content-disposition"].endswith(f'.{ext}"')
    # Nothing is stored: the invoice history is untouched.
    assert c.get("/web/api/invoices").json()["total"] == 0


def test_a_file_with_no_transactions_is_not_charged(env, monkeypatch):
    monkeypatch.setenv("BANK_STATEMENTS", "on")
    c = register(env)
    before = c.get("/web/api/me").json()["usage"]["used"]
    r = c.post("/web/api/statements/read", files={"file": ("x.pdf", pdf_bytes(["Hello", "Not a statement at all"]), "application/pdf")})
    assert r.status_code == 422 and "No transactions" in r.json()["error"]["message"]
    assert c.get("/web/api/me").json()["usage"]["used"] == before


def test_only_pdfs_are_accepted(env, monkeypatch):
    monkeypatch.setenv("BANK_STATEMENTS", "on")
    c = register(env)
    r = c.post("/web/api/statements/read", files={"file": ("s.png", b"\x89PNG....", "image/png")})
    assert r.status_code == 415


def test_page_has_the_bank_statements_screen():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert "VIEWS.statements" in html and "/web/api/statements/read" in html and "bank_statements" in html


# --- Real-statement fixes (2026-12-07). The owner tried three real statements (a large US bank's
# checking account, two months, and a credit card). These look-alikes are invented; they copy only
# the layout features that tripped the reader.

def test_sections_out_of_date_order_take_their_year_from_the_statement_period():
    data, key = ss.layout_d()
    st = read(data)
    # Card purchases from December come after January deposits; they stay in the old year.
    assert [t["date"] for t in st["transactions"]] == [r["date"] for r in key["rows"]]
    assert (st["period_start"], st["period_end"]) == key["period"]


def test_balance_summary_table_is_not_read_as_transactions():
    data, key = ss.layout_d()
    st = read(data)
    assert st["transaction_count"] == len(key["rows"])
    assert all(t["description"] for t in st["transactions"])


def test_small_print_sentences_and_payment_rows_are_not_column_headers():
    data, key = ss.layout_d()
    st = read(data)
    # "Mobile Banking Payment To Credit Card ..." names "Payment" and "Credit" but is a row.
    other = [t for t in st["transactions"] if t["description"].startswith("Mobile Banking Payment")]
    assert [t["money_out"] for t in other] == ["150.00", "150.00"]
    assert st["total_money_in"] == "590.00" and st["total_money_out"] == "395.50"
    assert st["document_type"] == "bank_statement"     # small print about credit limits is not a card


def test_credit_card_statement_purchases_are_money_out_and_payments_money_in():
    data, key = ss.card_statement()
    st = read(data)
    assert st["document_type"] == "credit_card_statement"
    assert as_rows(st) == expected(key)
    assert st["opening_balance"] == key["opening"]
    assert st["closing_balance"] == key["closing"]          # amount printed on the line below the label
    assert st["check"] == {"balance_matches": True, "difference": "0.00"}
    assert (st["period_start"], st["period_end"]) == key["period"]
    assert st["flagged_count"] == 0


def test_card_statement_rows_export_as_card_charges_and_refunds():
    data, _ = ss.card_statement()
    st = read(data)
    rows = [{"date": t["date"], "description": t["description"], "money_out": t["money_out"],
             "money_in": t["money_in"], "balance": None} for t in st["transactions"]]
    clean, skipped = sx.clean_rows(rows)
    text = sx.iif(clean, "mdy", account_type="credit_card")
    assert not skipped
    assert "TRNS\tCCARD REFUND\t11/20/2026" in text and "TRNS\tCREDIT CARD\t11/05/2026" in text


def test_website_checks_card_statements_with_the_card_formula():
    html = open("app/static/app.html", encoding="utf-8").read()
    assert 's.document_type === "credit_card_statement"' in html
    assert "open + t.tout - t.tin" in html                       # previous + purchases − payments = new
    assert 'acctType.value = s.document_type === "credit_card_statement" ? "credit_card" : "bank"' in html


def test_sectioned_statement_reads_deposits_as_money_in():
    """Regression (tester, Dec 15): a statement with DEPOSITS AND ADDITIONS / CHECKS PAID /
    WITHDRAWALS sections and one Amount column read every row as money out (153 rows flagged,
    'Off by 62,198.26'). The section title now decides money in or out."""
    import threading
    data, key = ss.layout_sections()
    st, _, _ = bs.read_pdf(data, max_pages=50, max_scanned=15, lock=threading.Lock(), render_scan=None, ocr_words=None)
    got = [(t["date"], t["money_out"], t["money_in"]) for t in st["transactions"]]
    want = [(r["date"], r["money_out"] and f"{float(r['money_out']):.2f}", r["money_in"] and f"{float(r['money_in']):.2f}")
            for r in key["rows"]]
    assert sorted(got) == sorted(want)
    assert st["check"]["balance_matches"] is True and st["flagged_count"] == 0
    assert st["opening_balance"] == "2006.74" and st["closing_balance"] == key["closing"]
    assert any(t["description"].startswith("Check #1043") for t in st["transactions"])
    # Regression (tester's July statement): the fee is 34.00, not the $1,932.56 item it names.
    od = [t for t in st["transactions"] if t["description"].startswith("Overdraft Fee")]
    assert [t["money_out"] for t in od] == ["34.00", "34.00"]
    assert "$1,932.56" in od[0]["description"]
    assert (st["period_start"], st["period_end"]) == key["period"]


def test_section_titles_are_recognised_but_sentences_are_not():
    for text, want in [("DEPOSITS AND ADDITIONS", "in"), ("*start*deposits and additions", "in"),
                       ("Deposits and Additions (continued)", "in"), ("Deposits / Credits", "in"),
                       ("CHECKS PAID", "out"), ("ATM & DEBIT CARD WITHDRAWALS", "out"),
                       ("ELECTRONIC WITHDRAWALS", "out"), ("Fees", "out"), ("Other Withdrawals", "out"),
                       ("Add to your register balance any deposits or other credits", None),
                       ("Total Deposits and Additions", None), ("Account Summary", None),
                       # Regression (tester's March statement): stray numbers on the title line, hidden markers.
                       ("ATM & DEBIT CARD WITHDRAWALS 2 6 5", "out"), ("*start*atmdebitwithdrawal", "out"),
                       ("*start*electronicwithdrawal", "out"), ("*start*deposits and additions", "in"),
                       ("*end*atmdebit withdrawal", None), ("Total ATM & Debit Card Withdrawals 2 6 5", None)]:
        assert bs._section_of(text) == want, text


def _read(data):
    return bs.read_pdf(data, max_pages=50, max_scanned=15, lock=threading.Lock(), render_scan=None, ocr_words=None)[0]


def test_sections_are_checked_against_the_statements_own_summary():
    data, key = ss.layout_sections()
    st = _read(data)
    checks = {c["section"]: c for c in st["section_checks"]}
    assert set(checks) == {"deposits", "checks", "card", "electronic", "fees"}
    assert all(c["matches"] for c in checks.values())
    assert checks["fees"]["printed"] == "80.00" and checks["fees"]["read_count"] == 3
    assert not any("summary says" in w for w in st["warnings"])


def test_a_missed_section_title_is_named_and_its_rows_highlighted(monkeypatch):
    """Regression (tester's March statement): a section title the reader did not recognise left card
    purchases under 'Deposits' as money in, and the customer only saw 'Off by 9,984.04'. Now the
    statement's own summary says which sections are off, and their rows are highlighted."""
    data, _ = ss.layout_sections()
    real = bs._section_of
    monkeypatch.setattr(bs, "_section_of", lambda t: None if re.search(r"CHECKS PAID|ATM & DEBIT CARD", t) else real(t))
    st = _read(data)
    assert st["check"]["balance_matches"] is False
    bad = {c["label"] for c in st["section_checks"] if c["matches"] is False}
    assert "Deposits and Additions" in bad and "ATM & Debit Card Withdrawals" in bad
    assert any(w.startswith("ATM & Debit Card Withdrawals: the statement's summary says") for w in st["warnings"])
    flagged = [t for t in st["transactions"] if "its section does not match the statement's summary" in t["notes"]]
    assert flagged and all(t["needs_review"] for t in flagged)


def test_statements_without_a_section_summary_get_no_section_check():
    data, _ = ss.layout_a()
    assert _read(data)["section_checks"] == []


import pytest  # noqa: E402

from tests import bank_layouts as bl  # noqa: E402


@pytest.mark.parametrize("layout", sorted(bl.ALL))
@pytest.mark.parametrize("seed", [1, 7, 13])
def test_common_bank_layouts_read_exactly(layout, seed):
    """Made-up statements in the layouts of common banks (sections with one Amount column, checks two
    to a line, money columns with a balance only on the last row of a day, a date only on the first
    row of a day, the date after the amounts, card payments printed '- $1,234.56', overdraft fees
    naming the item, balances below zero, daily balance tables over pages): every transaction, its
    date and direction, and the balance check must come out exactly."""
    from collections import Counter
    data, key = bl.ALL[layout](seed=seed)
    st = _read(data)
    got = Counter((t["date"], t["money_out"], t["money_in"]) for t in st["transactions"])
    assert got == Counter(key["rows"])
    assert st["opening_balance"] == key["opening"] and st["closing_balance"] == key["closing"]
    assert st["check"]["balance_matches"] is True and st["flagged_count"] == 0
    assert all(c["matches"] for c in st["section_checks"])
