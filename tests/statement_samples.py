"""Made-up bank statements in different layouts, for testing the statement reader.
Every number is invented; each sample also returns the answer key (what a correct reading is)."""
from __future__ import annotations

import io
from decimal import Decimal

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

D = Decimal


def _key(opening, rows):
    """rows: (iso date, description, out or None, in or None). Returns rows with running balances."""
    bal = D(opening)
    out = []
    for day, desc, o, i in rows:
        bal = bal - D(o or "0") + D(i or "0")
        out.append({"date": day, "description": desc, "money_out": o, "money_in": i, "balance": f"{bal:.2f}"})
    return out, f"{bal:.2f}"


def _money(x):
    return f"{D(x):,.2f}"


ROWS_A = [
    ("2026-11-02", "POS PURCHASE MASSY STORES", "245.60", None),
    ("2026-11-03", "SALARY DEPOSIT ACME LTD", None, "8,500.00".replace(",", "")),
    ("2026-11-05", "ATM WITHDRAWAL", "500.00", None),
    ("2026-11-13", "TRANSFER TO SAVINGS", "1000.00", None),
    ("2026-11-14", "INTEREST", None, "1.25"),
    ("2026-11-21", "CHEQUE 000123", "1250.00", None),
    ("2026-11-28", "ONLINE PAYMENT T&TEC", "310.40", None),
]


def layout_a() -> tuple[bytes, dict]:
    """Debit / Credit / Balance columns, dd/mm/yyyy dates, TTD, opening and closing lines."""
    opening = "3200.00"
    rows, closing = _key(opening, ROWS_A)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica-Bold", 13); c.drawString(50, 750, "Island Commercial Bank")
    c.setFont("Helvetica", 9)
    c.drawString(50, 735, "Account Statement  ·  Account No: XXXX-1234  ·  Currency: TTD")
    c.drawString(50, 722, "Statement Period: 01/11/2026 to 30/11/2026")
    y = 695
    c.setFont("Helvetica-Bold", 9)
    for x, t in ((50, "Date"), (120, "Description"), (360, "Debit"), (440, "Credit"), (520, "Balance")):
        c.drawString(x, y, t)
    c.setFont("Helvetica", 9)
    y -= 16
    c.drawString(50, y, "01/11/2026"); c.drawString(120, y, "Opening Balance"); c.drawRightString(560, y, _money(opening))
    for r in rows:
        y -= 15
        d = r["date"]; c.drawString(50, y, f"{d[8:10]}/{d[5:7]}/{d[0:4]}")
        c.drawString(120, y, r["description"])
        if r["money_out"]: c.drawRightString(390, y, _money(r["money_out"]))
        if r["money_in"]: c.drawRightString(470, y, _money(r["money_in"]))
        c.drawRightString(560, y, _money(r["balance"]))
    y -= 18
    c.drawString(120, y, "Closing Balance"); c.drawRightString(560, y, _money(closing))
    c.drawString(50, 60, "Page 1 of 1")
    c.save()
    return buf.getvalue(), {"opening": opening, "closing": closing, "rows": rows, "currency": "TTD"}


ROWS_B = [
    ("2026-10-01", "AMAZON MKTPLACE PMTS", "54.99", None),
    ("2026-10-02", "PAYROLL DIRECT DEP", None, "2400.00"),
    ("2026-10-15", "SHELL OIL 57442", "61.20", None),
    ("2026-10-16", "VENMO CASHOUT", None, "120.00"),
    ("2026-10-30", "COMCAST CABLE", "89.99", None),
]


def layout_b() -> tuple[bytes, dict]:
    """US style: 'Mon dd' dates without year, one signed Amount column, no running balance."""
    opening = "1500.00"
    rows, closing = _key(opening, ROWS_B)
    for r in rows:
        r["balance"] = None
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica-Bold", 13); c.drawString(50, 750, "First Coastal Bank, N.A.")
    c.setFont("Helvetica", 9)
    c.drawString(50, 735, "Statement period October 1, 2026 through October 31, 2026")
    c.drawString(50, 715, "Beginning balance"); c.drawRightString(560, 715, "$" + _money(opening))
    c.drawString(50, 702, "Ending balance"); c.drawRightString(560, 702, "$" + _money(closing))
    y = 670
    c.setFont("Helvetica-Bold", 9)
    c.drawString(50, y, "Date"); c.drawString(120, y, "Transaction"); c.drawRightString(560, y, "Amount")
    c.setFont("Helvetica", 9)
    months = {"10": "Oct"}
    for r in rows:
        y -= 15
        d = r["date"]; c.drawString(50, y, f"{months[d[5:7]]} {int(d[8:10])}")
        c.drawString(120, y, r["description"])
        amt = ("-" + _money(r["money_out"])) if r["money_out"] else _money(r["money_in"])
        c.drawRightString(560, y, amt)
    c.save()
    return buf.getvalue(), {"opening": opening, "closing": closing, "rows": rows, "currency": "USD"}


ROWS_C = [
    ("2026-12-28", "DIRECT DEBIT JPS ELECTRICITY ACCOUNT 55120", "8450.00", None),
    ("2026-12-30", "INWARD TRANSFER FROM CLIENT HOLDINGS", None, "45000.00"),
    ("2027-01-02", "POS HI-LO FOOD STORES KINGSTON", "3215.75", None),
    ("2027-01-04", "SERVICE CHARGE", "150.00", None),
]


def layout_c() -> tuple[bytes, dict]:
    """Withdrawals / Deposits / Balance, 'dd Mon' dates crossing the new year, descriptions that wrap
    onto a second line, 'Balance brought forward', JMD."""
    opening = "12000.00"
    rows, closing = _key(opening, ROWS_C)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica-Bold", 13); c.drawString(50, 750, "Caribbean National Bank")
    c.setFont("Helvetica", 9)
    c.drawString(50, 735, "Savings Account   JMD   Statement date 05 Jan 2027")
    y = 705
    c.setFont("Helvetica-Bold", 9)
    for x, t in ((50, "Date"), (110, "Particulars"), (330, "Withdrawals"), (420, "Deposits"), (515, "Balance")):
        c.drawString(x, y, t)
    c.setFont("Helvetica", 9)
    y -= 16
    c.drawString(50, y, "27 Dec"); c.drawString(110, y, "BALANCE BROUGHT FORWARD"); c.drawRightString(560, y, _money(opening))
    months = {"12": "Dec", "01": "Jan"}
    for r in rows:
        y -= 15
        d = r["date"]; c.drawString(50, y, f"{d[8:10]} {months[d[5:7]]}")
        words = r["description"].split()
        first, rest = " ".join(words[:3]), " ".join(words[3:])
        c.drawString(110, y, first)
        if r["money_out"]: c.drawRightString(390, y, _money(r["money_out"]))
        if r["money_in"]: c.drawRightString(470, y, _money(r["money_in"]))
        c.drawRightString(560, y, _money(r["balance"]))
        if rest:
            y -= 12
            c.drawString(110, y, rest)
    y -= 18
    c.drawString(110, y, "CLOSING BALANCE"); c.drawRightString(560, y, _money(closing))
    c.save()
    return buf.getvalue(), {"opening": opening, "closing": closing, "rows": rows, "currency": "JMD"}


ALL = {"a": layout_a, "b": layout_b, "c": layout_c}
