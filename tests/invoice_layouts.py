"""Made-up invoices and receipts in the layouts US small businesses upload, for testing the reader.

Every business name, address, number and amount here is invented. Each builder takes a seed and
returns (pdf bytes, answer key). The key holds the header fields the reader should find
(supplier, invoice number, date, subtotal, tax, discount, shipping, tip, total) and, where the
document has an item table, the items as (quantity, line total). A key value of None means the
document does not print that field; ``ANY`` means it is printed but not scored (e.g. a till's
transaction number that could fairly be read either way).

Layouts: grocery till receipt, gas station receipt, restaurant check with tip, hardware store
receipt, online marketplace order invoice, card-terminal style invoice (Square-like), accounting
app invoice (QuickBooks-like), contractor invoice with labour and materials, electric utility bill,
two-page wholesale invoice, credit memo.
"""
from __future__ import annotations

import io
import random
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

D = Decimal
ANY = object()
CENT = D("0.01")


def _r(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def _m(x: Decimal, dollar: bool = False) -> str:
    s = f"{abs(x):,.2f}"
    s = ("$" + s) if dollar else s
    return ("-" + s) if x < 0 else s


def _day(rnd: random.Random) -> date:
    return date(2025, 1, 1) + timedelta(days=rnd.randint(0, 330))


def _us(d: date) -> str:
    return f"{d.month:02d}/{d.day:02d}/{d.year}"


def _long(d: date) -> str:
    return d.strftime("%B ") + str(d.day) + d.strftime(", %Y")


def _short(d: date) -> str:
    return d.strftime("%b ") + str(d.day) + d.strftime(", %Y")


class _Doc:
    """A page with a running y position, in points from the top."""

    def __init__(self, size=letter):
        self.buf = io.BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=size)
        self.w, self.h = size
        self.y = 40.0
        self.font("Helvetica", 9)

    def font(self, name: str, size: float):
        self.fn, self.fs = name, size
        self.c.setFont(name, size)

    def text(self, x: float, s: str, *, right: bool = False, center: bool = False, bold: bool = False,
             size: float | None = None, y: float | None = None):
        fn, fs = self.fn, self.fs
        if bold or size:
            self.c.setFont("Helvetica-Bold" if bold else fn, size or fs)
        yy = self.h - (self.y if y is None else y)
        if right:
            self.c.drawRightString(x, yy, s)
        elif center:
            self.c.drawCentredString(x, yy, s)
        else:
            self.c.drawString(x, yy, s)
        if bold or size:
            self.c.setFont(fn, fs)

    def line(self, x1: float, x2: float, gap: float = 4):
        self.c.line(x1, self.h - self.y + gap, x2, self.h - self.y + gap)

    def down(self, dy: float = 12):
        self.y += dy

    def new_page(self):
        self.c.showPage()
        self.c.setFont(self.fn, self.fs)
        self.y = 40.0

    def pdf(self) -> bytes:
        self.c.save()
        return self.buf.getvalue()


def _f(x):
    return x if x is None or x is ANY else f"{x:.2f}"


def _key(supplier, number, when, subtotal, tax, total, *, discount=None, shipping=None, tip=None, items=None):
    return {"supplier_name": supplier, "invoice_number": number, "invoice_date": when.isoformat(),
            "subtotal": _f(subtotal), "tax": _f(tax), "discount": _f(discount), "shipping": _f(shipping),
            "tip": _f(tip), "total": _f(total), "currency": "USD", "items": items}


# --------------------------------------------------------------------------- receipts

GROCERY = ["BANANAS", "2% MILK GAL", "WHT BREAD", "LARGE EGGS 12CT", "CHKN BREAST", "CHEDDAR 8OZ", "RICE 5LB",
           "OJ 52OZ", "APPLES GALA", "PASTA PENNE", "TOMATO SAUCE", "COFFEE 12OZ", "YOGURT 4PK", "PAPER TOWEL"]


def grocery_receipt(seed: int):
    rnd = random.Random(seed)
    name = rnd.choice(["GREENLEAF MARKET", "FRESHWAY FOODS", "HILLTOP GROCERY"])
    d = _Doc((226, 720))
    when = _day(rnd)
    cx = d.w / 2
    d.text(cx, name, center=True, bold=True, size=12); d.down(14)
    d.text(cx, f"{rnd.randint(100, 9999)} {rnd.choice(['Main St', 'Oak Ave', 'Route 9'])}", center=True); d.down(11)
    d.text(cx, f"Springdale, {rnd.choice(['OH', 'TX', 'GA'])} {rnd.randint(10000, 99999)}", center=True); d.down(11)
    d.text(cx, f"({rnd.randint(200, 989)}) 555-{rnd.randint(1000, 9999)}", center=True); d.down(18)
    sub = D(0)
    taxable = D(0)
    for item in rnd.sample(GROCERY, rnd.randint(4, 9)):
        if rnd.random() < 0.3:
            qty, each = rnd.randint(2, 4), D(rnd.randint(99, 599)) / 100
            d.text(14, item); d.down(10)
            d.text(24, f"{qty} @ {each:.2f}")
            price = qty * each
        else:
            price = D(rnd.randint(99, 1299)) / 100
            d.text(14, item)
        flag = "T" if item in ("PAPER TOWEL", "COFFEE 12OZ") else "F"
        if flag == "T":
            taxable += price
        d.text(200, f"{price:.2f} {flag}", right=True); d.down(11)
        sub += price
    tax = _r(taxable * D("0.0725"))
    total = sub + tax
    d.down(6)
    for label, v in (("SUBTOTAL", sub), ("TAX", tax), ("**** TOTAL", total)):
        d.text(30, label, bold=label.endswith("TOTAL")); d.text(200, f"{v:.2f}", right=True); d.down(12)
    d.down(4)
    d.text(30, "VISA TEND"); d.text(200, f"{total:.2f}", right=True); d.down(12)
    d.text(30, "CHANGE DUE"); d.text(200, "0.00", right=True); d.down(16)
    d.text(14, f"{_us(when)} {rnd.randint(7, 21):02d}:{rnd.randint(0, 59):02d}  ST# {rnd.randint(10, 99)} "
              f"TE# {rnd.randint(1, 9)} TR# {rnd.randint(1000, 9999)}"); d.down(14)
    d.text(cx, "THANK YOU FOR SHOPPING WITH US", center=True)
    return d.pdf(), _key(name, ANY, when, sub, tax, total)


