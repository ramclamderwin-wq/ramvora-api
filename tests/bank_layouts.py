"""Made-up statements in the layouts of common US and Canadian banks, for testing the statement reader.

Layout notes come from public descriptions of how these banks print statements (including
ZeraBooks' bank-statement-formats notes, CC BY 4.0). Every name, account number and amount here is
invented. Each builder returns (pdf bytes, answer key) where the key has the opening and closing
balance and every transaction as (date, money_out, money_in).

The statements are long enough to run over pages and carry the things that trip readers up:
descriptions over two lines, amounts inside descriptions, overdraft fees, balances below zero,
balances printed only on the last row of a day, checks side by side, section summaries.
"""
from __future__ import annotations

import io
import random
from datetime import date, timedelta
from decimal import Decimal

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

D = Decimal
PAYEES_OUT = ["Ferguson Supply", "Fleet Fuel Card", "Home Depot 4412", "Comcast Business", "City Water Dept",
              "Verizon Wireless", "Intuit Payroll", "State Farm Ins", "Amazon Mktp US", "Shell Oil 5741",
              "Office Depot 2210", "Uline Ship Supplies", "Staples 0091", "Pilot Travel 586", "Lowes 1842"]
PAYEES_IN = ["Customer Payment", "Square Inc Dep", "Stripe Transfer", "Mobile Deposit", "Zelle From A Client",
             "Shopify Payout", "Remote Online Deposit", "ACH Credit Homeowner"]


def _money(x: Decimal, sign: bool = False) -> str:
    s = f"{abs(x):,.2f}"
    return ("-" + s) if sign and x < 0 else s


def _rows(seed: int, start: date, n: int, opening: Decimal, *, overdraft: bool = False):
    """n transactions over a month: (date, kind, description, amount) with amount + for money in."""
    rnd = random.Random(seed)
    out = []
    day = start
    bal = opening
    for i in range(n):
        day = min(day + timedelta(days=rnd.choice([0, 0, 1, 1, 2])), start + timedelta(days=29))
        kind = rnd.choices(["in", "card", "ach", "check"], [3, 5, 3, 1])[0]
        if overdraft and i == n // 3:
            kind, amt = "ach", D("1932.56") + bal       # pushes the balance below zero
        elif kind == "in":
            amt = D(rnd.randint(15000, 480000)) / 100
        else:
            amt = D(rnd.randint(399, 125000 if kind != "card" else 30000)) / 100
        if kind == "in":
            desc = rnd.choice(PAYEES_IN) + f" Ref {rnd.randint(10000, 99999)}"
            out.append((day, "in", desc, amt))
            bal += amt
        else:
            desc = {"card": f"Card Purchase {day.month:02d}/{day.day:02d} {rnd.choice(PAYEES_OUT)}",
                    "ach": f"Orig CO Name:{rnd.choice(PAYEES_OUT)}",
                    "check": f"Check {rnd.randint(1001, 1999)}"}[kind]
            out.append((day, kind, desc, -amt))
            bal -= amt
            if overdraft and bal < 0 and not any(k == "fee" for _, k, _, _ in out):
                out.append((day, "fee", f"Overdraft Fee For A ${amt:,.2f} Item", D("-34.00")))
                bal -= D("34.00")
    out.sort(key=lambda r: r[0])
    return out


def _key(opening: Decimal, rows, card: bool = False):
    bal = opening
    for _, _, _, a in rows:
        bal = bal - a if card else bal + a
    txs = [(d.isoformat(), f"{-a:.2f}" if (a < 0) != card else None, f"{abs(a):.2f}" if (a > 0) != card else None)
           for d, _, _, a in rows]
    if card:
        txs = [(d.isoformat(), f"{-a:.2f}" if a < 0 else None, f"{a:.2f}" if a > 0 else None) for d, _, _, a in rows]
    return {"opening": f"{opening:.2f}", "closing": f"{bal:.2f}", "rows": txs}


