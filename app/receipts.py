"""Till and fuel-stop receipts (owner request 2026-12-02, CamScanner test of 11 trucking receipts).

A receipt is not laid out like an invoice: the shop's name is often only in the logo, the
"invoice number" sits under the card details, the date is glued to a ticket number, and the
buyer (the trucking company) is printed near the bottom. These rules run only when the text
clearly is such a receipt. They fill in or correct a field ONLY from what is printed, and every
field they touch is flagged for review. Nothing is guessed: if a value is not readable, it stays
empty.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# Words printed on point-of-sale and fuel receipts, rarely on invoices.
_RECEIPT_WORDS = re.compile(
    r"\b(?:pump|gallons?|gal\b|diesel|unleaded|def\b|swiped|chip\b|auth(?:orization)?\.?\s*(?:no|code|#)|appr\s*code|"
    r"tkt\b|ticket|register\b|cashier|receipt|tch\s*fleet|fleet\s*card|change\s+due|approved|customer\s+copy|auth\b|invn\b|amnt\b|"
    r"debit\s+sale|batch\s*#|rrn\b|trans(?:action)?\s*#|store\s*[#h]|station\b|"
    # Shop, restaurant and card-terminal words (owner's scanned store receipts, 2026-12-14).
    r"contactless|cardholder|pin\s+verified|entry\s+method|approval\s+code|application\s+(?:id|label)|"
    r"card\s+reader|aid\s*:?\s*a0{4}|us\s+debit|cash\s*back|items?\s+sold|guest\s+count|server\s*:|"
    r"check\s*#|table\s*(?:\d|#|$)|surcharge|suggested\s+tip|tip\s+amount|thank\s+you\s+for\s+(?:shopping|visiting)|"
    r"take-?out|transaction\s+type|tend\b|tender\b|survey\b|"
    # Supermarket and big-box tills (grocery test layouts, 2026-12-15).
    r"store\s+card|card\s+savings|you\s+saved|total\s+savings|coupons?\b|ebt\b|snap\b|bottle\s+deposit|"
    r"\b(?:tc|st|op|te|tr)#|change\s+\$?\d|number\s+of\s+items|member\s+\d{6,}|"
    # Hardware and other shops: "SALE Receipt # 123", "RETURN POLICY", "DEBIT  152.92".
    r"sale\s+receipt|return\s+policy|returns?\s+with(?:in)?\b|(?:^|\n)\W*(?:debit|charge)\s+\$?\d|"
    # Cafe and restaurant checks ("Closed Check", "Host: ...", "Order Type: To Go", tester photo 2026-12-17).
    r"closed\s+check|check\s+closed|host\s*:|server\s*#|order\s+type|(?:to\s+go|dine[\s-]?in|take\s*away)\s+total|"
    r"visa\s*[x*]{2})", re.I)

# Chains seen on US fuel/truck-stop and shop receipts. Matched loosely because their names are
# often in a logo that OCR reads with noise ("VY Loves", "S/ Loves.", "H ove's Rewards").
_BRANDS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(?<![a-z])l?ove'?s\b(?!\s+(?:you|it|to)\b)", re.I), "Love's"),
    (re.compile(r"\bTA\s+express\b|\btravel\s*centers?\s+of\s+america\b|\bTA\s+travel\s*center", re.I), "TA"),
    (re.compile(r"\bpetro\s+(?:stopping|travel)\b", re.I), "Petro"),
    (re.compile(r"\bpilot\s+(?:travel|flying)\b|\bpilot\s*#\s*\d", re.I), "Pilot"),
    (re.compile(r"\bflying\s*j\b", re.I), "Flying J"),
    (re.compile(r"\bspeedway\b", re.I), "Speedway"),
    (re.compile(r"\bshell\b(?=\s*#|\s+oil|\s+station|\s+\d)", re.I), "Shell"),
    (re.compile(r"\bchevron\b", re.I), "Chevron"),
    (re.compile(r"\bexxon(?:mobil)?\b", re.I), "Exxon"),
    (re.compile(r"\bcircle\s*k\b", re.I), "Circle K"),
    (re.compile(r"\bquik\s*trip\b|\bkwik\s*trip\b", re.I), "QuikTrip"),
    (re.compile(r"\bsapp\s+bros\b", re.I), "Sapp Bros"),
    (re.compile(r"\broad\s+ranger\b", re.I), "Road Ranger"),
    (re.compile(r"\bbuc-?ee'?s\b", re.I), "Buc-ee's"),
    (re.compile(r"\bcasey'?s\s+general\b", re.I), "Casey's"),
    (re.compile(r"\bsunoco\b", re.I), "Sunoco"),
    (re.compile(r"\bmarathon\s+(?:petroleum|gas)\b", re.I), "Marathon"),
    (re.compile(r"\bvalero\b", re.I), "Valero"),
    (re.compile(r"\bambest\b", re.I), "AmBest"),
    # Shop chains (owner's store receipts, 2026-12-14): the name is in the logo, so OCR misses
    # the header but the chain's name is printed again in the footer or web address.
    (re.compile(r"\bwal-?mart\b|\bWM\s+Supe", re.I), "Walmart"),
    (re.compile(r"\bwalgreens?\b", re.I), "Walgreens"),
    (re.compile(r"\bmcdonald'?s\b|\bmymcdonald", re.I), "McDonald's"),
    # "Northgate 41" (store number line) or the web address read as "northgatenar ket .com".
    (re.compile(r"\bnorthgate\s*[mn]?ar\s*ket\b|^\W*northgate\s+\d{1,3}\W*$", re.I), "Northgate Market"),
    (re.compile(r"\bpublix\b", re.I), "Publix"),
    (re.compile(r"\bcostco\b", re.I), "Costco"),
    (re.compile(r"\bhome\s*depot\b", re.I), "The Home Depot"),
    (re.compile(r"\bwinn-?dixie\b", re.I), "Winn-Dixie"),
    # The bullseye logo has no letters; the footer's survey site and wording name the chain.
    (re.compile(r"\binform\s*target\b|\btarget\s+run\b|\btarget\s+circle\b|\btarget\.com\b", re.I), "Target"),
]

# Lines that name the BUYER (the trucking company, its city), never the shop.
_BUYER_LINE = re.compile(r"trucking\s*company|company\s*nam|cust(?:omer)?\s*[:#]|\bcust:|sold\s+to|bill(?:ed)?\s+to|"
                         r"billing\s+company|ship\s+to|vehicle|driver|truck\s*(?:no|number|#)", re.I)
# A header line "SPEEDWAY 7FLEET #47234" / "TA Express White Hills #0292" / "SHELL #675 /...".
_HEADER_STORE = re.compile(r"^\W{0,3}([A-Za-z][A-Za-z0-9&'.\- ]{1,40}?)\s*#\s*\d{2,6}\b")

# "INVOICE# 39056" and how OCR garbles it: "INVOICEH", "INVOICEN", "TNVOTCE+", "¡NVOLCEH", "2 JICE#".
_RECEIPT_INVOICE = re.compile(
    r"(?<![A-Za-z])(?:[il1t¡!|]?nvo[il1t|]ce|jice)\s*(?:#|\$|h|n|r|\+|no\.?|number)?\s*[:.]?\s*(\d[\d ]{2,14}\d)(?!\d)", re.I)
# Fallback: a ticket or receipt number (used, but flagged). "Auth No" is never an invoice number.
_TICKET = re.compile(r"\b(?:tkt|ticket|receipt|trans(?:action)?|ref)\s*(?:#|no\.?|number)?\s*[:.]?\s*#?\s*(\d{4,14})\b", re.I)

_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
# "06-Dec-2026" (Clover and other card terminals)
_DAY_MONTH_DATE = re.compile(r"\b(\d{1,2})[- ](jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[- ](\d{4})\b", re.I)
_WORD_DATE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})\b", re.I)
_US_NUMERIC_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])")

_MONEY = re.compile(r"(?<![\d.,])\$?\s?(\d{1,3}(?:,\d{3})*|\d+)[.,](\d{2})(?!\d)")
# Lines that repeat the amount actually paid: subtotal, payment, card amount.
_MARGIN = r"^(?:\W{0,6}|\W{0,3}[A-Za-z0-9@]{1,2}\W{1,6})"
_SUBTOTAL_LINE = re.compile(_MARGIN + r"(?:sub\s*-?\s*t\w{0,5}|sale\s+total|subtot\w*)\b", re.I)
_PAID_LINE = re.compile(r"\b(?:received|tch\s*fleet|payments?\s+received|amount|amnt|fleet\s*card|debit|credit|"
                        r"visa(?:[x*]+)?|mastercard(?:[x*]+)?|cash|contactless|method|purchase)\b", re.I)   # "VISA**" read as "VISAxx"
# A scan's margin often adds a stray mark before the label ("7 Total Due", "4 SubTotal"), and OCR
# reads the "l" as "]" ("Tota]").
_TOTAL_LINE = re.compile(_MARGIN + r"(?:[a-z]?ota[l\]|1]|total|balance(?:\s+due)?)(?![a-z])", re.I)
# "Total Savings: -$1.59", "Your Total Savings $1.59": money saved, never the total (Whole Foods).
_SAVINGS_LINE = re.compile(r"sav\s*ings?\b|you\s+saved", re.I)
# "Total Bottle Deposit $0.10", "Total Discount", "Total Coupons", "Total Items 11": a total of one part
# of the receipt, never the amount paid (Trader Joe's photo, 2026-12-23).
_PART_TOTAL_LINE = re.compile(r"total\s+(?:bottle\s+|can\s+|crv\s+)?deposits?\b|\bbottle\s+deposit|"
                              r"total\s+(?:discounts?|coupons?|items?|qty|quantity|crv)\b", re.I)
# "Net Sales: $17.33" then "Bag Fee: $0.10EA $0.10": the sale after savings, before fees and tax.
_NET_SALES_LINE = re.compile(r"\bnet\s*sales?\b", re.I)
_FEE_LINE = re.compile(r"\bbag\s*fee\b", re.I)
# "To Go Total  19.60" on cafe checks (tester photo, 2026-12-17): read as the total only when its
# amount is clearly printed, so the older checks for faint totals ("Take-Out Total 6.5") are unchanged.
_ORDER_TOTAL_LINE = re.compile(_MARGIN + r"(?:to\s*go|dine[\s-]?in)\s+total\s+\$?\d+[.,]\d{2}\W{0,3}$", re.I)
# "Tip Amount $12.75", "Suggested Tip: 22% (Tip $7.38 Total $43.29)": never the total or the payment.
_SUGGESTED_TIP = re.compile(r"suggest|\d\s*%|\(\s*tip", re.I)
_TIP_LINE = re.compile(r"\btip\b|\bgratuity\b|^\W*t[il1]?p\s*:", re.I)   # "Tp:  13.68" is "Tip:"
_TAX_LINE = re.compile(r"\b(?:sales\s+)?ta[xy]\d?\b", re.I)
# "HAVE $0.26 FUEL TAX PER GALLON" is information about the pump price, not tax charged.
_INFO_TAX = re.compile(r"per\s+gal|/\s*gal|included|incl\.?", re.I)
# Payment lines ("TCH Fleet", the card) are never the shop.
_PAYMENT_NAME = re.compile(r"\b(?:tch|fleet|visa|master\s*card|amex|debit|credit|swiped|auth|card)\b", re.I)


def is_receipt(text: str) -> bool:
    return len({m.group(0).lower() for m in _RECEIPT_WORDS.finditer(text)}) >= 3


@dataclass
class ReceiptFix:
    supplier: str | None = None
    invoice_number: str | None = None
    invoice_date: str | None = None
    total: str | None = None
    subtotal: str | None = None
    tax: str | None = None
    tip: str | None = None      # a tip written on the slip: part of the total paid
    discount: str | None = None  # "Total Savings -$1.59": taken off the subtotal
    review: set[str] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)


def _amounts(line: str) -> list[Decimal]:
    out = []
    for whole, cents in _MONEY.findall(line):
        try:
            out.append(Decimal(whole.replace(",", "") + "." + cents))
        except InvalidOperation:
            pass
    return out


# Words that label a number on a receipt ("Receipt #1001", "Sales Receipt # 22", "Invoice No #5",
# "Check #29", "Register #3"). A header made only of these is not the shop's name.
_LABEL_WORDS = frozenset("""
    store stope stofe no nr num number unit check chk table order guest server ticket tkt seat ref reference
    trans transaction txn trx tran terminal register reg lane ks receipt rcpt reciept invoice inv bill sale
    sales doc document folio cashier tab station pos till id job account acct customer cust member visit
