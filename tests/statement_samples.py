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
    ("2026-11-02", "POS PURCHASE CORNER MARKET", "245.60", None),
    ("2026-11-03", "SALARY DEPOSIT ACME LTD", None, "8,500.00".replace(",", "")),
    ("2026-11-05", "ATM WITHDRAWAL", "500.00", None),
    ("2026-11-13", "TRANSFER TO SAVINGS", "1000.00", None),
    ("2026-11-14", "INTEREST", None, "1.25"),
    ("2026-11-21", "CHEQUE 000123", "1250.00", None),
    ("2026-11-28", "ONLINE PAYMENT CITY POWER", "310.40", None),
]


def layout_a(currency: str = "CAD") -> tuple[bytes, dict]:
    """Debit / Credit / Balance columns, dd/mm/yyyy dates, a currency code in the header, opening and closing lines."""
    opening = "3200.00"
    rows, closing = _key(opening, ROWS_A)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica-Bold", 13); c.drawString(50, 750, "Harbor Commercial Bank")
    c.setFont("Helvetica", 9)
    c.drawString(50, 735, "Account Statement  ·  Account No: XXXX-1234  ·  Currency: " + currency)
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
    return buf.getvalue(), {"opening": opening, "closing": closing, "rows": rows, "currency": currency}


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
    ("2026-12-28", "DIRECT DEBIT CITY ELECTRIC ACCOUNT 55120", "8450.00", None),
    ("2026-12-30", "INWARD TRANSFER FROM CLIENT HOLDINGS", None, "45000.00"),
    ("2027-01-02", "POS CORNER FOOD STORES HIGH STREET", "3215.75", None),
    ("2027-01-04", "SERVICE CHARGE", "150.00", None),
]


def layout_c() -> tuple[bytes, dict]:
    """Withdrawals / Deposits / Balance, 'dd Mon' dates crossing the new year, descriptions that wrap
    onto a second line, 'Balance brought forward', GBP."""
    opening = "12000.00"
    rows, closing = _key(opening, ROWS_C)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica-Bold", 13); c.drawString(50, 750, "Northern Savings Bank")
    c.setFont("Helvetica", 9)
    c.drawString(50, 735, "Savings Account   GBP   Statement date 05 Jan 2027")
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
    return buf.getvalue(), {"opening": opening, "closing": closing, "rows": rows, "currency": "GBP"}


# Layout D looks like a large US bank's statement (all names and numbers invented): money in and
# money out are printed in separate sections, so dates are not in order and the period crosses the
# new year; month and day are drawn apart ("Jan" "3"); a description continues on the next line; a
# "Balance Summary" table of end-of-day balances follows the transactions; the small print uses the
# words "withdrawals", "credits", "balance", "credit limit" and "minimum payment" in sentences.
ROWS_D_IN = [
    ("2026-12-18", "Zelle Instant PMT From A SAMPLE PERSON", None, "60.00"),
    ("2026-12-29", "Electronic Deposit From Sample Shop LLC", None, "30.00"),
    ("2027-01-03", "Zelle Instant PMT From B EXAMPLE On 01/02/27 PMT ID=TESTREF1", None, "100.00"),
    ("2027-01-11", "ATM Deposit MAIN ST BRANCH", None, "400.00"),
]
ROWS_D_CARD = [
    ("2026-12-20", "Debit Purchase - VISA On 121826 CORNER CAFE", "12.50", None),
    ("2027-01-05", "Debit Purchase - VISA On 010327 GROCERY MART", "83.00", None),
]
ROWS_D_OTHER = [
    ("2026-12-22", "Mobile Banking Payment To Credit Card ending 1111", "150.00", None),
    ("2027-01-09", "Mobile Banking Payment To Credit Card ending 1111", "150.00", None),
]


def _us_day(c, x, y, iso, split=False):
    mon = {"12": "Dec", "01": "Jan"}[iso[5:7]]
    if split:                                   # month and day drawn as separate words
        c.drawString(x, y, mon); c.drawString(x + 24, y, str(int(iso[8:10])))
    else:
        c.drawString(x, y, f"{mon} {int(iso[8:10])}")