def gas_receipt(seed: int):
    rnd = random.Random(seed)
    name = rnd.choice(["SUNNY FUEL STOP", "MILEPOST GAS & GO", "PRAIRIE PETRO"])
    d = _Doc((226, 600))
    when = _day(rnd)
    cx = d.w / 2
    d.text(cx, name, center=True, bold=True, size=11); d.down(13)
    d.text(cx, f"{rnd.randint(100, 9999)} Highway {rnd.randint(1, 99)}", center=True); d.down(11)
    d.text(cx, f"Lakeview, {rnd.choice(['MO', 'KS', 'NE'])} {rnd.randint(10000, 99999)}", center=True); d.down(18)
    d.text(14, f"DATE {_us(when)}"); d.text(200, f"{rnd.randint(1, 12)}:{rnd.randint(10, 59)} PM", right=True); d.down(11)
    tran = str(rnd.randint(100000, 999999))
    d.text(14, f"TRAN# {tran}"); d.down(11)
    d.text(14, f"PUMP# {rnd.randint(1, 12)}"); d.down(16)
    gallons = D(rnd.randint(8000, 24000)) / 1000
    ppg = D(rnd.randint(2899, 4299)) / 1000
    fuel = _r(gallons * ppg)
    d.text(14, "REGULAR UNLEADED"); d.down(11)
    d.text(14, f"{gallons:.3f} GAL @ ${ppg:.3f}/GAL"); d.down(11)
    d.text(14, "FUEL SALE"); d.text(200, f"${fuel:.2f}", right=True); d.down(16)
    d.text(14, "TOTAL", bold=True); d.text(200, f"${fuel:.2f}", right=True, bold=True); d.down(14)
    d.text(14, f"CREDIT  MASTERCARD ****{rnd.randint(1000, 9999)}"); d.down(11)
    d.text(14, f"AUTH# {rnd.randint(100000, 999999)}"); d.down(16)
    d.text(cx, "Fuel price includes all taxes", center=True)
    return d.pdf(), _key(name, ANY, when, None, None, fuel)


def restaurant_receipt(seed: int):
    rnd = random.Random(seed)
    name = rnd.choice(["Harbor Grill", "Blue Door Bistro", "The Copper Pot"])
    d = _Doc((226, 680))
    when = _day(rnd)
    cx = d.w / 2
    d.text(cx, name, center=True, bold=True, size=12); d.down(14)
    d.text(cx, f"{rnd.randint(10, 999)} Water Street", center=True); d.down(11)
    d.text(cx, f"Bayside, {rnd.choice(['FL', 'NC', 'SC'])} {rnd.randint(10000, 99999)}", center=True); d.down(18)
    d.text(14, f"Server: {rnd.choice(['Maria', 'Jordan', 'Sam'])}"); d.text(200, f"Table {rnd.randint(1, 30)}", right=True); d.down(11)
    check = str(rnd.randint(1000, 9999))
    d.text(14, f"Check #{check}"); d.text(200, f"Guests {rnd.randint(1, 6)}", right=True); d.down(11)
    d.text(14, f"{_us(when)}  {rnd.randint(11, 21)}:{rnd.randint(10, 59)}"); d.down(16)
    sub = D(0)
    items = []
    for dish in rnd.sample(["Fish Tacos", "Caesar Salad", "Burger", "Iced Tea", "Clam Chowder", "Key Lime Pie",
                            "Shrimp Basket", "Draft Beer", "Lemonade"], rnd.randint(3, 6)):
        qty = rnd.choice([1, 1, 1, 2])
        price = _r(qty * D(rnd.randint(350, 2400)) / 100)
        d.text(14, f"{qty} {dish}"); d.text(200, f"{price:.2f}", right=True); d.down(11)
        sub += price
        items.append((str(qty), f"{price:.2f}"))
    tax = _r(sub * D("0.07"))
    tip = _r((sub + tax) * D(rnd.choice(["0.15", "0.18", "0.20"])))
    total = sub + tax + tip
    d.down(6)
    d.text(30, "Subtotal"); d.text(200, f"{sub:.2f}", right=True); d.down(11)
    d.text(30, "Sales Tax"); d.text(200, f"{tax:.2f}", right=True); d.down(11)
    d.text(30, "Amount"); d.text(200, f"{sub + tax:.2f}", right=True); d.down(14)
    d.text(30, "Tip:"); d.text(200, f"{tip:.2f}", right=True); d.down(14)
    d.text(30, "Total:", bold=True); d.text(200, f"{total:.2f}", right=True, bold=True); d.down(18)
    d.text(14, "Suggested tip: 18% " + f"{_r(sub * D('0.18')):.2f}" + "  20% " + f"{_r(sub * D('0.20')):.2f}"); d.down(14)
    d.text(cx, "X______________________", center=True)
    return d.pdf(), _key(name, ANY, when, sub, tax, total, tip=tip)


def hardware_receipt(seed: int):
    rnd = random.Random(seed)
    name = rnd.choice(["OAK STREET HARDWARE", "VALLEY LUMBER & HARDWARE", "IRONWOOD HOME CENTER"])
    d = _Doc((240, 720))
    when = _day(rnd)
    cx = d.w / 2
    d.text(cx, name, center=True, bold=True, size=11); d.down(13)
    d.text(cx, f"Store {rnd.randint(100, 999)}  {rnd.randint(100, 9999)} Commerce Dr", center=True); d.down(11)
    d.text(cx, f"Fairview, {rnd.choice(['PA', 'MI', 'WI'])} {rnd.randint(10000, 99999)}", center=True); d.down(16)
    number = str(rnd.randint(10000000, 99999999))
    d.text(14, f"SALE   Receipt # {number}"); d.down(11)
    d.text(14, f"{_us(when)}  {rnd.randint(7, 19):02d}:{rnd.randint(10, 59)}"); d.down(16)
    sub = D(0)
    items = []
    for desc in rnd.sample(["2X4X8 STUD KD", "DECK SCREW 5LB", "PVC ELBOW 1IN", "WOOD GLUE 16OZ", "SANDPAPER 5PK",
                            "DUCT TAPE", "LED BULB 4PK", "CAULK WHITE", "ROLLER COVER"], rnd.randint(3, 6)):
        sku = rnd.randint(100000000000, 999999999999)
        qty = rnd.choice([1, 1, 2, 4, 6])
        each = D(rnd.randint(149, 2899)) / 100
        line = qty * each
        d.text(14, f"{sku} {desc}"); d.down(10)
        if qty > 1:
            d.text(24, f"{qty} @ {each:.2f}")
        d.text(226, f"{line:.2f}", right=True); d.down(11)
        sub += line
        items.append((str(qty), f"{line:.2f}"))
    tax = _r(sub * D("0.06"))
    total = sub + tax
    d.down(6)
    d.text(110, "SUBTOTAL"); d.text(226, f"{sub:.2f}", right=True); d.down(11)
    d.text(110, "SALES TAX 6%"); d.text(226, f"{tax:.2f}", right=True); d.down(11)
    d.text(110, "TOTAL", bold=True); d.text(226, f"${total:.2f}", right=True, bold=True); d.down(14)
    d.text(110, "DEBIT"); d.text(226, f"{total:.2f}", right=True); d.down(16)
    d.text(14, f"RETURN POLICY: 90 DAYS WITH RECEIPT"); d.down(11)
    return d.pdf(), _key(name, number, when, sub, tax, total)