class _Pages:
    def __init__(self, title: str, top: float = 740, bottom: float = 70):
        self.buf = io.BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=letter)
        self.title, self.top, self.bottom = title, top, bottom
        self.page = 1
        self.y = top
        self.on_new_page = None
        self._head()

    def _head(self):
        self.c.setFont("Helvetica", 8)
        self.c.drawString(40, 770, self.title)
        self.c.drawRightString(570, 770, f"Page {self.page}")
        self.c.setFont("Helvetica", 9)

    def need(self, h: float):
        if self.y - h < self.bottom:
            self.c.showPage()
            self.page += 1
            self.y = self.top
            self._head()
            if self.on_new_page:
                self.on_new_page()

    def text(self, x, s, right=False, bold=False, size=9):
        self.c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        (self.c.drawRightString if right else self.c.drawString)(x, self.y, s)
        self.c.setFont("Helvetica", 9)

    def down(self, h=13):
        self.y -= h

    def done(self) -> bytes:
        self.c.save()
        return self.buf.getvalue()


# ----------------------------------------------------------------------------- Chase-style

def chase_style(seed: int = 1, overdraft: bool = True):
    """Sectioned: summary with counts, one Amount column per section, ACH descriptions over two lines,
    checks paid by number, an overdraft fee naming the item, daily ending balance table."""
    start, opening = date(2026, 7, 1), D("1581.10")
    rows = _rows(seed, start, 42, opening, overdraft=overdraft)
    rows.append((date(2026, 7, 31), "fee", "Monthly Service Fee", D("-15.00")))
    key = _key(opening, rows)
    groups = {"Deposits and Additions": [r for r in rows if r[1] == "in"],
              "Checks Paid": [r for r in rows if r[1] == "check"],
              "ATM & Debit Card Withdrawals": [r for r in rows if r[1] == "card"],
              "Electronic Withdrawals": [r for r in rows if r[1] == "ach"],
              "Fees": [r for r in rows if r[1] == "fee"]}
    p = _Pages("Example Business Checking   July 01, 2026 through July 31, 2026   Account Number: 000000000004417")
    p.text(40, "CHECKING SUMMARY", bold=True); p.text(380, "INSTANCES"); p.text(470, "AMOUNT"); p.down(14)
    p.text(40, "Beginning Balance"); p.text(500, "$" + _money(opening), right=True); p.down()
    for name, rr in groups.items():
        total = sum((abs(r[3]) for r in rr), D("0"))
        p.text(40, name); p.text(400, str(len(rr)), right=True)
        p.text(500, ("" if name.startswith("Deposits") else "-") + _money(total), right=True); p.down()
    p.text(40, "Ending Balance"); p.text(400, str(len(rows)), right=True); p.text(500, _money(D(key["closing"]), sign=True), right=True)
    p.down(26)
    for name, rr in groups.items():
        if not rr:
            continue
        p.need(60)
        p.text(40, name.upper(), bold=True); p.down(14)
        heading = ["CHECK NO.", "DATE PAID", "AMOUNT"] if name == "Checks Paid" else ["DATE", "DESCRIPTION", "AMOUNT"]
        p.text(40, heading[0]); p.text(110 if name == "Checks Paid" else 90, heading[1]); p.text(540, heading[2]); p.down(14)
        p.on_new_page = lambda n=name, h=heading: (p.text(40, f"{n.upper()} (continued)", bold=True), p.down(14),
                                                    p.text(40, h[0]), p.text(90, h[1]), p.text(540, h[2]), p.down(14))
        for i, (d, kind, desc, a) in enumerate(rr):
            p.need(28)
            amount = ("$" if i == 0 else "") + _money(abs(a))
            if name == "Checks Paid":
                p.text(40, desc.split()[-1]); p.text(80, "^"); p.text(110, f"{d.month:02d}/{d.day:02d}")
            else:
                p.text(40, f"{d.month:02d}/{d.day:02d}"); p.text(90, desc + (" Desc Date:" + d.strftime("%y%m%d") if kind == "ach" else ""))
            p.text(570, amount, right=True); p.down()
            if kind == "ach":
                p.text(90, f"CO Entry Descr:Payment Sec:CCD Trace#:0210000{seed}{i:04d} Eed:{d.strftime('%y%m%d')}"); p.down()
        p.on_new_page = None
        p.text(90, f"Total {name}"); p.text(570, "$" + _money(sum((abs(r[3]) for r in rr), D("0"))), right=True); p.down(24)
    p.need(60)
    p.text(40, "DAILY ENDING BALANCE", bold=True); p.down(14); p.text(40, "DATE"); p.text(110, "AMOUNT"); p.down(14)
    bal = opening
    for d in sorted({r[0] for r in rows}):
        bal += sum(r[3] for r in rows if r[0] == d)
        p.need(14); p.text(40, f"{d.month:02d}/{d.day:02d}"); p.text(170, _money(bal, sign=True), right=True); p.down()
    return p.done(), key


