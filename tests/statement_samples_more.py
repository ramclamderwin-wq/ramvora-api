"""More made-up US bank and card statements (bookkeeper review 2026-12-22), with answer keys.
Every name and number is invented. Each function adds its PDF to FILES and its key to keys."""
import io
from decimal import Decimal as D

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

m = lambda x: f"{D(x):,.2f}"
keys: dict = {}
FILES: dict = {}


def _buf(name):
    FILES[name] = io.BytesIO()
    return FILES[name]


def card_two_dates():
    # Trans Date + Post Date, a reference number column, payment with a minus, refund with CR,
    # interest as a row, a summary box with + / - / =, year crossing with two-digit years.
    prev = D("1240.55")
    rows = [("2024-12-08", "12/08", "12/09", "SUNRISE HARDWARE #221 TUCSON AZ", "out", "212.40"),
            ("2024-12-14", "12/14", "12/16", "DESERT FUEL STOP 18 MESA AZ", "out", "61.87"),
            ("2024-12-20", "12/20", "12/20", "PAYMENT - THANK YOU", "in", "500.00"),
            ("2024-12-22", "12/22", "12/23", "OFFICE PAPER DEPOT 0412 PHOENIX AZ", "out", "338.13"),
            ("2024-12-28", "12/28", "12/30", "OFFICE PAPER DEPOT 0412 PHOENIX AZ", "in", "25.99"),
            ("2025-01-02", "01/02", "01/03", "CLOUDHOST SERVICES 800-555-0199 CA", "out", "200.00"),
            ("2025-01-05", "01/05", "01/05", "INTEREST CHARGE ON PURCHASES", "out", "14.22")]
    pay = sum(D(r[5]) for r in rows if r[4] == "in" and "PAYMENT" in r[3])
    cred = sum(D(r[5]) for r in rows if r[4] == "in" and "PAYMENT" not in r[3])
    buys = sum(D(r[5]) for r in rows if r[4] == "out" and "INTEREST" not in r[3])
    intr = D("14.22"); new = prev - pay - cred + buys + intr
    c = canvas.Canvas(_buf("card_two_dates"), pagesize=letter); c.setFont("Helvetica", 9)
    c.drawString(40, 750, "Canyon Ridge Business Card"); c.drawRightString(570, 750, "Account Number ending in 4417")
    c.drawString(40, 736, "Opening/Closing Date 12/06/24 - 01/05/25")
    y = 710; c.setFont("Helvetica-Bold", 9); c.drawString(330, y, "ACCOUNT SUMMARY"); c.setFont("Helvetica", 9)
    for lab, val in [("Previous Balance", f"${m(prev)}"), ("Payment, Credits", f"-${m(pay + cred)}"), ("Purchases", f"+${m(buys)}"),
                     ("Cash Advances", "$0.00"), ("Balance Transfers", "$0.00"), ("Fees Charged", "$0.00"),
                     ("Interest Charged", f"+${m(intr)}"), ("New Balance", f"${m(new)}")]:
        y -= 12; c.drawString(330, y, lab); c.drawRightString(570, y, val)
    c.drawString(40, 698, "Payment Due Date: 02/01/25"); c.drawString(40, 686, "Minimum Payment Due: $40.00")
    c.drawString(40, 674, "Credit Limit $10,000  Available Credit $8,458.82")
    y = 590; c.setFont("Helvetica-Bold", 9); c.drawString(40, y, "ACCOUNT ACTIVITY"); y -= 14
    for x, t in [(40, "Date of Transaction"), (130, "Post Date"), (190, "Merchant Name or Transaction Description"), (520, "$ Amount")]: c.drawString(x, y, t)
    c.setFont("Helvetica", 9)
    for iso, td, pd, desc, side, amt in rows:
        y -= 13; c.drawString(40, y, td); c.drawString(130, y, pd); c.drawString(190, y, desc)
        c.drawRightString(570, y, (f"-{m(amt)}" if "PAYMENT" in desc else f"{m(amt)} CR") if side == "in" else m(amt))
    c.save()
    keys["card_two_dates"] = {"card": True, "opening": f"{prev:.2f}", "closing": f"{new:.2f}",
                              "rows": [(r[0], r[5] if r[4] == "out" else None, r[5] if r[4] == "in" else None) for r in rows]}