# --------------------------------------------------------------------------- invoices

def _table(d: _Doc, cols, rows, *, widths_right):
    """Header row and item rows. cols: [(label, x, right?)]."""
    for label, x, right in cols:
        d.text(x, label, right=right, bold=True)
    d.down(4); d.line(40, d.w - 40, gap=-2); d.down(12)
    for row in rows:
        for (label, x, right), cell in zip(cols, row):
            d.text(x, cell, right=right)
        d.down(14)


def marketplace_order(seed: int):
    rnd = random.Random(seed)
    name = rnd.choice(["ShopRiver Marketplace", "Parcelo Online", "Cartwell.com"])
    d = _Doc()
    when = _day(rnd)
    number = f"{rnd.randint(100, 999)}-{rnd.randint(1000000, 9999999)}-{rnd.randint(1000000, 9999999)}"
    d.text(40, name, bold=True, size=14); d.down(26)
    d.text(40, "Final Details for Order #" + number, bold=True, size=11); d.down(18)
    d.text(40, f"Order Placed: {_long(when)}"); d.down(12)
    total_y = d.y; d.down(24)        # "Order Total" is drawn here once it is known
    d.text(40, f"Shipped on {_long(when + timedelta(days=1))}", bold=True); d.down(16)
    d.text(40, "Items Ordered", bold=True); d.text(d.w - 40, "Price", right=True, bold=True); d.down(14)
    sub = D(0)
    items = []
    for prod in rnd.sample(["Wireless Mouse, Black", "USB-C Charging Cable 6ft (2-Pack)", "Printer Paper, 500 Sheets",
                            "Stainless Water Bottle 32oz", "Desk Organizer Tray", "AA Batteries, 24 Count"],
                           rnd.randint(1, 4)):
        qty = rnd.choice([1, 1, 2, 3])
        each = D(rnd.randint(599, 4999)) / 100
        d.text(40, f"{qty} of: {prod}"); d.text(d.w - 40, f"${each:.2f}", right=True); d.down(12)
        d.text(52, f"Sold by: {rnd.choice(['Northwind Goods', 'BrightDeals LLC'])}"); d.down(16)
        sub += qty * each
        items.append((str(qty), f"{qty * each:.2f}"))
    ship = rnd.choice([D("0.00"), D("5.99"), D("8.49")])
    tax = _r((sub + ship) * D("0.0825"))
    total = sub + ship + tax
    d.down(6)
    x1, x2 = d.w - 220, d.w - 40
    for label, v in (("Item(s) Subtotal:", sub), ("Shipping & Handling:", ship),
                     ("Total before tax:", sub + ship), ("Estimated tax to be collected:", tax),
                     ("Grand Total:", total)):
        d.text(x1, label, bold=label.startswith("Grand")); d.text(x2, f"${v:.2f}", right=True, bold=label.startswith("Grand")); d.down(13)
    d.down(16)
    d.text(40, "Payment information", bold=True); d.down(12)
    d.text(40, f"Payment Method: Visa | Last digits: {rnd.randint(1000, 9999)}"); d.down(12)
    d.text(40, "Billing address: A. Customer, 12 Elm Rd, Centerville"); d.down(12)
    d.text(40, f"Order Total: ${total:.2f}", y=total_y)
    return d.pdf(), _key(name, number, when, sub, tax, total, shipping=ship, items=items)


def card_terminal_invoice(seed: int):
    """Square-like: big total at the top, issue and due dates, items, discount, tax."""
    rnd = random.Random(seed)
    name = rnd.choice(["Maple & Thread Alterations", "Brightside Dog Grooming", "Pixel Pine Studio"])
    d = _Doc()
    when = _day(rnd)
    number = f"{rnd.randint(1, 9999):06d}"
    d.text(40, name, bold=True, size=13); d.down(14)
    d.text(40, f"{rnd.randint(10, 999)} Front St, Ridgeway, {rnd.choice(['OR', 'WA', 'CO'])} {rnd.randint(10000, 99999)}"); d.down(28)
    sub = D(0)
    rows, items = [], []
    for svc in rnd.sample(["Hem trousers", "Full groom - medium dog", "Logo design package", "Nail trim",
                           "Jacket sleeve shorten", "Business card layout"], rnd.randint(1, 4)):
        qty = rnd.choice([1, 1, 2])
        each = D(rnd.randint(1500, 32000)) / 100
        rows.append((svc, str(qty), f"${each:.2f}", f"${qty * each:.2f}"))
        items.append((str(qty), f"{qty * each:.2f}"))
        sub += qty * each
    disc = _r(sub * D("0.10")) if rnd.random() < 0.6 else D(0)
    tax = _r((sub - disc) * D("0.065"))
    total = sub - disc + tax
    d.text(40, f"Invoice #{number}", size=11); d.text(d.w - 40, f"${total:,.2f}", right=True, bold=True, size=20); d.down(16)
    d.text(d.w - 40, f"Due {_short(when + timedelta(days=14))}", right=True); d.down(24)
    d.text(40, "Billed to", bold=True); d.text(300, "Date of issue", bold=True); d.down(12)
    d.text(40, "Riverside Property Group"); d.text(300, _short(when)); d.down(12)
    d.text(40, "billing@example.test"); d.down(28)
    _table(d, [("Item", 40, False), ("Qty", 340, True), ("Price", 440, True), ("Amount", d.w - 40, True)], rows,
           widths_right=True)
    d.down(6)
    x1, x2 = 340, d.w - 40
    d.text(x1, "Subtotal"); d.text(x2, f"${sub:,.2f}", right=True); d.down(13)
    if disc:
        d.text(x1, "Discount (10%)"); d.text(x2, f"-${disc:,.2f}", right=True); d.down(13)
    d.text(x1, "Sales tax (6.5%)"); d.text(x2, f"${tax:,.2f}", right=True); d.down(13)
    d.text(x1, "Total", bold=True); d.text(x2, f"${total:,.2f}", right=True, bold=True); d.down(13)
    d.text(x1, "Amount due", bold=True); d.text(x2, f"${total:,.2f}", right=True, bold=True); d.down(30)
    d.text(40, "Pay online at the link in your email. Thank you for your business!")
    return d.pdf(), _key(name, number, when, sub, tax, total, discount=-disc if disc else None, items=items)