# ----------------------------------------------------------------------------- Bank of America-style

def bofa_style(seed: int = 2):
    """Sections with signed amounts (withdrawals print -1,234.56), checks printed two to a line,
    service fees, daily ledger balances in three columns."""
    start, opening = date(2026, 9, 1), D("21406.90")
    rows = _rows(seed, start, 36, opening)
    rows += [(date(2026, 9, 9 + i * 3), "check", f"Check {3318 + i}", -D(f"{150 + 37 * i}.{10 + i:02d}")) for i in range(5)]
    rows.append((date(2026, 9, 30), "fee", "Monthly Fee Business Adv Fundamentals", D("-16.00")))
    rows.sort(key=lambda r: r[0])
    key = _key(opening, rows)
    dep = [r for r in rows if r[1] == "in"]
    wd = [r for r in rows if r[1] in ("card", "ach")]
    chk = [r for r in rows if r[1] == "check"]
    fee = [r for r in rows if r[1] == "fee"]
    p = _Pages("Your Business Advantage Fundamentals Banking   for September 1, 2026 to September 30, 2026   Account number: 0000 0000 7720")
    p.text(40, "Account summary", bold=True); p.down(14)
    p.text(40, "Beginning balance on September 1, 2026"); p.text(330, "$" + _money(opening), right=True); p.down()
    for label, rr in (("Deposits and other credits", dep), ("Withdrawals and other debits", wd), ("Checks", chk), ("Service fees", fee)):
        total = sum((r[3] for r in rr), D("0"))
        p.text(40, label); p.text(330, _money(total, sign=True), right=True); p.down()
    p.text(40, "Ending balance on September 30, 2026"); p.text(330, "$" + _money(D(key["closing"])), right=True); p.down()
    p.text(380, f"# of deposits/credits: {len(dep)}"); p.down(26)
    for label, rr in (("Deposits and other credits", dep), ("Withdrawals and other debits", wd)):
        p.need(50)
        p.text(40, label, bold=True); p.down(14); p.text(40, "Date"); p.text(100, "Description"); p.text(530, "Amount"); p.down(14)
        p.on_new_page = lambda l=label: (p.text(40, f"{l} - continued", bold=True), p.down(14),
                                         p.text(40, "Date"), p.text(100, "Description"), p.text(530, "Amount"), p.down(14))
        for d, kind, desc, a in rr:
            p.need(14)
            p.text(40, d.strftime("%m/%d/%y")); p.text(100, desc.replace("Orig CO Name:", "") + (" Des:Ach Pmt ID:XXXXX4471 Indn:Example Co" if kind == "ach" else ""))
            p.text(570, _money(a, sign=True), right=True); p.down()
        p.on_new_page = None
        p.text(100, f"Total {label.lower()}"); p.text(570, "$" + _money(sum((r[3] for r in rr), D("0")), sign=True), right=True); p.down(24)
    p.need(80)
    p.text(40, "Checks", bold=True); p.down(14)
    for x in (40, 310):
        p.text(x, "Date"); p.text(x + 60, "Check #"); p.text(x + 200, "Amount", right=True)
    p.down(14)
    for i in range(0, len(chk), 2):
        for x, r in zip((40, 310), chk[i:i + 2]):
            p.text(x, r[0].strftime("%m/%d/%y")); p.text(x + 60, r[2].split()[-1]); p.text(x + 200, _money(r[3], sign=True), right=True)
        p.down()
    p.text(40, "Total checks"); p.text(570, "-$" + _money(sum((abs(r[3]) for r in chk), D("0"))), right=True); p.down(24)
    p.need(50)
    p.text(40, "Service fees", bold=True); p.down(14); p.text(40, "Date"); p.text(100, "Transaction description"); p.text(530, "Amount"); p.down(14)
    for d, _, desc, a in fee:
        p.text(40, d.strftime("%m/%d/%y")); p.text(100, desc); p.text(570, _money(a, sign=True), right=True); p.down()
    p.down(14); p.need(60)
    p.text(40, "Daily ledger balances", bold=True); p.down(14)
    for x in (40, 220, 400):
        p.text(x, "Date"); p.text(x + 120, "Balance ($)", right=True)
    p.down(14)
    bal, days = opening, sorted({r[0] for r in rows})
    balances = []
    for d in days:
        bal += sum(r[3] for r in rows if r[0] == d)
        balances.append((d, bal))
    for i in range(0, len(balances), 3):
        p.need(14)
        for x, (d, b) in zip((40, 220, 400), balances[i:i + 3]):
            p.text(x, d.strftime("%m/%d")); p.text(x + 120, _money(b, sign=True), right=True)
        p.down()
    return p.done(), key