def layout_d() -> tuple[bytes, dict]:
    opening = "50.00"
    printed = ROWS_D_IN + ROWS_D_CARD + ROWS_D_OTHER
    rows, closing = _key(opening, printed)
    for r in rows:
        r["balance"] = None
    total_in = sum(D(r[3]) for r in ROWS_D_IN)
    total_card = sum(D(r[2]) for r in ROWS_D_CARD)
    total_other = sum(D(r[2]) for r in ROWS_D_OTHER)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    # Page 1: address block on the left, statement period stacked on the right, small print.
    c.setFont("Helvetica", 9)
    c.drawString(72, 740, "Example National Bank"); c.drawString(520, 740, "Statement Period:")
    c.drawString(72, 728, "PO Box 0000")
    c.drawString(540, 716, "Dec 15, 2026")
    c.drawString(72, 704, "A SAMPLE CUSTOMER"); c.drawString(560, 704, "through")
    c.drawString(72, 692, "1 EXAMPLE ROAD"); c.drawString(540, 692, "Jan 13, 2027")
    small = ["Subtract from your register balance any checks, withdrawals or other debits that appear here.",
             "Add to your register balance any deposits or other credits that appear on your statement.",
             "We can apply any unpaid amount against your credit limit on your reserve line.",
             "Minimum payment rules for reserve lines and how your new balance is figured are in your agreement."]
    for i, t in enumerate(small):
        c.drawString(56, 640 - 12 * i, t)
    c.showPage()
    # Page 2: summary, then the sections.
    c.setFont("Helvetica", 9)
    y = 740
    c.drawString(20, y, "Account Summary"); y -= 13
    c.drawString(20, y, "Beginning Balance on Dec 15"); c.drawString(193, y, "$"); c.drawRightString(300, y, _money(opening)); y -= 13
    c.drawString(20, y, "Deposits / Credits"); c.drawRightString(300, y, _money(total_in)); y -= 13
    c.drawString(20, y, "Card Withdrawals"); c.drawRightString(300, y, _money(total_card) + "-"); y -= 13
    c.drawString(20, y, "Other Withdrawals"); c.drawRightString(300, y, _money(total_other) + "-"); y -= 13
    c.drawString(20, y, "Ending Balance on Jan 13, 2027 $"); c.drawRightString(300, y, _money(closing)); y -= 22

    def section(title, rows_, signed, y):
        c.drawString(20, y, title); y -= 13
        c.drawString(20, y, "Date"); c.drawString(56, y, "Description of Transaction"); c.drawString(409, y, "Ref Number")
        c.drawString(557, y, "Amount"); y -= 13
        for n, (day, desc, o, i) in enumerate(rows_):
            _us_day(c, 20, y, day, split=day.endswith("-03") or day.endswith("-09"))
            first = desc.split(" On 01/02/27")[0]
            c.drawString(70, y, first)
            if n == 0:
                c.drawString(495, y, "$")
            c.drawRightString(590, y, _money(o or i) + ("-" if signed else ""))
            if " On 01/02/27" in desc:
                y -= 12
                c.drawString(70, y, "On 01/02/27 PMT ID=TESTREF1")
            y -= 13
        total = sum(D(r[2] or r[3]) for r in rows_)
        c.drawString(351, y, "Total " + title); c.drawString(495, y, "$"); c.drawRightString(590, y, _money(total) + ("-" if signed else ""))
        return y - 20

    y = section("Deposits / Credits", ROWS_D_IN, False, y)
    y = section("Card Withdrawals", ROWS_D_CARD, True, y)
    y = section("Other Withdrawals", ROWS_D_OTHER, True, y)
    c.drawString(20, y, "Balance Summary"); y -= 13
    for x in (20, 207, 394):
        c.drawString(x, y, "Date"); c.drawString(x + 95, y, "Ending Balance")
    y -= 13
    for a, b, cc in ((("Dec 18", "110.00"), ("Dec 29", "27.50"), ("Jan 5", "44.50")),
                     (("Dec 20", "97.50"), ("Jan 3", "127.50"), ("Jan 9", "-105.50")),
                     (("Dec 22", "-52.50"), ("Jan 11", "294.50"), None)):
        for x, cell in zip((20, 207, 394), (a, b, cc)):
            if cell:
                c.drawString(x, y, cell[0]); c.drawRightString(x + 160, y, cell[1])
        y -= 13
    c.drawString(35, y, "Balances only appear for days reflecting change.")
    c.save()
    return buf.getvalue(), {"opening": opening, "closing": closing, "rows": rows, "currency": None,
                            "period": ("2026-12-15", "2027-01-13")}