def accounting_app_invoice(seed: int):
    """QuickBooks-like: INVOICE title, number/date/terms in a box, DATE ACTIVITY QTY RATE AMOUNT table."""
    rnd = random.Random(seed)
    name = rnd.choice(["Northwind Landscaping LLC", "Clearwater Pool Service", "Summit IT Consulting Inc."])
    d = _Doc()
    when = _day(rnd)
    number = str(rnd.randint(1001, 1999))
    d.text(40, name, bold=True, size=12); d.down(13)
    d.text(40, f"{rnd.randint(100, 9999)} Industrial Pkwy"); d.down(12)
    d.text(40, f"Mapleton, {rnd.choice(['IN', 'IL', 'IA'])} {rnd.randint(10000, 99999)}"); d.down(12)
    d.text(40, f"office@{name.split()[0].lower()}.example"); d.down(26)
    d.text(40, "INVOICE", bold=True, size=18); d.down(26)
    d.text(40, "BILL TO", bold=True); d.text(200, "SHIP TO", bold=True)
    d.text(380, "INVOICE #", bold=True); d.text(470, number); d.down(12)
    d.text(40, "Greenfield HOA"); d.text(200, "Greenfield HOA")
    d.text(380, "DATE", bold=True); d.text(470, _us(when)); d.down(12)
    d.text(40, "200 Lakeshore Dr"); d.text(200, "Clubhouse")
    d.text(380, "DUE DATE", bold=True); d.text(470, _us(when + timedelta(days=30))); d.down(12)
    d.text(40, "Mapleton"); d.text(380, "TERMS", bold=True); d.text(470, "Net 30"); d.down(28)
    rows, items, sub = [], [], D(0)
    for act in rnd.sample(["Mowing", "Hedge trimming", "Mulch install", "Network setup", "Pool chemicals",
                           "Filter cleaning", "Monthly support"], rnd.randint(2, 5)):
        qty = rnd.choice([1, 2, 3, D("1.5"), 4])
        rate = D(rnd.randint(2500, 18000)) / 100
        amt = _r(D(qty) * rate)
        rows.append((_us(when - timedelta(days=rnd.randint(1, 20))), act, f"{act} - service visit", str(qty),
                     f"{rate:,.2f}", f"{amt:,.2f}"))
        items.append((str(qty), f"{amt:.2f}"))
        sub += amt
    _table(d, [("DATE", 40, False), ("ACTIVITY", 110, False), ("DESCRIPTION", 200, False), ("QTY", 400, True),
               ("RATE", 470, True), ("AMOUNT", d.w - 40, True)], rows, widths_right=True)
    tax = _r(sub * D("0.07"))
    total = sub + tax
    paid = D(0) if rnd.random() < 0.5 else _r(total / 2)
    d.down(4); d.line(40, d.w - 40); d.down(14)
    for label, v in (("SUBTOTAL", sub), ("TAX", tax), ("TOTAL", total), ("PAYMENT", -paid if paid else None),
                     ("BALANCE DUE", total - paid)):
        if v is None:
            continue
        d.text(400, label, bold=label in ("TOTAL", "BALANCE DUE"))
        d.text(d.w - 40, ("$" if label == "BALANCE DUE" else "") + _m(v), right=True,
               bold=label in ("TOTAL", "BALANCE DUE"))
        d.down(14)
    return d.pdf(), _key(name, number, when, sub, tax, total, items=items)


def contractor_invoice(seed: int):
    rnd = random.Random(seed)
    name = rnd.choice(["Bright Path Plumbing", "Keystone Roofing & Repair", "Hammerline Remodeling"])
    d = _Doc()
    when = _day(rnd)
    number = f"INV-{when.year}-{rnd.randint(100, 999)}"
    d.text(d.w - 40, "INVOICE", right=True, bold=True, size=22); d.down(6)
    d.text(40, name, bold=True, size=13); d.down(14)
    d.text(40, f"Licensed & Insured  Lic# {rnd.choice(['PL', 'RC', 'GC'])}{rnd.randint(10000, 99999)}"); d.down(12)
    d.text(40, f"Phone ({rnd.randint(200, 989)}) 555-{rnd.randint(1000, 9999)}"); d.down(24)
    d.text(360, "Invoice No:"); d.text(d.w - 40, number, right=True); d.down(12)
    d.text(360, "Invoice Date:"); d.text(d.w - 40, _long(when), right=True); d.down(12)
    d.text(360, "Job:"); d.text(d.w - 40, rnd.choice(["Kitchen sink replacement", "Roof leak repair", "Bath remodel"]), right=True); d.down(12)
    d.text(40, "Customer:", bold=True); d.down(12)
    d.text(40, "Pat Homeowner, 77 Birch Lane, Elmwood"); d.down(26)
    rows, items, sub = [], [], D(0)
    hours = D(rnd.randint(4, 24))
    rate = D(rnd.choice([85, 95, 110, 125]))
    rows.append(("Labor", f"{hours}", f"{rate:.2f}", f"{hours * rate:,.2f}"))
    items.append((str(hours), f"{hours * rate:.2f}"))
    sub += hours * rate
    for mat in rnd.sample(["PEX pipe 1/2in x 100ft", "Shingles bundle", "Drywall sheet 4x8", "Faucet - chrome",
                           "Shutoff valve", "Underlayment roll", "Joint compound"], rnd.randint(2, 4)):
        qty = rnd.randint(1, 12)
        each = D(rnd.randint(450, 18999)) / 100
        rows.append((mat, str(qty), f"{each:.2f}", f"{qty * each:,.2f}"))
        items.append((str(qty), f"{qty * each:.2f}"))
        sub += qty * each
    _table(d, [("Description", 40, False), ("Qty/Hrs", 360, True), ("Unit Price", 450, True),
               ("Line Total", d.w - 40, True)], rows, widths_right=True)
    taxable = sub - hours * rate
    tax = _r(taxable * D("0.06"))
    total = sub + tax
    deposit = _r(total * D("0.3"))
    d.down(8)
    for label, v in (("Subtotal", sub), ("Sales Tax (materials 6%)", tax), ("Total", total),
                     ("Less Deposit Received", -deposit), ("Balance Due", total - deposit)):
        d.text(330, label, bold=label in ("Total", "Balance Due"))
        d.text(d.w - 40, _m(v, dollar=True), right=True, bold=label in ("Total", "Balance Due")); d.down(14)
    d.down(16)
    d.text(40, "Make checks payable to " + name + ". Payment due within 15 days.")
    return d.pdf(), _key(name, number, when, sub, tax, total, items=items)