# ----------------------------------------------------------------------------- Wells Fargo-style

def wells_style(seed: int = 3):
    """One table: Date, Check Number, Description, Deposits/Credits, Withdrawals/Debits, Ending daily
    balance (only on the last row of each day); headers over two lines; descriptions over two lines;
    M/D dates; the balance goes below zero for a few days."""
    start, opening = date(2026, 8, 1), D("318.44")
    rows = _rows(seed, start, 40, opening, overdraft=True)
    key = _key(opening, rows)
    p = _Pages("Business Checking   Statement period activity summary   August 1, 2026 - August 31, 2026   Account number: 0000000965")
    tin = sum((r[3] for r in rows if r[3] > 0), D("0")); tout = sum((-r[3] for r in rows if r[3] < 0), D("0"))
    p.text(40, "Activity summary", bold=True); p.down(14)
    p.text(40, "Beginning balance on 8/1"); p.text(300, "$" + _money(opening), right=True); p.down()
    p.text(40, "Deposits/Credits"); p.text(300, _money(tin), right=True); p.down()
    p.text(40, "Withdrawals/Debits"); p.text(300, "- " + _money(tout), right=True); p.down()
    p.text(40, "Ending balance on 8/31"); p.text(300, ("-$" if D(key["closing"]) < 0 else "$") + _money(D(key["closing"])), right=True); p.down(26)

    def head():
        p.text(40, "Transaction history", bold=True); p.down(14)
        p.text(80, "Check"); p.text(395, "Deposits/"); p.text(455, "Withdrawals/"); p.text(575, "Ending daily", right=True); p.down(10)
        p.text(40, "Date"); p.text(80, "Number"); p.text(130, "Description"); p.text(395, "Credits"); p.text(455, "Debits"); p.text(575, "balance", right=True); p.down(14)
    head()
    p.on_new_page = head
    bal = opening
    for i, (d, kind, desc, a) in enumerate(rows):
        p.need(28)
        bal += a
        last_of_day = i + 1 == len(rows) or rows[i + 1][0] != d
        p.text(40, f"{d.month}/{d.day}")
        if kind == "check":
            p.text(80, desc.split()[-1]); desc = "Check"
        p.text(130, desc[:44])
        p.text(435 if a > 0 else 505, _money(a), right=True)
        if last_of_day:
            p.text(575, _money(bal, sign=True), right=True)
        p.down(11)
        if kind in ("ach", "in"):
            p.text(130, f"Ref # {seed}{i:05d} Example Business Co"); p.down(13)
        else:
            p.down(2)
    p.on_new_page = None
    p.need(30)
    p.text(40, "Ending balance on 8/31"); p.text(575, _money(bal, sign=True), right=True); p.down()
    p.text(40, "Totals"); p.text(435, "$" + _money(tin), right=True); p.text(505, "$" + _money(tout), right=True)
    return p.done(), key


# ----------------------------------------------------------------------------- RBC-style (Canada)