# Layout US: a plain US checking statement (invented): month-first dates, USD with $ signs,
# Withdrawals / Deposits / Balance columns, beginning and ending balance lines.
ROWS_US = [
    ("2026-11-02", "POS PURCHASE OFFICE SUPPLY CO", "245.60", None),
    ("2026-11-03", "DIRECT DEPOSIT ACME PAYROLL", None, "4500.00"),
    ("2026-11-05", "ATM WITHDRAWAL MAIN ST", "200.00", None),
    ("2026-11-12", "ONLINE TRANSFER TO SAVINGS", "1000.00", None),
    ("2026-11-14", "INTEREST PAYMENT", None, "1.25"),
    ("2026-11-19", "CHECK 1043", "850.00", None),
    ("2026-11-26", "ONLINE PAYMENT CITY POWER", "132.40", None),
]


def layout_us() -> tuple[bytes, dict]:
    """US checking statement: mm/dd/yyyy dates, USD, Withdrawals / Deposits / Balance."""
    opening = "2400.00"
    rows, closing = _key(opening, ROWS_US)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica-Bold", 13); c.drawString(50, 750, "Main Street Bank")
    c.setFont("Helvetica", 9)
    c.drawString(50, 735, "Business Checking  ·  Account ending 4821  ·  USD")
    c.drawString(50, 722, "Statement Period: 11/01/2026 to 11/30/2026")
    y = 695
    c.setFont("Helvetica-Bold", 9)
    for x, t in ((50, "Date"), (120, "Description"), (350, "Withdrawals"), (440, "Deposits"), (520, "Balance")):
        c.drawString(x, y, t)
    c.setFont("Helvetica", 9)
    y -= 16
    c.drawString(50, y, "11/01/2026"); c.drawString(120, y, "Beginning Balance"); c.drawRightString(560, y, "$" + _money(opening))
    for r in rows:
        y -= 15
        d = r["date"]; c.drawString(50, y, f"{d[5:7]}/{d[8:10]}/{d[0:4]}")
        c.drawString(120, y, r["description"])
        if r["money_out"]: c.drawRightString(400, y, "$" + _money(r["money_out"]))
        if r["money_in"]: c.drawRightString(480, y, "$" + _money(r["money_in"]))
        c.drawRightString(560, y, "$" + _money(r["balance"]))
    y -= 18
    c.drawString(120, y, "Ending Balance"); c.drawRightString(560, y, "$" + _money(closing))
    c.drawString(50, 60, "Page 1 of 1")
    c.save()
    return buf.getvalue(), {"opening": opening, "closing": closing, "rows": rows, "currency": "USD"}


ALL = {"a": layout_a, "b": layout_b, "c": layout_c, "d": layout_d, "us": layout_us}


# Layout E: a credit card statement (invented). The balance is what is owed: purchases raise it,
# payments lower it. "New balance" has its amount on the line below; "Payments and credits" is a
# section title; payments carry a minus, purchases do not.
ROWS_E_PAY = [("2026-11-20", "ONLINE PAYMENT THANK YOU", "300.00")]
ROWS_E_BUY = [("2026-11-05", "SEASIDE HOTEL EXAMPLE TOWN", "640.25"),
              ("2026-11-12", "SCOOTER RENTALS EXAMPLE", "85.00")]