def bank_sections():
    # Account summary printed beside the address, sections for deposits / withdrawals / checks / fees,
    # checks printed two per line, mm/dd/yy dates.
    opening = D("3402.17")
    dep = [("2024-12-02", "12/02/24", "MOBILE DEPOSIT REF 88211", "1,850.00"), ("2024-12-16", "12/16/24", "ACH CREDIT STRIPE TRANSFER ST-Q4T2", "2,360.00")]
    wd = [("2024-12-03", "12/03/24", "CHECKCARD 1202 SUNRISE HARDWARE TUCSON AZ", "412.33"),
          ("2024-12-09", "12/09/24", "ACH DEBIT ADP PAYROLL FEES", "86.50"),
          ("2024-12-19", "12/19/24", "ONLINE TRANSFER TO SAV ...7781", "1,500.00"),
          ("2024-12-27", "12/27/24", "CHECKCARD 1226 CLOUDHOST SERVICES CA", "188.62")]
    checks = [("2024-12-05", "12/05/24", "1041", "450.00"), ("2024-12-11", "12/11/24", "1042", "275.00"), ("2024-12-23", "12/23/24", "1044", "225.00")]
    fees = [("2024-12-31", "12/31/24", "MONTHLY MAINTENANCE FEE", "12.00")]
    tot = lambda rs, i=3: sum(D(r[i].replace(",", "")) for r in rs)
    din, dout, dch, dfee = tot(dep), tot(wd), tot(checks), tot(fees)
    closing = opening + din - dout - dch - dfee
    c = canvas.Canvas(_buf("bank_sections"), pagesize=letter); c.setFont("Helvetica", 9)
    c.drawString(40, 750, "Mesa Valley Bank, N.A."); c.drawRightString(570, 750, "Your Business Advantage Checking")
    c.drawString(40, 736, "for December 1, 2024 to December 31, 2024"); c.drawRightString(570, 736, "Account number: 0047 1182 9921")
    left = ["DESERT BLOOM DENTAL LLC", "22 E PALM LN", "PHOENIX AZ 85004", "", "Customer service: 1.800.555.0100"]
    right = [("Beginning balance on December 1, 2024", f"${m(opening)}"), ("Deposits and other credits", m(din)),
             ("Withdrawals and other debits", f"-{m(dout)}"), ("Checks", f"-{m(dch)}"), ("Service fees", f"-{m(dfee)}"),
             ("Ending balance on December 31, 2024", f"${m(closing)}")]
    y = 710
    c.setFont("Helvetica-Bold", 9); c.drawString(300, y + 12, "Account summary"); c.setFont("Helvetica", 9)
    for i in range(6):
        if i < len(left): c.drawString(40, y, left[i])
        c.drawString(300, y, right[i][0]); c.drawRightString(570, y, right[i][1]); y -= 12
    def section(title, rs, y, total_label):
        c.setFont("Helvetica-Bold", 9); c.drawString(40, y, title); c.setFont("Helvetica", 9); y -= 13
        c.drawString(40, y, "Date"); c.drawString(100, y, "Description"); c.drawRightString(570, y, "Amount"); y -= 13
        for r in rs:
            c.drawString(40, y, r[1]); c.drawString(100, y, r[2]); c.drawRightString(570, y, ("-" if title != "Deposits and other credits" else "") + r[3]); y -= 13
        c.drawString(100, y, total_label); c.drawRightString(570, y, ("-" if title != "Deposits and other credits" else "") + m(tot(rs))); return y - 22
    y = 600
    y = section("Deposits and other credits", dep, y, "Total deposits and other credits")
    y = section("Withdrawals and other debits", wd, y, "Total withdrawals and other debits")
    c.setFont("Helvetica-Bold", 9); c.drawString(40, y, "Checks"); c.setFont("Helvetica", 9); y -= 13
    for x in (40, 320):
        c.drawString(x, y, "Date"); c.drawString(x + 70, y, "Check #"); c.drawRightString(x + 250, y, "Amount")
    y -= 13
    for i in range(0, len(checks), 2):
        for j, x in enumerate((40, 320)):
            if i + j < len(checks):
                r = checks[i + j]; c.drawString(x, y, r[1]); c.drawString(x + 70, y, r[2]); c.drawRightString(x + 250, y, "-" + r[3])
        y -= 13
    c.drawString(40, y, "Total checks"); c.drawRightString(570, y, "-" + m(dch)); y -= 22
    y = section("Service fees", fees, y, "Total service fees")
    c.save()
    rows = [(r[0], None, r[3].replace(",", "")) for r in dep] + [(r[0], r[3].replace(",", ""), None) for r in wd] + \
           [(r[0], r[3].replace(",", ""), None) for r in checks] + [(r[0], r[3].replace(",", ""), None) for r in fees]
    keys["bank_sections"] = {"card": False, "opening": f"{opening:.2f}", "closing": f"{closing:.2f}", "rows": rows}