def rbc_style(seed: int = 4):
    """Date (day and short month, only on the first row of a day), Description, Cheques & Debits,
    Deposits & Credits, Balance (only on the last row of a day); 'Opening balance' as the first row."""
    start, opening = date(2026, 8, 1), D("2140.33")
    rows = _rows(seed, start, 38, opening)
    key = _key(opening, rows)
    p = _Pages("Business Account Statement   From August 1, 2026 to August 31, 2026   Account number: 01234 100-123-4")
    p.text(40, "Summary of account activity", bold=True); p.down(14)
    p.text(40, "Opening balance on August 1, 2026"); p.text(330, "$" + _money(opening), right=True); p.down()
    p.text(40, "Total deposits & credits (%d)" % sum(1 for r in rows if r[3] > 0)); p.text(330, "+ " + _money(sum((r[3] for r in rows if r[3] > 0), D("0"))), right=True); p.down()
    p.text(40, "Total cheques & debits (%d)" % sum(1 for r in rows if r[3] < 0)); p.text(330, "- " + _money(sum((-r[3] for r in rows if r[3] < 0), D("0"))), right=True); p.down()
    p.text(40, "Closing balance on August 31, 2026"); p.text(330, "= $" + _money(D(key["closing"])), right=True); p.down(26)

    def head():
        p.text(40, "Account Activity Details", bold=True); p.down(14)
        p.text(40, "Date"); p.text(100, "Description"); p.text(320, "Cheques & Debits ($)"); p.text(420, "Deposits & Credits ($)"); p.text(590, "Balance ($)", right=True); p.down(14)
    head()
    p.on_new_page = head
    p.text(40, "01 Aug"); p.text(100, "Opening balance"); p.text(590, _money(opening), right=True); p.down()
    bal, prev = opening, None
    for i, (d, kind, desc, a) in enumerate(rows):
        p.need(14)
        bal += a
        if d != prev:
            p.text(40, d.strftime("%d %b"))
        prev = d
        p.text(100, desc.replace("Check", "Cheque - ")[:46])
        p.text(405 if a < 0 else 505, _money(a), right=True)
        if i + 1 == len(rows) or rows[i + 1][0] != d:
            p.text(590, _money(bal, sign=True), right=True)
        p.down()
    p.on_new_page = None
    p.text(100, "Closing balance"); p.text(590, _money(bal, sign=True), right=True)
    return p.done(), key


# ----------------------------------------------------------------------------- Capital One-style card