def utility_bill(seed: int):
    rnd = random.Random(seed)
    name = rnd.choice(["Cedar Valley Electric Cooperative", "Riverbend Water & Power", "Tri-County Gas Utility"])
    d = _Doc()
    when = _day(rnd)
    acct = f"{rnd.randint(1000, 9999)}-{rnd.randint(10000, 99999)}"
    d.text(40, name, bold=True, size=14); d.down(14)
    d.text(40, f"PO Box {rnd.randint(100, 9999)}, Cedar Valley"); d.down(26)
    d.text(330, "Account Number"); d.text(d.w - 40, acct, right=True); d.down(12)
    d.text(330, "Statement Date"); d.text(d.w - 40, _us(when), right=True); d.down(12)
    d.text(330, "Due Date"); d.text(d.w - 40, _us(when + timedelta(days=21)), right=True); d.down(24)
    prev = D(rnd.randint(6000, 24000)) / 100
    d.text(40, "ACCOUNT SUMMARY", bold=True); d.down(14)
    d.text(40, "Previous Balance"); d.text(300, f"${prev:.2f}", right=True); d.down(12)
    d.text(40, "Payment Received - Thank You"); d.text(300, f"-${prev:.2f}", right=True); d.down(12)
    d.text(40, "Balance Forward"); d.text(300, "$0.00", right=True); d.down(20)
    d.text(40, "CURRENT CHARGES", bold=True); d.down(14)
    kwh = rnd.randint(400, 1800)
    cust = D("32.00")
    energy = _r(kwh * D("0.1187"))
    fuel = _r(kwh * D("0.0213"))
    sub = cust + energy + fuel
    tax = _r(sub * D("0.04"))
    total = sub + tax
    for label, v in (("Customer Charge", cust), (f"Energy Charge {kwh} kWh @ $0.1187", energy),
                     (f"Fuel Cost Adjustment {kwh} kWh @ $0.0213", fuel), ("State Sales Tax 4%", tax)):
        d.text(40, label); d.text(300, f"${v:.2f}", right=True); d.down(12)
    d.text(40, "Total Current Charges", bold=True); d.text(300, f"${total:.2f}", right=True, bold=True); d.down(20)
    d.text(40, "TOTAL AMOUNT DUE", bold=True, size=12); d.text(300, f"${total:.2f}", right=True, bold=True, size=12); d.down(30)
    d.text(40, f"Meter {rnd.randint(10000000, 99999999)}  Previous read {rnd.randint(10000, 40000)}  Days in period 30")
    return d.pdf(), _key(name, ANY, when, ANY, tax, total)


def wholesale_two_pages(seed: int):
    """Two-page invoice: the item table runs onto page 2 and the totals are only there."""
    rnd = random.Random(seed)
    name = rnd.choice(["Atlas Restaurant Supply Co.", "Great Lakes Janitorial Wholesale"])
    d = _Doc()
    when = _day(rnd)
    number = str(rnd.randint(500000, 599999))

    def header(page: int):
        d.text(40, name, bold=True, size=13); d.text(d.w - 40, f"Page {page} of 2", right=True); d.down(14)
        d.text(40, "4100 Distribution Way, Harbor City"); d.down(22)
        d.text(40, "INVOICE", bold=True, size=16); d.text(360, "Invoice Number:"); d.text(d.w - 40, number, right=True); d.down(12)
        d.text(360, "Invoice Date:"); d.text(d.w - 40, _us(when), right=True); d.down(12)
        d.text(360, "Customer PO:"); d.text(d.w - 40, f"PO{rnd.randint(1000, 9999)}", right=True); d.down(24)

    cols = [("Item #", 40, False), ("Description", 100, False), ("Qty", 360, True), ("Unit", 400, False),
            ("Price", 480, True), ("Ext Price", d.w - 40, True)]
    header(1)
    rows, items, sub = [], [], D(0)
    for i in range(rnd.randint(34, 44)):
        qty = rnd.randint(1, 20)
        price = D(rnd.randint(199, 8999)) / 100
        ext = qty * price
        rows.append((f"{rnd.randint(10000, 99999)}", rnd.choice(["Nitrile gloves L", "Trash liners 33gal",
                     "Paper towel roll", "Degreaser 1gal", "Foam cups 16oz", "Sanitizer tabs", "Mop head"]),
                     str(qty), rnd.choice(["CS", "EA", "BX"]), f"{price:.2f}", f"{ext:,.2f}"))
        items.append((str(qty), f"{ext:.2f}"))
        sub += ext
    first = 30
    _table(d, cols, rows[:first], widths_right=True)
    d.text(d.w / 2, "Continued on next page", center=True)
    d.new_page()
    header(2)
    _table(d, cols, rows[first:], widths_right=True)
    ship = D(rnd.randint(2500, 9500)) / 100
    tax = _r(sub * D("0.055"))
    total = sub + ship + tax
    d.down(8)
    for label, v in (("Merchandise Total", sub), ("Freight", ship), ("Sales Tax", tax), ("Invoice Total", total)):
        d.text(380, label, bold=label == "Invoice Total"); d.text(d.w - 40, f"{v:,.2f}", right=True, bold=label == "Invoice Total"); d.down(14)
    return d.pdf(), _key(name, number, when, sub, tax, total, shipping=ship, items=items)