def running_balance():
    # Debits / Credits / Balance, "Beginning Balance" as the first row, descriptions that wrap, an
    # overdraft (negative balance), dates without year.
    opening = D("640.18")
    rows = [("2025-03-03", "03/03", "POS PURCHASE DESERT FUEL STOP", "MESA AZ CARD 4417", "88.40", None),
            ("2025-03-05", "03/05", "ACH DEBIT CITY OF PHOENIX UTIL", "WEB ID 9000123", "612.55", None),
            ("2025-03-05", "03/05", "OVERDRAFT ITEM FEE", "", "35.00", None),
            ("2025-03-07", "03/07", "DEPOSIT", "", None, "1,200.00"),
            ("2025-03-14", "03/14", "ZELLE PAYMENT FROM J SMITH", "CONF# 7R2KQ", None, "150.00"),
            ("2025-03-21", "03/21", "CHECK 2211", "", "300.00", None)]
    c = canvas.Canvas(_buf("running_balance"), pagesize=letter); c.setFont("Helvetica", 9)
    c.drawString(40, 750, "Pinecrest Federal Credit Union"); c.drawRightString(570, 750, "Statement Period: 03/01/2025 through 03/31/2025")
    c.drawString(40, 736, "BUSINESS CHECKING  Account 55-1180")
    y = 700
    for x, t in [(40, "Date"), (90, "Description")]: c.drawString(x, y, t)
    for x, t in [(400, "Debits"), (480, "Credits"), (570, "Balance")]: c.drawRightString(x, y, t)
    y -= 13; c.drawString(40, y, "03/01"); c.drawString(90, y, "Beginning Balance"); c.drawRightString(570, y, m(opening))
    bal = opening; key = []
    for iso, d, desc, more, out_, in_ in rows:
        bal = bal - D(out_ or "0") + D((in_ or "0").replace(",", ""))
        y -= 13; c.drawString(40, y, d); c.drawString(90, y, desc)
        if out_: c.drawRightString(400, y, m(out_))
        if in_: c.drawRightString(480, y, in_)
        c.drawRightString(570, y, f"{bal:,.2f}")
        if more: y -= 11; c.drawString(90, y, more)
        key.append((iso, out_, in_.replace(",", "") if in_ else None))
    y -= 13; c.drawString(40, y, "03/31"); c.drawString(90, y, "Ending Balance"); c.drawRightString(570, y, f"{bal:,.2f}")
    c.save()
    keys["running_balance"] = {"card": False, "opening": f"{opening:.2f}", "closing": f"{bal:.2f}", "rows": key}