def card_style(seed: int = 5):
    """Credit card: Trans Date, Post Date, Description, Amount; payments print '- $3,846.20'; an
    interest charge calculation table and a year-to-date fee/interest box that look like charges."""
    start, previous = date(2026, 9, 1), D("3846.20")
    rnd = random.Random(seed)
    rows = [(date(2026, 9, 2), "pay", "CAPITAL ONE MOBILE PYMT", -previous)]
    d = start
    for i in range(30):
        d = min(d + timedelta(days=rnd.choice([0, 1, 1, 2])), date(2026, 9, 30))
        rows.append((d, "chg", rnd.choice(PAYEES_OUT).upper() + " ANYTOWN CA", D(rnd.randint(399, 90000)) / 100))
    rows.append((date(2026, 9, 18), "ref", "AMAZON MKTP US REFUND", D("-45.67")))
    rows.sort(key=lambda r: r[0])
    new = previous + sum((r[3] for r in rows), D("0"))
    key = {"opening": f"{previous:.2f}", "closing": f"{new:.2f}",
           "rows": [(r[0].isoformat(), f"{r[3]:.2f}" if r[3] > 0 else None, f"{-r[3]:.2f}" if r[3] < 0 else None) for r in rows]}
    p = _Pages("Spark Business Card   Sep 01, 2026 - Sep 30, 2026   30 days in Billing Cycle   Account ending in 6102")
    p.text(40, "Payment Information", bold=True); p.down(14)
    p.text(40, "New Balance"); p.text(300, "$" + _money(new), right=True); p.down()
    p.text(40, "Minimum Payment Due"); p.text(300, "$" + _money(max(D("25.00"), (new / 50).quantize(D("0.01")))), right=True); p.down()
    p.text(40, "Due Date"); p.text(300, "Oct 25, 2026", right=True); p.down(22)
    p.text(40, "Account Summary", bold=True); p.down(14)
    pays = sum((-r[3] for r in rows if r[3] < 0), D("0")); chg = sum((r[3] for r in rows if r[3] > 0), D("0"))
    for label, v in (("Previous Balance", "$" + _money(previous)), ("Payments", "- $" + _money(pays)), ("Other Credits", "- $0.00"),
                     ("Transactions", "+ $" + _money(chg)), ("Fees Charged", "+ $0.00"), ("Interest Charged", "+ $0.00"),
                     ("New Balance", "= $" + _money(new)), ("Credit Limit", "$15,000.00"), ("Available Credit", "$" + _money(D("15000") - new))):
        p.text(40, label); p.text(300, v, right=True); p.down()
    p.down(14)

    def head():
        p.text(40, "Transactions", bold=True); p.down(14)
        p.text(40, "Trans Date"); p.text(100, "Post Date"); p.text(160, "Description"); p.text(565, "Amount", right=True); p.down(14)
    head()
    p.on_new_page = head
    for dd, kind, desc, a in rows:
        p.need(14)
        post = dd + timedelta(days=1)
        p.text(40, dd.strftime("%b %-d")); p.text(100, post.strftime("%b %-d")); p.text(160, desc)
        p.text(565, ("- $" if a < 0 else "$") + _money(a), right=True); p.down()
    p.on_new_page = None
    p.text(160, f"Total Transactions for This Period"); p.text(565, "$" + _money(chg), right=True); p.down(26)
    p.need(110)
    p.text(40, "Total Fees Charged This Period"); p.text(565, "$0.00", right=True); p.down()
    p.text(40, "Total Interest Charged This Period"); p.text(565, "$0.00", right=True); p.down(20)
    p.text(40, "Totals Year-to-Date", bold=True); p.down(14)
    p.text(40, "Total fees charged in 2026"); p.text(565, "$39.00", right=True); p.down()
    p.text(40, "Total interest charged in 2026"); p.text(565, "$112.48", right=True); p.down(20)
    p.text(40, "Interest Charge Calculation", bold=True); p.down(14)
    p.text(40, "Type of Balance"); p.text(250, "Annual Percentage Rate (APR)"); p.text(420, "Balance Subject to Interest Rate"); p.text(565, "Interest Charge", right=True); p.down(14)
    p.text(40, "Purchases"); p.text(250, "24.99% D"); p.text(500, "$0.00", right=True); p.text(565, "$0.00", right=True); p.down()
    p.text(40, "Cash Advances"); p.text(250, "29.99% D"); p.text(500, "$0.00", right=True); p.text(565, "$0.00", right=True); p.down()
    return p.done(), key


# ----------------------------------------------------------------------------- TD-style (Canada)

def td_style(seed: int = 6):
    """Description first, then Cheque/Debit, Deposit/Credit, the date (AUG03) and the balance;
    'BALANCE FORWARD' as the first row; the balance only on the last row of a day."""
    start, opening = date(2026, 8, 1), D("3105.60")
    rows = _rows(seed, start, 34, opening)
    rows.append((date(2026, 8, 31), "fee", "ACCOUNT FEE", D("-4.95")))
    key = _key(opening, rows)
    p = _Pages("Business Chequing Account   Statement From - AUG 01/26 to AUG 31/26   Account 0000-5551234")

    def head():
        p.text(40, "DESCRIPTION"); p.text(290, "CHEQUE/DEBIT"); p.text(380, "DEPOSIT/CREDIT"); p.text(480, "DATE"); p.text(575, "BALANCE", right=True); p.down(14)
    head()
    p.on_new_page = head
    p.text(40, "BALANCE FORWARD"); p.text(480, "AUG01"); p.text(575, _money(opening), right=True); p.down()
    bal = opening
    for i, (d, kind, desc, a) in enumerate(rows):
        p.need(14)
        bal += a
        p.text(40, desc.upper()[:40])
        p.text(350 if a < 0 else 450, _money(a), right=True)
        p.text(480, d.strftime("%b%d").upper())
        if i + 1 == len(rows) or rows[i + 1][0] != d:
            p.text(575, _money(bal, sign=True), right=True)
        p.down()
    p.on_new_page = None
    p.text(40, "CLOSING BALANCE"); p.text(480, "AUG31"); p.text(575, _money(bal, sign=True), right=True)
    return p.done(), key


ALL = {"chase": chase_style, "bofa": bofa_style, "wells": wells_style, "rbc": rbc_style, "card": card_style, "td": td_style}