def credit_memo(seed: int):
    rnd = random.Random(seed)
    name = rnd.choice(["Pioneer Office Products", "Coastline Electrical Supply"])
    d = _Doc()
    when = _day(rnd)
    number = f"CM-{rnd.randint(10000, 99999)}"
    d.text(40, name, bold=True, size=13); d.down(14)
    d.text(40, f"{rnd.randint(100, 9999)} Commerce Blvd, Westport"); d.down(26)
    d.text(40, "CREDIT MEMO", bold=True, size=18); d.down(24)
    d.text(360, "Credit Memo #"); d.text(d.w - 40, number, right=True); d.down(12)
    d.text(360, "Date"); d.text(d.w - 40, _us(when), right=True); d.down(12)
    d.text(360, "Original Invoice"); d.text(d.w - 40, str(rnd.randint(70000, 79999)), right=True); d.down(24)
    rows, items, sub = [], [], D(0)
    for prod in rnd.sample(["Toner cartridge black", "Breaker 20A", "Wire nuts box", "Copy paper case"], rnd.randint(1, 3)):
        qty = rnd.randint(1, 5)
        each = D(rnd.randint(500, 9000)) / 100
        rows.append((prod + " - returned", str(qty), f"{each:.2f}", f"-{qty * each:,.2f}"))
        items.append((str(qty), f"{-(qty * each):.2f}"))
        sub += qty * each
    _table(d, [("Description", 40, False), ("Qty", 360, True), ("Price", 450, True), ("Amount", d.w - 40, True)], rows,
           widths_right=True)
    tax = _r(sub * D("0.06"))
    total = sub + tax
    d.down(8)
    for label, v in (("Subtotal", -sub), ("Sales Tax", -tax), ("Total Credit", -total)):
        d.text(380, label, bold=label == "Total Credit"); d.text(d.w - 40, _m(v, dollar=True), right=True); d.down(14)
    d.down(10)
    d.text(40, "This credit will be applied to your next invoice.")
    return d.pdf(), _key(name, number, when, -sub, -tax, -total, items=items)


def _till(width=226, height=760):
    d = _Doc((width, height))
    return d, d.w / 2


def bigbox_receipt(seed: int):
    """Big-box store: item name, UPC, price and tax flag; two tax rates; 2-digit year; item count."""
    rnd = random.Random(seed)
    name = rnd.choice(["VALUEMART SUPERCENTER", "BIGSAVE STORES", "HOMETOWN SUPERSTORE"])
    d, cx = _till(236, 820)
    when = _day(rnd)
    d.text(cx, name, center=True, bold=True, size=11); d.down(13)
    d.text(cx, f"({rnd.randint(200, 989)}) 555-{rnd.randint(1000, 9999)} Mgr:{rnd.choice(['DANA', 'LEE', 'CHRIS'])}", center=True); d.down(11)
    d.text(cx, f"{rnd.randint(100, 9999)} N PLAZA BLVD", center=True); d.down(11)
    d.text(cx, f"GREENVILLE {rnd.choice(['SC', 'AL', 'KY'])} {rnd.randint(10000, 99999)}", center=True); d.down(11)
    d.text(14, f"ST# {rnd.randint(1000, 5999)} OP# {rnd.randint(100, 999)} TE# {rnd.randint(10, 60)} TR# {rnd.randint(1000, 9999)}"); d.down(14)
    sub = D(0)
    t1 = t2 = D(0)
    count = 0
    for item in rnd.sample(["GV WHOLE MLK", "BANANAS", "PAPER TOWELS", "DAWN DISH", "TORTILLAS", "GRND BEEF",
                            "FROZEN PIZZA", "DOG FOOD 15L", "SODA 12PK", "CEREAL", "TP 12 ROLL", "SHAMPOO"],
                           rnd.randint(5, 10)):
        price = D(rnd.randint(98, 2498)) / 100
        flag = rnd.choice(["N", "N", "X", "O"])
        if flag == "X":
            t1 += price
        elif flag == "O":
            t2 += price
        d.text(14, item[:16]); d.text(108, f"{rnd.randint(10**11, 10**12 - 1)}"); d.text(224, f"{price:.2f} {flag}", right=True); d.down(11)
        sub += price
        count += 1
    tax1, tax2 = _r(t1 * D("0.07")), _r(t2 * D("0.02"))
    total = sub + tax1 + tax2
    d.down(4)
    d.text(130, "SUBTOTAL"); d.text(224, f"{sub:.2f}", right=True); d.down(11)
    d.text(70, "TAX 1   7.000 %"); d.text(224, f"{tax1:.2f}", right=True); d.down(11)
    d.text(70, "TAX 2   2.000 %"); d.text(224, f"{tax2:.2f}", right=True); d.down(11)
    d.text(130, "TOTAL", bold=True); d.text(224, f"{total:.2f}", right=True, bold=True); d.down(11)
    d.text(110, "DEBIT TEND"); d.text(224, f"{total:.2f}", right=True); d.down(11)
    d.text(110, "CHANGE DUE"); d.text(224, "0.00", right=True); d.down(14)
    d.text(14, f"EFT DEBIT  PAY FROM PRIMARY"); d.down(11)
    d.text(14, f"{total:.2f} TOTAL PURCHASE"); d.down(11)
    d.text(14, f"# ITEMS SOLD {count}"); d.down(11)
    d.text(14, f"TC# {rnd.randint(1000, 9999)} {rnd.randint(1000, 9999)} {rnd.randint(1000, 9999)} {rnd.randint(1000, 9999)}"); d.down(14)
    d.text(cx, f"{when.month:02d}/{when.day:02d}/{when.year % 100:02d}   {rnd.randint(10, 22)}:{rnd.randint(10, 59)}:{rnd.randint(10, 59)}", center=True)
    return d.pdf(), _key(name, ANY, when, sub, tax1 + tax2, total)