def trailing_minus():
    # One Amount column with a trailing minus for money out, a Balance column, "DEC 03" dates.
    opening = D("12,480.00".replace(",", ""))
    rows = [("2025-12-03", "DEC 03", "WIRE IN ACME SUPPLY CO REFUND", "1,250.00"), ("2025-12-04", "DEC 04", "CARD PURCHASE OFFICE PAPER DEPOT", "77.19-"),
            ("2025-12-10", "DEC 10", "ACH PMT IRS USATAXPYMT", "2,400.00-"), ("2025-12-15", "DEC 15", "MERCHANT DEPOSIT BATCH 1215", "3,118.45"),
            ("2025-12-30", "DEC 30", "SERVICE CHARGE", "15.00-")]
    c = canvas.Canvas(_buf("trailing_minus"), pagesize=letter); c.setFont("Helvetica", 9)
    c.drawString(40, 750, "Sonoran Commerce Bank"); c.drawRightString(570, 750, "STATEMENT DATE 12/31/2025")
    c.drawString(40, 736, "PREVIOUS BALANCE 12/01/2025"); c.drawRightString(300, 736, m(opening))
    y = 700
    c.drawString(40, y, "DATE"); c.drawString(100, y, "DESCRIPTION"); c.drawRightString(470, y, "AMOUNT"); c.drawRightString(570, y, "BALANCE")
    bal = opening; key = []
    for iso, d, desc, amt in rows:
        v = D(amt.rstrip("-").replace(",", "")); bal = bal - v if amt.endswith("-") else bal + v
        y -= 13; c.drawString(40, y, d); c.drawString(100, y, desc); c.drawRightString(472 if amt.endswith("-") else 470, y, amt); c.drawRightString(570, y, f"{bal:,.2f}")
        key.append((iso, f"{v:.2f}" if amt.endswith("-") else None, None if amt.endswith("-") else f"{v:.2f}"))
    y -= 20; c.drawString(40, y, "NEW BALANCE 12/31/2025"); c.drawRightString(300, y, f"{bal:,.2f}")
    c.save()
    keys["trailing_minus"] = {"card": False, "opening": f"{opening:.2f}", "closing": f"{bal:.2f}", "rows": key}

def card_sections():
    # Payments and credits in their own section, printed WITHOUT a minus; fees and interest sections.
    prev = D("2310.40")
    pays = [("2025-04-11", "04/11", "04/11", "AUTOPAY PAYMENT RECEIVED", "1,000.00"),
            ("2025-04-18", "04/17", "04/18", "RETURN: SUNRISE HARDWARE TUCSON AZ", "64.20"),
            ("2025-04-30", "04/30", "04/30", "CASH BACK REWARDS REDEMPTION", "12.50")]
    buys = [("2025-04-03", "04/02", "04/03", "OFFICE PAPER DEPOT 0412 PHOENIX AZ", "143.77"),
            ("2025-04-09", "04/08", "04/09", "AIRLINE TKT 0012345678 DENVER CO", "389.60"),
            ("2025-04-22", "04/21", "04/22", "CLOUDHOST SERVICES 800-555-0199 CA", "200.00")]
    fees = [("2025-05-02", "05/02", "05/02", "LATE FEE", "29.00")]
    intr = [("2025-05-02", "05/02", "05/02", "PURCHASE INTEREST CHARGE", "31.18")]
    t = lambda rs: sum(D(r[4].replace(",", "")) for r in rs)
    new = prev - t(pays) + t(buys) + t(fees) + t(intr)
    c = canvas.Canvas(_buf("card_sections"), pagesize=letter); c.setFont("Helvetica", 9)
    c.drawString(40, 750, "Juniper Bank Business Rewards"); c.drawRightString(570, 750, "Statement Closing Date 05/02/2025")
    c.drawString(40, 736, "Billing Period: 04/03/25 - 05/02/25")
    y = 712
    for lab, val in [("Previous Statement Balance", f"${m(prev)}"), ("Payments and Credits", f"-${m(t(pays))}"),
                     ("Purchases", f"+${m(t(buys))}"), ("Fees Charged", f"+${m(t(fees))}"), ("Interest Charged", f"+${m(t(intr))}"),
                     ("New Balance Total", f"${m(new)}"), ("Minimum Payment Due", "$65.00"), ("Credit Limit", "$15,000.00")]:
        c.drawString(330, y, lab); c.drawRightString(570, y, val); y -= 12
    y = 600
    def sec(title, rs, y):
        c.setFont("Helvetica-Bold", 9); c.drawString(40, y, title); c.setFont("Helvetica", 9); y -= 13
        c.drawString(40, y, "Trans Date"); c.drawString(100, y, "Post Date"); c.drawString(160, y, "Description"); c.drawRightString(570, y, "Amount"); y -= 13
        for r in rs:
            c.drawString(40, y, r[1]); c.drawString(100, y, r[2]); c.drawString(160, y, r[3]); c.drawRightString(570, y, r[4]); y -= 13
        c.drawString(160, y, "Total " + title.lower()); c.drawRightString(570, y, m(t(rs))); return y - 20
    y = sec("Payments and Other Credits", pays, y)
    y = sec("Purchases and Adjustments", buys, y)
    y = sec("Fees", fees, y)
    y = sec("Interest Charged", intr, y)
    c.save()
    td = lambda r: "2025-" + r[1].replace("/", "-")
    rows = [(td(r), None, r[4].replace(",", "")) for r in pays] + [(td(r), r[4].replace(",", ""), None) for r in buys + fees + intr]
    keys["card_sections"] = {"card": True, "opening": f"{prev:.2f}", "closing": f"{new:.2f}", "rows": rows}