def card_statement() -> tuple[bytes, dict]:
    previous = D("120.00")
    paid = sum(D(r[2]) for r in ROWS_E_PAY)
    bought = sum(D(r[2]) for r in ROWS_E_BUY)
    new = previous + bought - paid
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica", 9)
    c.drawString(40, 750, "A Sample Cardholder"); c.drawString(485, 750, "Example Rewards Card")
    c.drawString(484, 738, "Nov 3 – Dec 2, 2026")
    c.drawString(40, 715, "New balance as of Dec 2, 2026"); c.drawString(224, 715, "Balance breakdown")
    c.drawString(40, 703, "$" + _money(new)); c.drawString(224, 703, "Previous balance"); c.drawRightString(570, 703, "$" + _money(previous))
    c.drawString(224, 691, "Payments and credits"); c.drawRightString(570, 691, "-$" + _money(paid))
    c.drawString(224, 679, "Purchases"); c.drawRightString(570, 679, "$" + _money(bought))
    c.drawString(40, 660, "Minimum payment due"); c.drawString(224, 660, "Payment information")
    c.drawString(40, 648, "$35.00"); c.drawString(223, 648, "Credit limit"); c.drawRightString(570, 648, "$5,000.00")
    y = 610
    c.drawString(41, y, "Payments and credits"); y -= 13
    c.drawString(40, y, "Date"); c.drawString(223, y, "Description"); c.drawString(535, y, "Amount"); y -= 13
    for day, desc, amt in ROWS_E_PAY:
        c.drawString(40, y, _long(day)); c.drawString(223, y, desc); c.drawRightString(570, y, "-$" + _money(amt)); y -= 13
    c.drawString(40, y, "Total payments and credits in this period"); c.drawRightString(570, y, "-$" + _money(paid)); y -= 22
    c.drawString(40, y, "Transactions"); y -= 13
    c.drawString(40, y, "Date"); c.drawString(223, y, "Description"); c.drawString(535, y, "Amount"); y -= 13
    for day, desc, amt in ROWS_E_BUY:
        c.drawString(40, y, _long(day)); c.drawString(223, y, desc); c.drawRightString(570, y, "$" + _money(amt)); y -= 13
    c.drawString(40, y, "Total new charges in this period"); c.drawRightString(570, y, "$" + _money(bought))
    c.save()
    rows = ([{"date": d, "description": t, "money_out": None, "money_in": a, "balance": None} for d, t, a in ROWS_E_PAY]
            + [{"date": d, "description": t, "money_out": a, "money_in": None, "balance": None} for d, t, a in ROWS_E_BUY])
    return buf.getvalue(), {"opening": f"{previous:.2f}", "closing": f"{new:.2f}", "rows": rows,
                            "period": ("2026-11-03", "2026-12-02")}


def _long(iso):
    mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][int(iso[5:7]) - 1]
    return f"{mon} {int(iso[8:10])}, {iso[:4]}"


# An online-banking export (owner's real file, 2026-12-08): a row number before each date, the bank's
# transaction code glued to the description, a Reference column, "0.00" in the empty Debit / Credit
# column, a long row whose amounts wrap to the next line, two pages, no balances at all, and a
# "TOTAL MOVEMENTS" line at the end. Day-first dates. Every name and number here is made up.
ROWS_NUMBERED = [
    ("2026-05-05", "404167IFT OUT BB SAMPLE PAYEE ONE AND TWO 10900001", "1250.00", None, True),
    ("2026-05-05", "401097Outgoing ACH IFT TRF Char", "1.50", None, False),
    ("2026-05-08", "401117CORPORATE PAYMENT COMMISSION", "1.00", None, False),
    ("2026-05-08", "406264Staff wages May", "700.00", None, False),
    ("2026-05-15", "804155ACH INC BB Example Client A 10900002", None, "2600.00", False),
    ("2026-05-23", "806260Parcel 18001", None, "1526.24", False),
    ("2026-05-31", "401154Mthly Account Service Fee", "4.00", None, False),
    ("2026-06-08", "406264Office rent June", "1200.00", None, False),
    ("2026-06-12", "804168IFT INC BB Example Client B 10900003", None, "2000.00", False),
]