def supermarket_receipt(seed: int):
    """Supermarket with a store card: weighed produce, card savings and coupons, bottle deposit, SNAP split."""
    rnd = random.Random(seed)
    name = rnd.choice(["FAIRFIELD FRESH MARKET", "CORNERSTONE SUPERMARKETS", "BAYVIEW FOODS"])
    d, cx = _till(226, 900)
    when = _day(rnd)
    d.text(cx, name, center=True, bold=True, size=11); d.down(13)
    d.text(cx, f"STORE {rnd.randint(100, 999)}", center=True); d.down(11)
    d.text(cx, f"{rnd.randint(100, 9999)} {rnd.choice(['Market St', 'Center Rd'])}  Millbrook", center=True); d.down(16)
    sub = D(0)
    savings = D(0)
    taxable = D(0)
    for _ in range(rnd.randint(5, 9)):
        kind = rnd.choice(["plain", "plain", "weighed", "sale", "coupon"])
        item = rnd.choice(["BANANAS", "RED GRAPES", "TOMATOES ROMA", "CHICKEN THIGHS"]) if kind == "weighed" else \
            rnd.choice(["BREAD WHEAT", "MILK 1GAL", "EGGS LG 18", "CEREAL OAT", "YOGURT GRK", "SPARKLING WTR",
                        "PAPER PLATES", "LAUNDRY DET"])
        if kind == "weighed":
            lb = D(rnd.randint(50, 450)) / 100
            per = D(rnd.randint(59, 499)) / 100
            price = _r(lb * per)
            d.text(14, item); d.text(212, f"{price:.2f} F", right=True); d.down(10)
            d.text(24, f"{lb:.2f} lb @ {per:.2f} /lb"); d.down(11)
        else:
            price = D(rnd.randint(129, 1299)) / 100
            flag = "T" if item in ("PAPER PLATES", "LAUNDRY DET") else "F"
            d.text(14, item); d.text(212, f"{price:.2f} {flag}", right=True); d.down(11)
            if flag == "T":
                taxable += price
        sub += price
        if kind == "sale":
            off = D(rnd.choice([50, 100, 150])) / 100
            d.text(24, "SC   STORE CARD SAVINGS"); d.text(212, f"{off:.2f}-", right=True); d.down(11)
            savings += off
        if kind == "coupon":
            off = D(rnd.choice([25, 50, 75])) / 100
            d.text(24, "MFR COUPON"); d.text(212, f"{off:.2f}-", right=True); d.down(11)
            savings += off
        if item == "SPARKLING WTR":
            d.text(24, "BOTTLE DEPOSIT"); d.text(212, "0.60 F", right=True); d.down(11)
            sub += D("0.60")
    net = sub - savings
    tax = _r(taxable * D("0.0625"))
    total = net + tax
    snap = _r(min(total - D("5.00"), net * D("0.6"))) if rnd.random() < 0.5 else D(0)
    d.down(4)
    d.text(40, "SUBTOTAL"); d.text(212, f"{net:.2f}", right=True); d.down(11)
    d.text(40, "TAX"); d.text(212, f"{tax:.2f}", right=True); d.down(11)
    d.text(40, "**** BALANCE", bold=True); d.text(212, f"{total:.2f}", right=True, bold=True); d.down(14)
    if snap:
        d.text(40, "EBT SNAP"); d.text(212, f"{snap:.2f}", right=True); d.down(11)
        d.text(40, "SNAP BALANCE"); d.text(212, f"{D(rnd.randint(1000, 30000)) / 100:.2f}", right=True); d.down(11)
    d.text(40, "VISA"); d.text(212, f"{total - snap:.2f}", right=True); d.down(11)
    d.text(40, "CHANGE"); d.text(212, "0.00", right=True); d.down(14)
    d.text(14, f"TOTAL NUMBER OF ITEMS SOLD = {rnd.randint(5, 12)}"); d.down(11)
    d.text(14, f"STORE CARD SAVINGS + COUPONS  {savings:.2f}"); d.down(11)
    d.text(14, f"{_us(when)} {rnd.randint(1, 12)}:{rnd.randint(10, 59)}pm {rnd.randint(100, 999)} "
              f"{rnd.randint(1, 20)} {rnd.randint(100, 999)} {rnd.randint(1000, 9999)}"); d.down(14)
    d.text(cx, "YOUR CASHIER TODAY WAS PAT", center=True)
    return d.pdf(), _key(name, ANY, when, net, tax, total)


def warehouse_club_receipt(seed: int):
    """Warehouse club: member number, item codes, instant savings as 'NNNN / item  2.00-', E flag."""
    rnd = random.Random(seed)
    name = rnd.choice(["BULKWAY WHOLESALE CLUB", "PANTRY PLUS WAREHOUSE"])
    d, cx = _till(236, 820)
    when = _day(rnd)
    d.text(cx, name, center=True, bold=True, size=11); d.down(13)
    d.text(cx, f"{rnd.choice(['NORTHGATE', 'EASTPOINT'])} #{rnd.randint(100, 999)}", center=True); d.down(11)
    d.text(cx, f"{rnd.randint(100, 9999)} WAREHOUSE RD", center=True); d.down(16)
    d.text(14, f"Member {rnd.randint(10**11, 10**12 - 1)}"); d.down(14)
    sub = D(0)
    taxable = D(0)
    for _ in range(rnd.randint(4, 8)):
        code = rnd.randint(100000, 1999999)
        item = rnd.choice(["KS PAPER TWL", "ORG EGGS 24", "ROTISSERIE", "OLIVE OIL 2L", "COFFEE 3LB", "BATTERIES AA",
                           "TRASH BAGS", "ALMONDS 3LB"])
        price = D(rnd.randint(499, 3999)) / 100
        flag = "Y" if item in ("BATTERIES AA", "TRASH BAGS", "KS PAPER TWL") else ""
        d.text(14, "E"); d.text(24, str(code)); d.text(80, item); d.text(224, f"{price:.2f} {flag}".strip(), right=True); d.down(11)
        sub += price
        if flag:
            taxable += price
        if rnd.random() < 0.3:
            off = D(rnd.choice([200, 300, 400])) / 100
            d.text(24, f"{rnd.randint(300000, 399999)}"); d.text(80, f"/{code}"); d.text(224, f"{off:.2f}-", right=True); d.down(11)
            sub -= off
            if flag:
                taxable -= off
    tax = _r(taxable * D("0.0825"))
    total = sub + tax
    d.down(4)
    d.text(110, "SUBTOTAL"); d.text(224, f"{sub:.2f}", right=True); d.down(11)
    d.text(110, "TAX"); d.text(224, f"{tax:.2f}", right=True); d.down(11)
    d.text(90, "**** TOTAL", bold=True); d.text(224, f"{total:.2f}", right=True, bold=True); d.down(14)
    d.text(14, f"XXXXXXXXXXXX{rnd.randint(1000, 9999)}  CHIP Read"); d.down(11)
    d.text(14, f"AID: A0000000031010  Seq# {rnd.randint(1000, 9999)}"); d.down(11)
    d.text(14, f"Visa  Resp: APPROVED"); d.text(224, f"{total:.2f}", right=True); d.down(14)
    d.text(14, f"{_us(when)} {rnd.randint(10, 20)}:{rnd.randint(10, 59)} {rnd.randint(100, 999)} {rnd.randint(1, 30)} {rnd.randint(100, 999)} {rnd.randint(10, 99)}"); d.down(11)
    d.text(14, f"TOTAL NUMBER OF ITEMS SOLD = {rnd.randint(4, 8)}")
    return d.pdf(), _key(name, ANY, when, sub, tax, total)