def two_pages():
    # Running balance over two pages, header row repeated on page 2, a page footer, amounts inside descriptions.
    opening = D("5000.00")
    rows = [("2025-06-02", "06/02/2025", "TRANSFER $500 TO SAVINGS XXX7781", "500.00", None),
            ("2025-06-03", "06/03/2025", "CARD 4417 SUNRISE HARDWARE TUCSON", "57.25", None)]
    for i in range(50):
        day = 4 + i // 2 if i < 46 else 27
        rows.append((f"2025-06-{day:02d}", f"06/{day:02d}/2025", f"CARD 4417 VENDOR {i:02d} PURCHASE", f"{10 + i}.{i:02d}", None) if i % 3
                    else (f"2025-06-{day:02d}", f"06/{day:02d}/2025", f"DEPOSIT BRANCH 0{i:02d} 2 ITEMS $1,000.00 CASH", None, f"{100 + i * 5}.00"))
    rows.append(("2025-06-30", "06/30/2025", "INTEREST PAID", None, "1.37"))
    c = canvas.Canvas(_buf("two_pages"), pagesize=letter)
    def head(page):
        c.setFont("Helvetica", 9); c.drawString(40, 750, "Mesa Valley Bank, N.A."); c.drawRightString(570, 750, f"Page {page} of 2")
        c.drawString(40, 736, "Statement Period 06/01/2025 - 06/30/2025   Account 0047 1182 9921")
        y = 700; c.drawString(40, y, "Date"); c.drawString(110, y, "Description")
        for x, tt in [(420, "Withdrawals"), (495, "Deposits"), (570, "Balance")]: c.drawRightString(x, y, tt)
        return y
    y = head(1); y -= 13; c.drawString(110, y, "Beginning Balance"); c.drawRightString(570, y, m(opening))
    bal = opening; key = []; page = 1
    for iso, d, desc, o, i_ in rows:
        bal = bal - D(o or 0) + D(i_ or 0)
        y -= 13
        if y < 80:
            c.drawString(40, 50, "Member FDIC  Continued on next page"); c.showPage(); page = 2; y = head(2) - 13
        c.drawString(40, y, d); c.drawString(110, y, desc)
        if o: c.drawRightString(420, y, m(o))
        if i_: c.drawRightString(495, y, m(i_))
        c.drawRightString(570, y, m(bal)); key.append((iso, f"{D(o):.2f}" if o else None, f"{D(i_):.2f}" if i_ else None))
    y -= 13; c.drawString(110, y, "Ending Balance"); c.drawRightString(570, y, m(bal))
    c.save()
    keys["two_pages"] = {"card": False, "opening": f"{opening:.2f}", "closing": f"{bal:.2f}", "rows": key}