def numbered_export(total_out: str | None = None) -> tuple[bytes, dict]:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    cols = ((60, "No."), (100, "Date"), (150, "Type"), (210, "Description"), (358, "Reference"), (489, "Debits"), (587, "Credits"))

    def head(page):
        c.setFont("Helvetica-Bold", 10); c.drawString(47, 760, "EXAMPLE BANK / Business Online")
        c.setFont("Helvetica", 9)
        c.drawRightString(600, 760, "Date:   01/10/26"); c.drawRightString(600, 748, f"Page:   {page}")
        c.drawString(47, 735, "Customer: EXAMPLE COMPANY LTD")
        c.drawString(47, 722, "Account:    0000000000          Chequing Account")
        c.drawString(47, 709, "Currency:   USD")
        c.setFont("Helvetica-Bold", 9)
        for x, t in cols:
            c.drawString(x, 685, t)
        c.setFont("Helvetica", 7.5)
        return 668

    y = head(1)
    tout = tin = D("0")
    rows = []
    for n, (day, desc, o, i, wrap) in enumerate(ROWS_NUMBERED):
        if n == 6:
            c.drawString(200, 50, "Example Bank 2026 / All rights reserved"); c.showPage(); y = head(2)
        c.drawRightString(70, y, str(n)); c.drawString(92, y, f"{day[8:10]}/{day[5:7]}/{day[0:4]}")
        c.drawString(150, y, desc)
        if wrap:
            y -= 12
        c.drawRightString(413, y, "0")
        c.drawRightString(520, y, _money(o or "0")); c.drawRightString(614, y, _money(i or "0"))
        y -= 14
        tout += D(o or "0"); tin += D(i or "0")
        clean = desc[6:].replace("  ", " ")
        rows.append({"date": day, "description": clean, "money_out": o, "money_in": i, "balance": None})
    c.drawString(200, y - 10, "TOTAL MOVEMENTS")
    c.drawRightString(520, y - 10, _money(total_out or tout)); c.drawRightString(614, y - 10, _money(tin))
    c.drawString(200, 50, "Example Bank 2026 / All rights reserved")
    c.save()
    return buf.getvalue(), {"rows": rows, "total_out": f"{tout:.2f}", "total_in": f"{tin:.2f}", "currency": "USD"}


# Layout S: a sectioned US checking statement (invented). Money in and money out are in separate
# sections, each with one "AMOUNT" column and no running balance; checks paid start with the check
# number; a section carries on to the next page; dates have no year (the period gives it).
ROWS_S_IN = [("2024-01-02", "Remote Online Deposit 1", None, "27.99"),
             ("2024-01-02", "Zelle Payment From Example Person", None, "500.00"),
             ("2024-01-16", "Orig CO Name:Acme Payroll Direct Dep", None, "2150.00"),
             ("2024-01-30", "Remote Online Deposit 2", None, "310.00")]
ROWS_S_CHECKS = [("2024-01-05", "Check #1043", "120.00", None)]
ROWS_S_CARD = [("2024-01-03", "Card Purchase 01/02 Corner Hardware Anytown", "46.12", None),
               ("2024-01-09", "Card Purchase 01/08 Sunny Cafe Anytown", "12.75", None)]
ROWS_S_ELEC = [("2024-01-10", "Zelle Payment To Example Landlord", "1400.00", None),
               ("2024-01-22", "Online Transfer To Sav Account", "300.00", None)]
# Overdraft fees name the amount of the item that caused them: that amount is description, not the fee.
ROWS_S_FEES = [("2024-01-23", "Overdraft Fee For A $1,932.56 Item - Details: Orig CO Name:Example Lender", "34.00", None),
               ("2024-01-23", "Overdraft Fee For A $65.69 Item - Details: Orig CO Name:Example Shop", "34.00", None),
               ("2024-01-31", "Monthly Service Fee", "12.00", None)]