def pharmacy_receipt(seed: int):
    """Drugstore: long promo lines, rewards savings, a prescription line, BALANCE DUE."""
    rnd = random.Random(seed)
    name = rnd.choice(["WELLCARE PHARMACY", "MAIN STREET DRUG", "HEALTHWAY DRUGSTORE"])
    d, cx = _till(226, 820)
    when = _day(rnd)
    d.text(cx, name, center=True, bold=True, size=11); d.down(13)
    d.text(cx, f"store {rnd.randint(1000, 9999)}", center=True); d.down(11)
    d.text(cx, f"{rnd.randint(100, 9999)} S BROAD ST, CLAYTON", center=True); d.down(11)
    d.text(cx, f"{_us(when)} {rnd.randint(9, 20)}:{rnd.randint(10, 59)} {rnd.choice(['AM', 'PM'])}", center=True); d.down(16)
    sub = D(0)
    taxable = D(0)
    for _ in range(rnd.randint(3, 6)):
        item = rnd.choice(["IBUPROFEN 200MG 100CT", "TOOTHPASTE 4OZ", "VITAMIN D3 90CT", "BANDAGES 30CT",
                           "GREETING CARD", "SUNSCREEN SPF50", "COUGH DROPS"])
        qty = rnd.choice([1, 1, 2])
        each = D(rnd.randint(199, 1899)) / 100
        price = qty * each
        if qty > 1:
            d.text(14, f"{qty} {item[:18]}"); d.down(10); d.text(24, f"@ {each:.2f}")
        else:
            d.text(14, item[:20])
        d.text(212, f"{price:.2f}B", right=True); d.down(11)
        sub += price
        taxable += price
        if rnd.random() < 0.35:
            off = _r(price * D("0.25"))
            d.text(24, "REWARDS DEAL 25% OFF"); d.text(212, f"{off:.2f}-", right=True); d.down(11)
            sub -= off
            taxable -= off
    if rnd.random() < 0.5:
        rx = D(rnd.randint(500, 4500)) / 100
        d.text(14, f"RX# {rnd.randint(1000000, 9999999)}"); d.text(212, f"{rx:.2f}N", right=True); d.down(11)
        sub += rx
    tax = _r(taxable * D("0.06"))
    total = sub + tax
    d.down(4)
    d.text(60, f"{rnd.randint(3, 8)} ITEMS"); d.down(11)
    d.text(60, "SUBTOTAL"); d.text(212, f"{sub:.2f}", right=True); d.down(11)
    d.text(60, "B = TAX 6.00%"); d.text(212, f"{tax:.2f}", right=True); d.down(11)
    d.text(60, "TOTAL", bold=True); d.text(212, f"{total:.2f}", right=True, bold=True); d.down(11)
    d.text(60, "CHARGE"); d.text(212, f"{total:.2f}", right=True); d.down(11)
    d.text(60, "CHANGE"); d.text(212, ".00", right=True); d.down(14)
    d.text(14, f"REF {rnd.randint(100000, 999999)}  AUTH CODE {rnd.randint(100000, 999999)}"); d.down(11)
    d.text(14, "RETURNS WITH RECEIPT WITHIN 60 DAYS"); d.down(11)
    d.text(14, "Get 2% back in rewards on qualifying purchases. Sign up today at the register or online.")
    return d.pdf(), _key(name, ANY, when, sub, tax, total)


def offprice_receipt(seed: int):
    """Discount clothing and home store: department and style numbers, 'compare at' prices that were
    not paid, 'you saved' line, merchandise subtotal, 2-digit year with AM/PM."""
    rnd = random.Random(seed)
    name = rnd.choice(["DEALWISE FASHION & HOME", "BARGAIN THREADS", "STYLESAVER DRESS FOR LESS"])
    d, cx = _till(226, 820)
    when = _day(rnd)
    d.text(cx, name, center=True, bold=True, size=11); d.down(13)
    d.text(cx, f"STORE #{rnd.randint(100, 1999):04d}", center=True); d.down(11)
    d.text(cx, f"{rnd.randint(100, 9999)} TOWNE CENTER DR", center=True); d.down(11)
    d.text(cx, f"RIVERSIDE {rnd.choice(['CA', 'AZ', 'NV'])} {rnd.randint(10000, 99999)}", center=True); d.down(16)
    sub = D(0)
    saved = D(0)
    count = 0
    for _ in range(rnd.randint(2, 6)):
        dept = rnd.choice(["WOMENS TOPS", "MENS DENIM", "KIDS SHOES", "HOME DECOR", "HANDBAGS", "BEDDING", "ACTIVEWEAR"])
        price = D(rnd.randint(399, 4999)) / 100
        compare = _r(price * D(rnd.choice(["1.4", "1.6", "2.0"])))
        d.text(14, f"{rnd.randint(10, 99)} {dept}"); d.text(212, f"{price:.2f}", right=True); d.down(10)
        d.text(24, f"{rnd.randint(100000, 999999)}  Compare At ${compare:.2f}"); d.down(11)
        sub += price
        saved += compare - price
        count += 1
    tax = _r(sub * D("0.0775"))
    total = sub + tax
    d.down(4)
    d.text(30, "MERCHANDISE SUBTOTAL"); d.text(212, f"{sub:.2f}", right=True); d.down(11)
    d.text(30, "SALES TAX 7.75%"); d.text(212, f"{tax:.2f}", right=True); d.down(11)
    d.text(30, "TOTAL", bold=True); d.text(212, f"${total:.2f}", right=True, bold=True); d.down(14)
    d.text(30, f"VISA ****{rnd.randint(1000, 9999)}"); d.text(212, f"{total:.2f}", right=True); d.down(11)
    d.text(30, "CHANGE"); d.text(212, "0.00", right=True); d.down(14)
    d.text(14, f"ITEMS PURCHASED: {count}"); d.down(11)
    d.text(14, f"YOU SAVED ${saved:.2f} OFF COMPARE AT PRICES"); d.down(14)
    hour = rnd.randint(1, 12)
    d.text(14, f"{when.month:02d}/{when.day:02d}/{when.year % 100:02d} {hour}:{rnd.randint(10, 59)} {rnd.choice(['AM', 'PM'])} "
              f"S{rnd.randint(100, 999)} R{rnd.randint(1, 9):02d} T{rnd.randint(1000, 9999)} C{rnd.randint(1000, 9999)}"); d.down(14)
    d.text(cx, "Returns within 30 days with receipt", center=True)
    return d.pdf(), _key(name, ANY, when, sub, tax, total)


RECEIPTS = {"grocery": grocery_receipt, "gas": gas_receipt, "restaurant": restaurant_receipt,
            "hardware": hardware_receipt, "bigbox": bigbox_receipt,
            "supermarket": supermarket_receipt, "warehouse_club": warehouse_club_receipt,
            "pharmacy": pharmacy_receipt, "offprice": offprice_receipt}
INVOICES = {"marketplace": marketplace_order, "card_terminal": card_terminal_invoice,
            "accounting_app": accounting_app_invoice, "contractor": contractor_invoice, "utility": utility_bill,
            "wholesale_2p": wholesale_two_pages, "credit_memo": credit_memo}
ALL = {**RECEIPTS, **INVOICES}