def credit_union_two_accounts():
    # Savings and checking on one statement, each with its own beginning and ending balance.
    c = canvas.Canvas(_buf("cu_two_accounts"), pagesize=letter); c.setFont("Helvetica", 9)
    c.drawString(40, 750, "Pinecrest Federal Credit Union"); c.drawRightString(570, 750, "Statement Period: 07/01/2025 through 07/31/2025")
    y = 710
    accts = [("PRIMARY SAVINGS 0001", D("25.00"), [("2025-07-31", "07/31", "DIVIDEND", None, "0.02")]),
             ("BUSINESS CHECKING 0010", D("1880.40"), [("2025-07-02", "07/02", "ACH DEBIT INSURANCE CO PREM", "212.00", None),
                                                    ("2025-07-15", "07/15", "DEPOSIT", None, "2,500.00"),
                                                    ("2025-07-28", "07/28", "CHECK 3012", "640.00", None)])]
    key = []
    for name, opening, rows in accts:
        c.setFont("Helvetica-Bold", 9); c.drawString(40, y, name); c.setFont("Helvetica", 9); y -= 13
        c.drawString(40, y, "Date"); c.drawString(90, y, "Description")
        for x, tt in [(400, "Withdrawals"), (480, "Deposits"), (570, "Balance")]: c.drawRightString(x, y, tt)
        y -= 13; c.drawString(40, y, "07/01"); c.drawString(90, y, "Beginning Balance"); c.drawRightString(570, y, m(opening))
        bal = opening
        for iso, d, desc, o, i_ in rows:
            bal = bal - D(o or 0) + D((i_ or "0").replace(",", ""))
            y -= 13; c.drawString(40, y, d); c.drawString(90, y, desc)
            if o: c.drawRightString(400, y, m(o))
            if i_: c.drawRightString(480, y, i_)
            c.drawRightString(570, y, m(bal)); key.append((iso, f"{D(o):.2f}" if o else None, f"{D(i_.replace(',', '')):.2f}" if i_ else None))
        y -= 13; c.drawString(40, y, "07/31"); c.drawString(90, y, "Ending Balance"); c.drawRightString(570, y, m(bal)); y -= 30
    c.save()
    keys["cu_two_accounts"] = {"card": False, "opening": "1905.40", "closing": f"{D('1905.40') - 212 + 2500 - 640 + D('0.02'):.2f}", "rows": key}


def unreadable_amount():
    # A running-balance row whose amount a scan misread ("1:37"): only its balance can be read.
    c = canvas.Canvas(_buf("unreadable_amount"), pagesize=letter); c.setFont("Helvetica", 9)
    c.drawString(40, 750, "Mesa Valley Bank, N.A."); c.drawRightString(570, 750, "Statement Period 06/01/2025 - 06/30/2025")
    y = 700; c.drawString(40, y, "Date"); c.drawString(110, y, "Description")
    for x, t in [(420, "Withdrawals"), (495, "Deposits"), (570, "Balance")]: c.drawRightString(x, y, t)
    y -= 13; c.drawString(110, y, "Beginning Balance"); c.drawRightString(570, y, "5,000.00")
    y -= 13; c.drawString(40, y, "06/12/2025"); c.drawString(110, y, "CARD 4417 SUNRISE HARDWARE"); c.drawRightString(420, y, "57.25"); c.drawRightString(570, y, "4,942.75")
    y -= 13; c.drawString(40, y, "06/30/2025"); c.drawString(110, y, "INTEREST PAID"); c.drawRightString(495, y, "1:37"); c.drawRightString(570, y, "4,944.12")
    y -= 13; c.drawString(110, y, "Ending Balance"); c.drawRightString(570, y, "4,944.12")
    c.save()
    keys["unreadable_amount"] = {"card": False, "opening": "5000.00", "closing": "4944.12",
                                 "rows": [("2025-06-12", "57.25", None), ("2025-06-30", None, "1.37")]}


def build():
    if not keys:
        for f in (card_two_dates, bank_sections, running_balance, trailing_minus, card_sections, two_pages,
                  credit_union_two_accounts, unreadable_amount):
            f()
    return {name: (FILES[name].getvalue(), keys[name]) for name in keys}