def layout_sections() -> tuple[bytes, dict]:
    opening = "2006.74"
    printed = ROWS_S_IN + ROWS_S_CHECKS + ROWS_S_CARD + ROWS_S_ELEC + ROWS_S_FEES
    rows, closing = _key(opening, printed)
    for r in rows:
        r["balance"] = None
    total = lambda rr, k: sum(D(r[k]) for r in rr)  # noqa: E731
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica", 9)
    c.drawString(40, 750, "Example Community Bank")
    c.drawString(380, 750, "December 30, 2023 through January 31, 2024")
    c.drawString(380, 738, "Account Number: 000000000001133")
    y = 700
    c.drawString(40, y, "CHECKING SUMMARY"); c.drawString(420, y, "AMOUNT"); y -= 14
    for label, value in (("Beginning Balance", "$" + _money(opening)),
                         ("Deposits and Additions", _money(total(ROWS_S_IN, 3))),
                         ("Checks Paid", "-" + _money(total(ROWS_S_CHECKS, 2))),
                         ("ATM & Debit Card Withdrawals", "-" + _money(total(ROWS_S_CARD, 2))),
                         ("Electronic Withdrawals", "-" + _money(total(ROWS_S_ELEC, 2))),
                         ("Fees", "-" + _money(total(ROWS_S_FEES, 2))),
                         ("Ending Balance", "$" + _money(closing))):
        c.drawString(40, y, label); c.drawRightString(470, y, value); y -= 14
    y -= 10

    def head(title, y, checks=False):
        c.drawString(40, y, title); y -= 14
        if checks:
            c.drawString(40, y, "CHECK NO."); c.drawString(110, y, "DESCRIPTION"); c.drawString(380, y, "DATE PAID")
        else:
            c.drawString(40, y, "DATE"); c.drawString(90, y, "DESCRIPTION")
        c.drawString(520, y, "AMOUNT")
        return y - 14

    def row(day, desc, amount, y, first=False):
        c.drawString(40, y, f"{day[5:7]}/{day[8:10]}"); c.drawString(90, y, desc)
        c.drawRightString(570, y, ("$" if first else "") + _money(amount))
        return y - 13

    y = head("*start*deposits and additions", y)
    for n, (day, desc, _, amt) in enumerate(ROWS_S_IN[:2]):
        y = row(day, desc, amt, y, first=n == 0)
    c.drawString(40, 60, "Page 1 of 2")
    c.showPage(); c.setFont("Helvetica", 9); y = 740
    y = head("DEPOSITS AND ADDITIONS (continued)", y)
    for day, desc, _, amt in ROWS_S_IN[2:]:
        y = row(day, desc, amt, y)
    c.drawString(90, y, "Total Deposits and Additions"); c.drawRightString(570, y, "$" + _money(total(ROWS_S_IN, 3))); y -= 22
    y = head("CHECKS PAID", y, checks=True)
    for day, desc, amt, _ in ROWS_S_CHECKS:
        c.drawString(40, y, desc.split("#")[1]); c.drawString(80, y, "^"); c.drawString(380, y, f"{day[5:7]}/{day[8:10]}")
        c.drawRightString(570, y, "$" + _money(amt)); y -= 13
    c.drawString(90, y, "Total Checks Paid"); c.drawRightString(570, y, "$" + _money(total(ROWS_S_CHECKS, 2))); y -= 22
    # Stray small numbers on the title's line, as the tester's March statement has (regression).
    c.drawString(560, y, "2 6 5")
    y = head("ATM & DEBIT CARD WITHDRAWALS", y)
    for n, (day, desc, amt, _) in enumerate(ROWS_S_CARD):
        y = row(day, desc, amt, y, first=n == 0)
    c.drawString(90, y, "Total ATM & Debit Card Withdrawals"); c.drawRightString(570, y, "$" + _money(total(ROWS_S_CARD, 2))); y -= 22
    y = head("ELECTRONIC WITHDRAWALS", y)
    for n, (day, desc, amt, _) in enumerate(ROWS_S_ELEC):
        y = row(day, desc, amt, y, first=n == 0)
    c.drawString(90, y, "Total Electronic Withdrawals"); c.drawRightString(570, y, "$" + _money(total(ROWS_S_ELEC, 2))); y -= 22
    y = head("FEES", y)
    for day, desc, amt, _ in ROWS_S_FEES:
        y = row(day, desc, amt, y, first=True)
    c.drawString(90, y, "Total Fees"); c.drawRightString(570, y, "$" + _money(total(ROWS_S_FEES, 2))); y -= 22
    c.drawString(40, y, "DAILY ENDING BALANCE"); y -= 14
    c.drawString(40, y, "DATE"); c.drawString(120, y, "AMOUNT"); y -= 14
    c.drawString(40, y, "01/02"); c.drawRightString(200, y, "2,534.73"); y -= 13
    c.drawString(40, y, "01/31"); c.drawRightString(200, y, "$" + _money(closing))
    c.drawString(40, 60, "Page 2 of 2")
    c.save()
    return buf.getvalue(), {"opening": opening, "closing": closing, "rows": rows, "currency": "USD",
                            "period": ("2023-12-30", "2024-01-31")}