""".split())


def _label_only(name: str) -> bool:
    words = re.findall(r"[a-z]+", name.lower())
    return bool(words) and all(w in _LABEL_WORDS for w in words)


def _seller_lines(lines: list[str]) -> list[str]:
    """Everything before the buyer details start (the shop's own part of the receipt)."""
    return [ln for ln in lines if not _BUYER_LINE.search(ln)]


def _name_above(seller: list[str], branch: str) -> str | None:
    """"BULKWAY WHOLESALE CLUB" printed above "NORTHGATE #469": the line with the number is the
    branch (its town), the store's own name is the line above it."""
    i = seller.index(branch)
    if i == 0:
        return None
    above = re.sub(r"\s{2,}", " ", seller[i - 1]).strip(" |[](){}.-'\"")
    above = re.sub(r"(?<=[A-Z]{2}) (?:8|4,?) (?=[A-Z]{2})", " & ", above)    # "&" read as 8
    words = re.findall(r"[A-Za-z&']+", above)
    if (len(words) >= 2 and sum(len(w) for w in words) >= 8 and not re.search(r"\d", above)
            and all(len(w) >= 2 or w == "&" for w in words) and not _label_only(above)):
        return above
    return None


def _supplier(lines: list[str], current: str | None) -> tuple[str | None, str | None]:
    """(supplier, how) from the header with a store number, or a known chain name."""
    seller = _seller_lines(lines)
    dropped = bool(current and _PAYMENT_NAME.search(current))
    if dropped:
        current = None
    buyer_text = " ".join(ln for ln in lines if _BUYER_LINE.search(ln)).lower()
    for ln in seller[:4]:
        if current and len(re.sub(r"[^A-Za-z]", "", current)) >= 4 and current.lower() in ln.lower() \
                and not _HEADER_STORE.match(ln) and not _label_only(current):
            break     # the shop's own name comes first; a "BRANCH #123" line below it is the location
        m = _HEADER_STORE.match(ln)
        if m:
            name = re.sub(r"\s{2,}", " ", m.group(1)).strip(" .-")
            if len(re.sub(r"[^A-Za-z]", "", name)) >= 2 and not _label_only(name):
                above = _name_above(seller, ln)
                return (above, "header") if above else (name, "header")
    for pattern, brand in _BRANDS:
        if any(pattern.search(ln) for ln in seller):
            return brand, "brand"
    if current and current.lower() in buyer_text:
        return None, "buyer"     # the extractor picked the buyer: drop it, never show the buyer as the shop
    return current, ("payment" if dropped else None)


def _invoice_number(text: str) -> tuple[str | None, str | None]:
    m = _RECEIPT_INVOICE.search(text)
    if m:
        return m.group(1).replace(" ", ""), "invoice"
    for line in text.splitlines():
        if re.search(r"\bauth", line, re.I):
            continue
        t = _TICKET.search(line)
        if t:
            return t.group(1), "ticket"
    return None, None


def _valid(y: int, mo: int, d: int) -> str | None:
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


# "Respond by 12/29/26", "Expires 01/15/2027", "Return by ...": a date after the purchase, never its date.
_DEADLINE_WORDS = re.compile(r"\b(?:respond|reply)\s+by\b|\breturn\s+by\b|\bredeem\s+by\b|\buse\s+by\b|\bexpires?\b|"
                             r"\bvalid\s+(?:until|thru|through)\b|\bgood\s+(?:until|thru|through)\b|\boffer\s+ends\b", re.I)


def _deadline_lines(text: str) -> str:
    """The text with deadline lines blanked out (same length, so positions keep their meaning)."""
    return "\n".join(" " * len(ln) if _DEADLINE_WORDS.search(ln) else ln for ln in text.split("\n"))


def _deadline_dates(text: str) -> set[str]:
    out = set()
    for ln in text.split("\n"):
        if _DEADLINE_WORDS.search(ln):
            for m in _US_NUMERIC_DATE.finditer(ln):
                y = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
                got = _valid(y, int(m.group(1)), int(m.group(2)))
                if got:
                    out.add(got)
    return out


def _date(text: str) -> str | None:
    text = _deadline_lines(text)
    m = _WORD_DATE.search(text)
    if m:
        got = _valid(int(m.group(3)), _MONTHS[m.group(1).lower()[:3]], int(m.group(2)))
        if got:
            return got
    m = _DAY_MONTH_DATE.search(text)
    if m:
        got = _valid(int(m.group(3)), _MONTHS[m.group(2).lower()[:3]], int(m.group(1)))
        if got:
            return got
    for m in _US_NUMERIC_DATE.finditer(text):
        a, b, y = int(m.group(1)), int(m.group(2)), m.group(3)
        year = int(y) + (2000 if len(y) == 2 else 0)
        if not 2000 <= year <= date.today().year + 1:
            continue
        got = _valid(year, a, b)      # US receipts print month first
        if got:
            return got
    return None


_ITEMS_HEADER = re.compile(r"\b(?:qty|name|description|item)\b.*\b(?:price|total|amount)\b", re.I)
_NOT_AN_ITEM = re.compile(r"pump|gal|price|qty|rate|@|/\s*gal|^\W*\d+\W*$", re.I)


def _items_sum(lines: list[str]) -> Decimal | None:
    """Sum of the item lines between the items header and the subtotal ("DIESEL 275.04", "DEF 12.55")."""
    start = next((i for i, ln in enumerate(lines) if _ITEMS_HEADER.search(ln)), None)
    if start is None:
        return None
    items: list[Decimal] = []
    for ln in lines[start + 1:]:
        if _SUBTOTAL_LINE.search(ln) or _TOTAL_LINE.search(ln) or _TAX_LINE.search(ln):
            break
        if _NOT_AN_ITEM.search(ln) or not re.search(r"[A-Za-z]{2}", ln):
            continue
        found = _amounts(ln)
        if found:
            items.append(found[-1])
    return sum(items) if len(items) >= 1 else None


_RATED_TAX = re.compile(r"\bta[xy]\b\D{0,12}?(\d{1,2}[.,]\d{1,5})\s*%?\s+on\s+\$?\s?(\d{1,5}[.,]\d{2})\b", re.I)
_LOOKALIKE = {frozenset(p) for p in ("68", "38", "56", "08", "17", "58", "89", "69", "35")}


def _rated_tax(lines: list[str]) -> Decimal | None:
    """The tax worked out from "TAX 11.25000 on $6.00" (rate and the amount it applies to), or None."""
    for ln in lines:
        m = _RATED_TAX.search(ln)
        if m:
            rate = Decimal(m.group(1).replace(",", "."))
            base = Decimal(m.group(2).replace(",", "."))
            if 0 < rate < 30 and base > 0:
                return (base * rate / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return None


_PRINTED_RATE = re.compile(r"(\d{1,2}[.,]\d{1,4}|\d{1,2})\s*%")


def _rate_confirms(lines: list[str], subtotal: Decimal, tax: Decimal) -> str | None:
    """"CA 10.250% Sales Tax": does the printed rate give exactly this tax, on the subtotal or on the
    items not marked "N" (untaxed)? Returns a description of the rate ("10.25% tax rate"), or None."""
    untaxed = sum((a for ln in lines if re.search(r"\d[.,]\d{2}\s*N\s*$", ln) for a in _amounts(ln)[-1:]), Decimal(0))
    rates = {Decimal(m.group(1).replace(",", ".")) for ln in lines if _TAX_LINE.search(ln) for m in _PRINTED_RATE.finditer(ln)}
    for rate in rates:
        if not 0 < rate < 30:
            continue
        for base, what in ((subtotal, ""), (subtotal - untaxed, " on the taxed items")):
            if base > 0 and (base * rate / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == tax:
                return f"{format(rate.normalize(), 'f')}% tax rate{what}"
    return None


def _one_digit_misread(a: Decimal, b: Decimal) -> bool:
    x, y = f"{a:.2f}", f"{b:.2f}"
    diff = [(p, q) for p, q in zip(x, y) if p != q]
    return len(x) == len(y) and len(diff) == 1 and frozenset(diff[0]) in _LOOKALIKE


def _only_on_savings_lines(lines: list[str], value: Decimal) -> bool:
    found = [ln for ln in lines if value in _amounts(ln)]
    return bool(found) and all(_SAVINGS_LINE.search(ln) or _PART_TOTAL_LINE.search(ln) for ln in found)


def _total(lines: list[str], total: str | None, subtotal: str | None, tax: str | None) -> tuple[str | None, str | None, str | None]:
    """(total, subtotal, note). A receipt prints the amount paid several times (subtotal + tax, total,
    payment line, item lines). An amount confirmed by two of them wins over a total line that disagrees."""
    subs = [a for ln in lines if _SUBTOTAL_LINE.search(ln) for a in _amounts(ln)[-1:]]
    paid = [a for ln in lines if _PAID_LINE.search(ln) and not _TAX_LINE.search(ln) and not _TIP_LINE.search(ln)
            for a in _amounts(ln)[-1:]]
    # A tip actually added on the slip ("Tip Amount $12.75"), not the suggested-tip table.
    tips = [a for ln in lines if _TIP_LINE.search(ln) and not _SUGGESTED_TIP.search(ln)
            for a in _amounts(ln)[-1:]]
    taxes = [a for ln in lines if _TAX_LINE.search(ln) and not _INFO_TAX.search(ln) for a in _amounts(ln)[-1:]]
    tax_value = Decimal(tax) if tax else (taxes[0] if taxes else Decimal("0"))
    rated = _rated_tax(lines)
    if rated is not None and not tax:
        # "CA TAX 11.25000 on $6.00" with the tax amount itself unreadable: the only amount on the
        # line is then the amount taxed, never the tax.
        tax_value = rated
    sub_value = Decimal(subtotal) if subtotal else (subs[0] if subs else None)
    expected = sub_value + tax_value if sub_value is not None else None
    if expected is not None and len(tips) == 1:
        expected += tips[0]      # the total due includes the tip written on the slip
    items = _items_sum(lines)
    items_total = items + tax_value if items is not None else None
    loose = [a for ln in lines if (_TOTAL_LINE.search(ln) or _ORDER_TOTAL_LINE.search(ln))
             and not _TAX_LINE.search(ln) and not _TIP_LINE.search(ln) and not _SAVINGS_LINE.search(ln)
             and not _PART_TOTAL_LINE.search(ln)
             for a in _amounts(ln)[-1:]]
    if total and _only_on_savings_lines(lines, Decimal(total)):
        total = None      # "Your Total Savings $1.59" taken for the total
    current = Decimal(total) if total else (loose[0] if loose else None)
    from_loose = total is None and current is not None
    # "Total $512.1": a money amount printed with one decimal digit is a misread, so it gets no vote.
    misread = any(re.search(r"\d[.,]\d\s*$", ln) for ln in lines
                  if _TOTAL_LINE.search(ln) and not _TAX_LINE.search(ln) and not _TIP_LINE.search(ln))
    # One vote per independent source.
    votes: dict[Decimal, set[str]] = {}
    # With no tax the subtotal and total lines print the same amount and OCR tends to misread both the
    # same way, so together they count as one source.
    same_line = tax_value == 0 and expected is not None and expected == current
    for source, value in (("total", None if misread else current), ("subtotal", None if same_line else expected),
                          ("items", items_total)):
        if value is not None:
            votes.setdefault(value, set()).add(source)
    for value in set(paid):
        votes.setdefault(value, set()).add("payment")
    net = [a for ln in lines if _NET_SALES_LINE.search(ln) for a in _amounts(ln)[-1:]]
    if len(net) == 1:
        fees = sum((a for ln in lines if _FEE_LINE.search(ln) for a in _amounts(ln)[-1:]), Decimal(0))
        votes.setdefault(net[0] + fees + tax_value, set()).add("net sales")
    if expected is not None and expected != current:
        # "otal, 172-80" / "TEND 172080": the total line's digits match subtotal plus tax exactly,
        # only the decimal point was misread.
        want = f"{expected:.2f}".replace(".", "")
        for ln in lines:
            if (_TOTAL_LINE.search(ln) or _PAID_LINE.search(ln) or re.search(r"\btend", ln, re.I)) \
                    and not _TAX_LINE.search(ln) and not _TIP_LINE.search(ln) \
                    and re.search(r"(?<!\d)" + want[:-2] + r"\D?" + want[-2:] + r"(?!\d)", ln):
                votes.setdefault(expected, set()).add("total line")
                break
    # "VISA** 19:60": OCR read the payment's decimal point as a colon. Too like a time of day to be
    # read as money on its own, so it only confirms an amount already found that it matches exactly.
    for ln in lines:
        if _PAID_LINE.search(ln) and not _TAX_LINE.search(ln) and not _TIP_LINE.search(ln):
            colon = re.search(r"(?<![\d:])(\d{1,4}):(\d{2})\W{0,2}$", ln)
            if colon and not re.search(r"\b[ap]\.?m\b", ln, re.I):
                value = Decimal(f"{colon.group(1)}.{colon.group(2)}")
                if value in votes and value > 0:
                    votes[value].add("payment")
    if (rated is not None and expected is not None and tax_value == rated and expected != current
            and (current is None or _one_digit_misread(current, expected))):
        # (current None: the total line itself is unreadable, "TOTAL $6.€é")
        # "TOTAL $6.66" for 6.68: the printed tax rate and amount taxed make it 6.68, and the two
        # differ only by one look-alike digit (6/8, 3/8, 5/6 ...) on a photo (Target, 2026-12-19).
        votes.setdefault(expected, set()).add("tax rate")
    if current == 0 and any(v > 0 and "payment" in votes[v] for v in votes):
        votes.pop(current, None)     # see the "Total: $0.00" note below
    best = max(votes, key=lambda v: (len(votes[v]), "total" in votes[v], "subtotal" in votes[v]), default=None)
    support = len(votes.get(best, ())) if best is not None else 0
    if misread and best is not None and best != current and "subtotal" in votes[best]:
        support = max(support, 2)    # the only readable total-like line is the subtotal (plus tax)
    # "Total: $0.00" on a receipt that was paid $18.02: a misread line (often the tax line) never wins
    # over money that was actually paid (Re-check 21, Northgate). Used, but flagged for checking.
    if current == 0 and best is not None and best > 0 and "payment" in votes[best]:
        support = max(support, 2)
    sub_out = subtotal
    if best is not None and support >= 2 and best != current:
        if sub_value is not None and sub_value + tax_value != best and items is not None and items + tax_value == best:
            sub_out = str(items)     # the subtotal line was misread the same way; the items confirm the amount
        elif not subtotal and sub_value is not None:
            sub_out = str(sub_value)
        sources = " and ".join(sorted(votes[best] - {"total"})).replace("subtotal", "subtotal plus tax")
        verb = "agree on" if " and " in sources else "shows"     # "the payment shows 18.02"
        if current is None:
            return str(best), sub_out, (f"No total line could be read; the {sources} {verb} {best}, which was used. "
                                        "Check it against the receipt.")
        return str(best), sub_out, (f"The total line read as {current}, but the {sources} {verb} {best}; {best} "
                                    "was used. Check it against the receipt.")
    if current is not None and support < 2:
        return str(current), subtotal, ("The total could not be cross-checked against another line of the receipt "
                                        "(subtotal, items or payment); check it against the receipt.")
    if from_loose:
        # A blurry "Total" label: flagged unless subtotal + tax (+ tip) confirms the amount ("" = use, no note).
        return str(current), (str(sub_value) if sub_value is not None and not subtotal else subtotal), \
            ("" if support >= 2 else "The total was read from an unclear 'Total' line; check it against the receipt.")
    if current is None and paid:
        return str(paid[0]), subtotal, ("No 'Total' line could be read; the amount on the payment line was used. "
                                        "Check it against the receipt.")
    return total, subtotal, None


def _subtotal_from_items(text: str, fix: "ReceiptFix", worked_tax: bool) -> None:
    """"SUBTOTAL 26.95" for 25.95: when the item prices add up exactly to an amount one look-alike
    digit away from the subtotal, and that amount plus the tax gives the total, the subtotal was
    misread (Marshalls photo, 2026-12-19). Only used when exactly one such amount fits. A tax that
    was worked out from the misread subtotal is worked out again."""
    sub, total = Decimal(fix.subtotal), Decimal(fix.total)
    tax = None if worked_tax or fix.tax is None else Decimal(fix.tax)
    first, _ = receipt_items(text, fix.subtotal, fix.total, None if worked_tax else fix.tax, fix.tip)
    if first and sum(Decimal(i["line_total"]) for i in first) == sub:
        return
    text_sub = f"{sub:.2f}"
    fits = []
    for k, ch in enumerate(text_sub):
        for pair in _LOOKALIKE:
            if ch not in pair:
                continue
            other = next(iter(pair - {ch}))
            try:
                candidate = Decimal(text_sub[:k] + other + text_sub[k + 1:])
            except Exception:
                continue
            if candidate <= 0:
                continue
            if worked_tax:
                if not 0 < total - candidate <= candidate * Decimal("0.2"):
                    continue
            elif tax is None or candidate + tax != total:
                continue
            items, _ = receipt_items(text, f"{candidate:.2f}", fix.total, None if worked_tax else fix.tax, fix.tip)
            if len(items) >= 3 and sum(Decimal(i["line_total"]) for i in items) == candidate:
                fits.append(candidate)
    if len(fits) != 1:
        return
    summed = fits[0]
    if worked_tax:
        fix.tax = f"{total - summed:.2f}"
        fix.notes = [n for n in fix.notes if not n.startswith("The tax amount could not be read")]
        fix.notes.append(f"The tax amount could not be read; it was worked out as the total minus the "
                         f"subtotal ({fix.tax}). Check it against the receipt.")
    fix.notes.append(f"The subtotal read as {sub:.2f}, but the item prices add up to {summed:.2f}, which "
                     f"matches the total; {summed:.2f} was used. Check it against the receipt.")
    fix.subtotal = f"{summed:.2f}"
    fix.review.add("subtotal")


def receipt_fix(text: str, lines: list[str], *, supplier: str | None, invoice_number: str | None,
                invoice_date: str | None, subtotal: str | None, tax: str | None, total: str | None) -> ReceiptFix | None:
    """Corrections for a till/fuel receipt, or None if the text is not one."""
    if not is_receipt(text):
        return None
    info_taxes = {a for ln in lines if _TAX_LINE.search(ln) and _INFO_TAX.search(ln) for a in _amounts(ln)}
    if tax is not None and Decimal(tax) in info_taxes:
        tax = None       # the per-gallon fuel tax note was taken as the tax: it is not a charge
    fix = ReceiptFix(tax=tax, supplier=supplier, invoice_number=invoice_number, invoice_date=invoice_date,
                     total=total, subtotal=subtotal)
    name, how = _supplier(lines, supplier)
    if how in ("header", "brand") and name != supplier:
        fix.supplier = name
        fix.review.add("supplier_name")
        fix.notes.append(f"Supplier '{name}' was read from the receipt's "
                         + ("header" if how == "header" else "store name or logo") + "; confirm it.")
    elif how == "payment":
        fix.supplier = None
        fix.notes.append("The name found was part of the payment details (card or fleet account), "
                         "so it was not used as the supplier.")
    elif how == "buyer":
        fix.supplier = None
        fix.notes.append("The name found looked like the buyer (it appears next to the customer details), "
                         "so it was not used as the supplier.")
    if not invoice_number or not re.search(r"\d", invoice_number):
        number, kind = _invoice_number(text)
        if number:
            fix.invoice_number = number
            if kind == "ticket":
                fix.review.add("invoice_number")
                fix.notes.append(f"No invoice number is printed; the ticket/receipt number {number} was used. Confirm it.")
    if invoice_date and invoice_date in _deadline_dates(text):
        # "Respond by 12/29/26" (a survey deadline) was taken as the date (Marshalls, 2026-12-19).
        found = _date(text)
        if found and found != invoice_date:
            fix.invoice_date = found
            fix.notes.append(f"{invoice_date} is a deadline printed on the receipt (survey or return); "
                             f"the purchase date {found} was used.")
    elif not invoice_date:
        found = _date(text)
        if found:
            fix.invoice_date = found
    if fix.invoice_date and int(fix.invoice_date[:4]) < date.today().year - 5:
        fix.review.add("invoice_date")
        fix.notes.append(f"The date {fix.invoice_date} is more than five years old; the year may be misread. Check it.")
    worked_tax = False
    rated = _rated_tax(lines)
    if rated is not None and tax and Decimal(tax) != rated and _one_digit_misread(Decimal(tax), rated):
        # "CA TAX 11.25000 on $6.00  $0.66": the rate and the amount it applies to are printed on the
        # tax line itself and make 0.68; a faded 8 read as 6 (Target photo, 2026-12-22). Flagged.
        fix.notes.append(f"The tax line read as {tax}, but the rate and amount printed on the same line make "
                         f"{rated}; {rated} was used. Check it against the receipt.")
        fix.tax, tax = str(rated), str(rated)
        fix.review.add("tax")
    new_total, new_sub, note = _total(lines, total, subtotal, tax)
    if note is not None:
        fix.total, fix.subtotal = new_total, new_sub
        if note:
            fix.review.add("total")
            fix.notes.append(note)
    if fix.tax is None and fix.total and fix.subtotal and not any(_TIP_LINE.search(ln) for ln in lines) \
            and any(_TAX_LINE.search(ln) and not _INFO_TAX.search(ln) for ln in lines):
        # "Sales Tax  0035" for 2.25: a tax line is printed but its amount is unreadable. With the
        # subtotal and total both read, the tax is what lies between them (Marshalls, 2026-12-19).
        rest = Decimal(fix.total) - Decimal(fix.subtotal)
        if 0 < rest <= Decimal(fix.subtotal) * Decimal("0.2"):
            fix.tax = f"{rest:.2f}"
            fix.review.add("tax")
            fix.notes.append(f"The tax amount could not be read; it was worked out as the total minus the "
                             f"subtotal ({fix.tax}). Check it against the receipt.")
            worked_tax = True
            rate = _rate_confirms(lines, Decimal(fix.subtotal), Decimal(fix.tax))
            if rate:
                # The worked-out tax is exactly the printed rate on the taxed amount, so subtotal, rate
                # and total agree: the total is cross-checked after all (Marshalls photo, 2026-12-22).
                cross = "The total could not be cross-checked"
                if any(n.startswith(cross) for n in fix.notes):
                    fix.notes = [n for n in fix.notes if not n.startswith(cross)]
                    fix.review.discard("total")
                fix.notes[-1] = (f"The tax amount could not be read; it was worked out as the total minus the subtotal "
                                 f"({fix.tax}), which is exactly the {rate} printed on the receipt. Check it against the receipt.")
    if fix.total and fix.subtotal:
        _subtotal_from_items(text, fix, worked_tax)
    tips = [a for ln in lines if _TIP_LINE.search(ln) and not _SUGGESTED_TIP.search(ln) for a in _amounts(ln)[-1:]]
    if len(tips) == 1 and tips[0] > 0 and fix.total and Decimal(fix.total) > tips[0]:
        fix.tip = str(tips[0])
    unread = _unread_tip(lines, fix.subtotal, fix.tax)
    if unread and not tips:
        fix.total, fix.tip = str(unread[0]), str(unread[1])
        fix.review.add("tip")
        fix.notes = [n for n in fix.notes if not n.startswith("The total line read as")]
        fix.notes.append(f"The tip amount could not be read; it was worked out as the total {unread[0]} minus "
                         f"the subtotal and tax ({unread[1]}). Check it against the receipt.")
    if fix.total is None:
        short = _short_total(lines)
        if short is not None:
            fix.total = str(short)
            fix.review.add("total")
            fix.notes.append(f"The total was printed faintly (read as {short.normalize():f}); {short} was used. "
                             "Check it against the receipt.")
            # The subtotal on the same receipt lost its last digit the same way ("Subtotal 9 1" for 9.10).
            for ln in lines:
                m = re.search(r"(?<![\d.,])\$?(\d{1,5})[.,\s](\d)\W{0,2}$", ln)
                if _SUBTOTAL_LINE.search(ln) and m:
                    sub = Decimal(f"{m.group(1)}.{m.group(2)}0")
                    tax_now = Decimal(fix.tax or tax or "0")
                    if sub + tax_now == short and str(sub) != (fix.subtotal or subtotal):
                        fix.subtotal = str(sub)
                        fix.review.add("subtotal")
                        fix.notes.append(f"The subtotal was printed faintly (read as {sub.normalize():f}); {sub} was "
                                         "used, which with the tax makes the total. Check it against the receipt.")
                    break
    _sanity(fix, lines)
    if fix.supplier and fix.supplier == fix.supplier.upper():
        # "DEALWISE FASHION 8 HOME" / "4, HOME": OCR reads the "&" between two names as 8 or 4.
        fix.supplier = re.sub(r"(?<=[A-Z]{2}) (?:8|4,?) (?=[A-Z]{2})", " & ", fix.supplier)
    return fix


def _unread_tip(lines: list[str], subtotal: str | None, tax: str | None) -> tuple[Decimal, Decimal] | None:
    """A restaurant slip whose "Tip:" amount could not be read (a handwritten or faint tip, or OCR
    reading "7.77" as "AT"), with the "Total:" printed below it: (total, tip). The total is the
    amount below the tip line; the tip is that total minus subtotal and tax. Only when the tip
    comes out between 0 and half of the bill."""
    if subtotal is None:
        return None
    base = Decimal(subtotal) + (Decimal(tax) if tax else Decimal("0"))
    for i, ln in enumerate(lines):
        if _TIP_LINE.search(ln) and not _SUGGESTED_TIP.search(ln) and not _amounts(ln):
            for later in lines[i + 1:i + 4]:
                if _TOTAL_LINE.search(later) and not _TAX_LINE.search(later) and not _TIP_LINE.search(later):
                    found = _amounts(later)
                    if found and base < found[-1] <= base * Decimal("1.5"):
                        return found[-1], found[-1] - base
                    return None
            return None
    return None


def _short_total(lines: list[str]) -> Decimal | None:
    """ "Take-Out Total 9.7" and "TRANSACTION AMOUNT 9.7": OCR dropped the last 0. Used only when the
    same one-decimal amount is printed on two or more total or payment lines."""
    seen: dict[Decimal, int] = {}
    for ln in lines:
        if _TIP_LINE.search(ln) or _TAX_LINE.search(ln) or not (_TOTAL_LINE.search(ln) or _PAID_LINE.search(ln)
                                                                or re.search(r"\btotal\b", ln, re.I)):
            continue
        m = re.search(r"(?<![\d.,])\$?(\d{1,5})[.,](\d)\s*$", ln)
        if m:
            value = Decimal(f"{m.group(1)}.{m.group(2)}0")
            seen[value] = seen.get(value, 0) + 1
    found = [v for v, n in seen.items() if n >= 2]
    return found[0] if len(found) == 1 else None


def _sanity(fix: ReceiptFix, lines: list[str]) -> None:
    """A subtotal or tax larger than the total is a misread ("$44,959" for $44.95): dropped and flagged,
    never shown as a real amount. A missing tax is filled only when subtotal + tax (+ tip) = total."""
    try:
        total = Decimal(fix.total) if fix.total else None
        sub = Decimal(fix.subtotal) if fix.subtotal else None
        tax = Decimal(fix.tax) if fix.tax else None
    except InvalidOperation:
        return
    if total is None:
        return
    if sub is not None:
        # "Subtotal 18.92 / Total Savings -1.59 / Net Sales 17.33": the savings are a discount, also
        # when fees and tax bring the total back above the subtotal (owner request 2026-12-24:
        # "Subtotal 15.25 / Total Savings -0.98 / Net Sales 14.27 / Bag Fee 0.10 / Tax 1.28 / Total 15.65").
        saved = [a for ln in lines if _SAVINGS_LINE.search(ln) for a in _amounts(ln)[-1:]]
        net = [a for ln in lines if _NET_SALES_LINE.search(ln) for a in _amounts(ln)[-1:]]
        found = next((abs(d) for d in saved if d and net and sub - abs(d) == net[0]), None)
        if found is not None:
            fix.discount = f"{found:.2f}"
            if sub > total:
                return
    if sub is not None and sub > total:
        fix.subtotal, sub = None, None
        fix.review.add("subtotal")
        fix.notes.append("The subtotal could not be read clearly (it came out larger than the total), so it was left empty.")
    if tax is not None and tax > total:
        fix.tax, tax = None, None
        fix.review.add("tax")
        fix.notes.append("The tax could not be read clearly (it came out larger than the total), so it was left empty.")
    if tax is None and sub is not None:
        tips = [a for ln in lines if _TIP_LINE.search(ln) and not _SUGGESTED_TIP.search(ln) for a in _amounts(ln)[-1:]]
        extra = tips[0] if len(tips) == 1 else Decimal("0")
        taxes = []
        for ln in lines:
            if _TAX_LINE.search(ln) and not _INFO_TAX.search(ln):
                for a in _amounts(ln)[-1:]:
                    taxes.append(a)
                    if sub + a + extra == total or sub + a == total:
                        fix.tax = str(a)
                        return
        # "TAX 1  7.000 %  1.35" and "TAX 2  2.000 %  0.20": two rates, both charged.
        if len(taxes) >= 2 and sub + sum(taxes) + extra == total:
            fix.tax = f"{sum(taxes):.2f}"
            return
        # "Sales Tax 339": the decimal point was lost. Used only when those exact digits are what
        # subtotal + tax (+ tip) = total needs.
        for rest in {total - sub - extra, total - sub}:
            if Decimal("0") < rest < total:
                want = f"{rest:.2f}".replace(".", "")
                for ln in lines:
                    if _TAX_LINE.search(ln) and not _INFO_TAX.search(ln) and not _amounts(ln) \
                            and re.search(r"(?<![\d.,])" + want + r"(?![\d.,])", ln):
                        fix.tax = f"{rest:.2f}"
                        fix.review.add("tax")
                        fix.notes = [n for n in fix.notes if not n.startswith("The tax could not be read clearly")]
                        fix.notes.append(f"The tax was read without its decimal point; {fix.tax} matches the subtotal "
                                         "and total, so it was used. Check it against the receipt.")
                        return


# --------------------------------------------------------------------------- receipt item lines
# Till receipts have no table header ("Description  Qty  Price"), so the invoice table reader finds
# nothing on them. Here an item is a line above the Subtotal/Total that ends with a price:
# "fajita a la plancha   $22.66", "2x margarita   $24.72", "REFRIGERANT 080319027790   12.97 X".
# A stray "l" after the price is the paper's edge read as a letter ("13.90   l", tester photo 2026-12-17).
# A stray mark from the paper's edge after the price: "$6.00   )", "$7.99. |" (owner's photos, 2026-12-19).
# After the price: a tax letter ("T", "N"), a column edge read as "|" or "]", or one stray mark
# where a crease or the paper's edge was read as a letter ("$6.00   p", Target photo 2026-12-22).
_ITEM_PRICE = re.compile(r"(?<![\d.,])\$?\s?(\d{1,4})[.,](\d{2})\.?\s*(?:[A-Z]{1,2}\b)?(?:\s*[|\])}]|\s+[l1]|\s+[a-z,;:'`](?![A-Za-z]))?\s*$")
_ONLY_PRICE = re.compile(r"^\W{0,3}\$?\s?(\d{1,4})[.,](\d{2})\s*(?:[A-Z]{1,2})?\s*[|\]]?\s*$")
# The items end at the first Subtotal / Total / Tax / payment line, wherever OCR put stray marks.
_ITEM_STOP = re.compile(r"\bsub\s*-?\s*t(?:o|a)t\w{0,3}|\bsubtata|\bsale\s+total|\bbalance\b|\bamount\s+due|\btotal\b|"
                        r"(?<![A-Za-z])[a-z]?ota[l\]1](?![a-z])|^\W{0,6}(?:\w{1,2}\W{1,6})?ta[xy]\d?\b|\btend\b|"
                        r"^\W{0,6}(?:\w{1,2}\W{1,6})?(?:debit|credit|visa|cash)\b", re.I)
# Lines above the items that also end in a number but are not things bought.
_NOT_ITEM = re.compile(r"\b(?:cashier|server|table|guest|check\s*#|ref\b|ref#|auth|order\s*#|ticket|terminal|"
                       r"transaction|trans\b|station\b|register|lane|store\s*#|tel\b|phone|change|tend|cash\s*back|"
                       r"tip\b|gratuity|discount\s+total|savings|you\s+saved|points|balance|regular\s+price|reg\.?\s+price|"
                       r"return\s+value|was\s+\$?\d|compare\s+at|reg(?:ular)?\s+\$\d|"
                       # "Qty 3 Reg $4.49 ea", "Qty 2 $0.79 ea": the quantity of the item above, not an item
                       r"qty\s*\d+\s+(?:reg\s+)?\$?\d{1,4}[.,]\d{2}\s*ea\b)", re.I)
_DATE_LIKE = re.compile(r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{1,2}:\d{2}")
_QTY_FIRST = re.compile(r"^(\d{1,2})\s*(x\s*|@\s*|\s)(?=[A-Za-z*])", re.I)
_BARCODE = re.compile(r"\s\d{8,14}\b")


def _to_dec(value: str | None) -> Decimal | None:
    try:
        return Decimal(str(value)) if value not in (None, "") else None
    except (InvalidOperation, ValueError):
        return None


def _clean_description(text: str) -> str:
    text = re.sub(r"^[^A-Za-z0-9*]+", "", text)                 # margin marks: "™ ", "| ", ": "
    text = re.sub(r"^(?:[A-Za-z]{1,2}|\d)\s+(?=\d{1,2}\s*x\s)", "", text, flags=re.I)   # "™ 2x" read as "m 2x"
    text = re.sub(r"^[A-Za-z]\s+(?=\S{2,})", "", text)          # one stray letter from the margin: "a IGERANT"
    text = _BARCODE.sub(" ", text)
    text = re.sub(r"^(?:E\s+)?\d{5,14}\s+(?=\S*[A-Za-z])", "", text.strip())   # "E 1322195 KS PAPER TWL": item number
    text = re.sub(r"(?:\s+(?:[A-Z]|[=|]))+\s*$", "", text)        # Walmart tax letters "F", "X", "N" and stray marks
    return re.sub(r"\s{2,}", " ", text).strip(" -|:*=")


# A barcode line under the item's name: "04155458891  A  11.49" (Walgreens, CVS) - the price is on this
# line, the name on the line above. The price may be read with a space or comma for the point ("5 99").
_BARCODE_PRICE = re.compile(r"\d{8,14}\W{0,3}(?:\s+[A-Z]{1,2}\b)?\W{0,3}\s+\$?(\d{1,4})[.,\s](\d{2})\s*(?:[A-Z]{1,2}\b)?\W{0,3}$")
# The same line with its price unreadable: "04155453963  A" (the item is there, its amount is not).
_BARCODE_ONLY = re.compile(r"^\W{0,4}\d{8,14}\W{0,3}(?:\s+[A-Z]{1,2}\b)?\W{0,3}$")
_REGULAR_PRICE = re.compile(r"\breg(?:ular)?\.?\s+price\s+\$?(\d{1,4})[.,](\d{2})\b", re.I)
_SAVINGS = re.compile(r"\bsavings\s+\$?(\d{1,4})[.,](\d{2})\b", re.I)
# "4 @ 3.76   15.04 F", "@ 10.68   21.36B", "6 @ 18.87   113.22": quantity at a unit price, the name above.
_AT_LINE = re.compile(r"^\W{0,3}(?:(\d{1,3})\s*)?(?:@|at)\s*\$?(\d{1,4})[.,](\d{2})(?:\s*(?:/\s*[A-Za-z]{1,3}|ea))?"
                      r"\s+\$?(\d{1,5})[.,](\d{2})\s*[A-Z]{0,2}\W{0,3}$", re.I)
# A discount, savings or coupon line: "SC STORE CARD SAVINGS 1.50-", "356838 /1322195 2.00-", "-0.50".
_MINUS_LINE = re.compile(r"(?:(?<![\d.,])(\d{1,4})[.,](\d{2})\s?-|-\s?\$?(\d{1,4})[.,](\d{2}))\s*[A-Z]?\W{0,3}$")
# A price cut off by the edge of the scan: "Egg McMuffin Meal  7.6" (7.60), "Orange Juice 1.5(".
_CUT_PRICE = re.compile(r"(?<![\d.,])(\d{1,3})[.,\s](\d)\W{0,2}$")


def _name_line(ln: str) -> bool:
    """A line that can be an item's name printed above its barcode/price line."""
    return (len(re.sub(r"[^A-Za-z]", "", ln)) >= 3 and not _NOT_ITEM.search(ln) and not _DATE_LIKE.search(ln)
            and not _ITEM_PRICE.search(ln) and not _BARCODE_ONLY.match(ln))


def _cut_price_items(lines: list[str], expected: Decimal | None) -> list[tuple[str, Decimal]]:
    """Items whose prices lost their last digit at the edge of the scan ("7.6" for 7.60). Kept only
    when they add up to the subtotal exactly (itself read the same way), never guessed otherwise."""
    if expected is None:
        return []
    rows = []
    for ln in lines:
        m = _CUT_PRICE.search(ln)
        name = _clean_description(ln[:m.start()]) if m else ""
        if m and len(re.sub(r"[^A-Za-z]", "", name)) >= 3 and not _NOT_ITEM.search(ln) and not _DATE_LIKE.search(ln):
            rows.append((name, Decimal(f"{m.group(1)}.{m.group(2)}0")))
    if rows and sum(a for _, a in rows) == expected:
        return rows
    return []


def receipt_items(text: str, subtotal: str | None, total: str | None = None, tax: str | None = None,
                  tip: str | None = None) -> tuple[list[dict], list[dict]]:
    """(items, issues) in the same shape as the invoice table reader. Items are kept only when at
    least one was found; they are marked for checking unless they add up to the subtotal."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    stop = next((i for i, ln in enumerate(lines) if _ITEM_STOP.search(ln)), None)
    if not stop:
        return [], []
    rows: list[tuple[str, Decimal | None]] = []                    # None: an item whose price is unreadable
    worked_out: dict[int, str] = {}                                # row -> how its price was worked out
    pending = ""                                                   # a name whose price is on the next line
    previous = ""                                                  # the line above, if it can be a name
    for index, ln in enumerate(lines[:stop]):
        only = _ONLY_PRICE.match(ln)
        if only and (pending or previous):
            # "1 Veggie Tater Tot Bowl" / "$14.99", or "235572591311 2X4X8 STUD KD" / "27.32"
            rows.append((pending or _clean_description(previous), Decimal(f"{only.group(1)}.{only.group(2)}")))
            pending = previous = ""
            continue
        at = _AT_LINE.match(ln)
        if at and (pending or previous):
            name = pending or _clean_description(previous)
            qty = at.group(1) or (_QTY_FIRST.match(name).group(1) if _QTY_FIRST.match(name) else None)
            if qty and _QTY_FIRST.match(name):
                name = name[_QTY_FIRST.match(name).end():].strip()
            rows.append((f"{qty}x {name}" if qty and int(qty) <= 50 else name, Decimal(f"{at.group(4)}.{at.group(5)}")))
            pending = previous = ""
            continue
        minus = _MINUS_LINE.search(ln)
        if minus and rows and not _DATE_LIKE.search(ln):
            # A discount on the item above (store card savings, coupon, member savings): it is
            # part of the subtotal, so it is kept as a line of its own with a minus amount.
            whole, cents = (minus.group(1), minus.group(2)) if minus.group(1) else (minus.group(3), minus.group(4))
            label = _clean_description(ln[:minus.start()])
            if len(re.sub(r"[^A-Za-z]", "", label)) < 3:
                label = "Discount"
            rows.append((label, -Decimal(f"{whole}.{cents}")))
            pending = previous = ""
            continue
        m = _ITEM_PRICE.search(ln)
        name = _clean_description(ln[:m.start()]) if m else ""
        barcode = _BARCODE_PRICE.search(ln)
        if barcode and len(re.sub(r"[^A-Za-z]", "", _clean_description(ln[:barcode.start()]))) < 2 and previous:
            rows.append((_clean_description(previous), Decimal(f"{barcode.group(1)}.{barcode.group(2)}")))
            pending = previous = ""
            continue
        if _BARCODE_ONLY.match(ln) and previous:
            rows.append((_clean_description(previous), None))
            later = " ".join(lines[index + 1:min(stop, index + 4)])
            regular, saved = _REGULAR_PRICE.search(later), _SAVINGS.search(later)
            if regular and saved:
                price = Decimal(f"{regular.group(1)}.{regular.group(2)}") - Decimal(f"{saved.group(1)}.{saved.group(2)}")
                if price > 0:
                    rows[-1] = (rows[-1][0], price)
                    worked_out[len(rows) - 1] = (f"the regular price {regular.group(1)}.{regular.group(2)} minus the "
                                                 f"savings {saved.group(1)}.{saved.group(2)}")
            pending = previous = ""
            continue
        if m and len(re.sub(r"[^A-Za-z]", "", name)) >= 2 and not _NOT_ITEM.search(ln) and not _DATE_LIKE.search(name):
            rows.append((name, Decimal(f"{m.group(1)}.{m.group(2)}")))
            pending = previous = ""
        elif not m and re.match(r"^\W{0,3}\d{1,2}\s+[A-Za-z]", ln) and not _NOT_ITEM.search(ln) and not _DATE_LIKE.search(ln):
            pending = _clean_description(ln)                       # "1 Veggie Tater Tot Bowl" / "$14.99"
            previous = ln
        else:
            pending = ""
            previous = ln if _name_line(ln) else ""
    expected = _to_dec(subtotal)
    if expected is None and _to_dec(total) is not None:
        expected = _to_dec(total) - (_to_dec(tax) or Decimal(0)) - (_to_dec(tip) or Decimal(0))
    unread = [i for i, (_, a) in enumerate(rows) if a is None]
    if len(unread) == 1 and expected is not None:
        # One item's price is unreadable and every other price was read: it is what is left of the subtotal.
        rest = expected - sum(a for _, a in rows if a is not None)
        if rest > 0:
            rows[unread[0]] = (rows[unread[0]][0], rest)
            worked_out[unread[0]] = "the subtotal minus the other items"
    if any(a is None for _, a in rows):
        keep = {i: j for j, i in enumerate(i for i, (_, a) in enumerate(rows) if a is not None)}
        worked_out = {keep[i]: how for i, how in worked_out.items() if i in keep}
        rows = [(n, a) for n, a in rows if a is not None]
    cut = False
    if not rows or (expected is not None and abs(sum(a for _, a in rows) - expected) > Decimal("0.02")):
        cut_rows = _cut_price_items(lines[:stop], expected)
        if cut_rows:
            rows, worked_out, cut = cut_rows, {}, True
    if not rows:
        return [], []

    expected = _to_dec(subtotal)
    if expected is None and _to_dec(total) is not None:
        expected = _to_dec(total) - (_to_dec(tax) or Decimal(0)) - (_to_dec(tip) or Decimal(0))
    amounts = [a for _, a in rows]
    misread: set[int] = set()
    if expected is not None and abs(sum(amounts) - expected) > Decimal("0.02"):
        # "$14.42" read as "514.42": the dollar sign became a digit. Fix it only when that makes it add up.
        for i, a in enumerate(amounts):
            s = f"{a:.2f}"
            if s[0] in "589" and len(s) >= 5:            # "$" read as 5, 8 or 9 ("$7.99" as "97.99")
                fixed = Decimal(s[1:])
                if abs(sum(amounts) - a + fixed - expected) <= Decimal("0.05"):
                    amounts[i] = fixed
                    misread.add(i)
                    break
    # Item prices on a till receipt add up to its printed subtotal exactly: a 2-cent gap is a
    # misread price ("6.56" for 6.58, Recheck 20), so it is flagged. Worked out from total - tax
    # (no subtotal was read): allow a few cents of rounding.
    slack = Decimal("0") if _to_dec(subtotal) is not None else Decimal("0.05")
    adds_up = expected is not None and abs(sum(amounts) - expected) <= slack
    if not adds_up and expected is not None and _to_dec(subtotal) is not None:
        # Item prices printed after their savings ("PIZZA SLICE 12.49" under "Qty 3 Reg $4.49 ea,
        # Savings ($0.98)"): they add up to the subtotal less the savings, i.e. the "Net Sales"
        # line (owner request 2026-12-24). Exact match only.
        all_lines = [ln.strip() for ln in text.splitlines()]
        net = [a for ln in all_lines if _NET_SALES_LINE.search(ln) for a in _amounts(ln)[-1:]]
        saved = [abs(a) for ln in all_lines if _SAVINGS_LINE.search(ln) for a in _amounts(ln)[-1:]]
        adds_up = any(sum(amounts) == v for v in net + [expected - d for d in saved if d])
    if not adds_up and (expected is None or sum(amounts) < expected / 2):
        # Only scraps were read (a faded or crumpled receipt): showing them would mislead.
        return [], []

    items: list[dict] = []
    for i, ((name, _), amount) in enumerate(zip(rows, amounts), start=1):
        qty = None
        q = _QTY_FIRST.match(name)
        # "2x margarita" / "4 Michelob": a quantity. A bare number above 9 is part of the name
        # ("12 Eggs with Meat" is OCR for "1 2 Eggs with Meat").
        if q and (1 <= int(q.group(1)) <= 9 or (q.group(2).strip() and int(q.group(1)) <= 50)):
            qty, name = q.group(1), name[q.end():].strip()
        unit = (amount / int(qty)).quantize(Decimal("0.01")) if qty else amount
        # Stray marks OCR leaves at the end of a name ("Goodfel 1 W&Co [", a crease read as a bracket).
        name = re.sub(r"(?:\s+[\[\]{}|()<>_~^`'\"]+)+$", "", name).strip() or name
        review = [] if adds_up else ["line_total"]
        if (i - 1) in misread or (i - 1) in worked_out or cut:
            review.append("line_total")
        items.append({"line_no": i, "description": name, "quantity": qty or "1",
                      "unit_price": f"{unit:.2f}", "line_total": f"{amount:.2f}",
                      "fields_needing_review": sorted(set(review))})
    issues: list[dict] = []
    if not adds_up:
        msg = (f"The item lines add up to {sum(amounts):.2f} but the subtotal is {expected:.2f}: some items may be "
               "missing or misread." if expected is not None else
               "The item lines could not be checked against a subtotal.")
        issues.append({"severity": "warning", "field": "line_items", "message": msg})
    for i in sorted(worked_out):
        issues.append({"severity": "warning", "field": f"line_items[{i + 1}]",
                       "message": f"The price could not be read; {amounts[i]:.2f} was worked out as "
                                  f"{worked_out[i]}. Check it against the receipt."})
    if cut:
        issues.append({"severity": "warning", "field": "line_items",
                       "message": "The prices are cut off at the edge of the scan (\"7.6\" for 7.60); they were read "
                                  "with a 0 added and add up to the subtotal. Check them against the receipt."})
    for i in sorted(misread):
        issues.append({"severity": "warning", "field": f"line_items[{i + 1}]",
                       "message": f"The price was read as {rows[i][1]:.2f}; {amounts[i]:.2f} makes the items add up."})
    return items, issues
