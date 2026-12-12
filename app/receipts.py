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
from decimal import Decimal, InvalidOperation

# Words printed on point-of-sale and fuel receipts, rarely on invoices.
_RECEIPT_WORDS = re.compile(
    r"\b(?:pump|gallons?|gal\b|diesel|unleaded|def\b|swiped|chip\b|auth(?:orization)?\.?\s*(?:no|code|#)|appr\s*code|"
    r"tkt\b|ticket|register\b|cashier|receipt|tch\s*fleet|fleet\s*card|change\s+due|approved|customer\s+copy|auth\b|invn\b|amnt\b|"
    r"debit\s+sale|batch\s*#|rrn\b|trans(?:action)?\s*#|store\s*[#h]|station\b)", re.I)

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
_WORD_DATE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})\b", re.I)
_US_NUMERIC_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])")

_MONEY = re.compile(r"(?<![\d.,])\$?\s?(\d{1,3}(?:,\d{3})*|\d+)[.,](\d{2})(?!\d)")
# Lines that repeat the amount actually paid: subtotal, payment, card amount.
_SUBTOTAL_LINE = re.compile(r"^\W{0,3}(?:sub\s*-?\s*t\w{0,5}|sale\s+total|subtot\w*)\b", re.I)
_PAID_LINE = re.compile(r"\b(?:received|tch\s*fleet|payments?\s+received|amount|amnt|fleet\s*card|debit|credit|"
                        r"visa|mastercard|cash)\b", re.I)
_TOTAL_LINE = re.compile(r"^\W{0,3}[a-z]?otal\b|^\W{0,3}total\b", re.I)
_TAX_LINE = re.compile(r"\b(?:sales\s+)?ta[xy]\b", re.I)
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


def _seller_lines(lines: list[str]) -> list[str]:
    """Everything before the buyer details start (the shop's own part of the receipt)."""
    return [ln for ln in lines if not _BUYER_LINE.search(ln)]


def _supplier(lines: list[str], current: str | None) -> tuple[str | None, str | None]:
    """(supplier, how) from the header with a store number, or a known chain name."""
    seller = _seller_lines(lines)
    dropped = bool(current and _PAYMENT_NAME.search(current))
    if dropped:
        current = None
    buyer_text = " ".join(ln for ln in lines if _BUYER_LINE.search(ln)).lower()
    for ln in seller[:4]:
        m = _HEADER_STORE.match(ln)
        if m:
            name = re.sub(r"\s{2,}", " ", m.group(1)).strip(" .-")
            if len(re.sub(r"[^A-Za-z]", "", name)) >= 2 and not re.match(r"(?i)^(?:store|stope|stofe|no|unit)$", name):
                return name, "header"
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


def _date(text: str) -> str | None:
    m = _WORD_DATE.search(text)
    if m:
        got = _valid(int(m.group(3)), _MONTHS[m.group(1).lower()[:3]], int(m.group(2)))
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


def _total(lines: list[str], total: str | None, subtotal: str | None, tax: str | None) -> tuple[str | None, str | None, str | None]:
    """(total, subtotal, note). A receipt prints the amount paid several times (subtotal + tax, total,
    payment line, item lines). An amount confirmed by two of them wins over a total line that disagrees."""
    subs = [a for ln in lines if _SUBTOTAL_LINE.search(ln) for a in _amounts(ln)[-1:]]
    paid = [a for ln in lines if _PAID_LINE.search(ln) and not _TAX_LINE.search(ln) for a in _amounts(ln)[-1:]]
    taxes = [a for ln in lines if _TAX_LINE.search(ln) and not _INFO_TAX.search(ln) for a in _amounts(ln)[-1:]]
    tax_value = Decimal(tax) if tax else (taxes[0] if taxes else Decimal("0"))
    sub_value = Decimal(subtotal) if subtotal else (subs[0] if subs else None)
    expected = sub_value + tax_value if sub_value is not None else None
    items = _items_sum(lines)
    items_total = items + tax_value if items is not None else None
    loose = [a for ln in lines if _TOTAL_LINE.search(ln) and not _TAX_LINE.search(ln) for a in _amounts(ln)[-1:]]
    current = Decimal(total) if total else (loose[0] if loose else None)
    from_loose = total is None and current is not None
    # "Total $512.1": a money amount printed with one decimal digit is a misread, so it gets no vote.
    misread = any(re.search(r"\d[.,]\d\s*$", ln) for ln in lines if _TOTAL_LINE.search(ln) and not _TAX_LINE.search(ln))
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
    best = max(votes, key=lambda v: (len(votes[v]), "total" in votes[v], "subtotal" in votes[v]), default=None)
    support = len(votes.get(best, ())) if best is not None else 0
    if misread and best is not None and best != current and "subtotal" in votes[best]:
        support = max(support, 2)    # the only readable total-like line is the subtotal (plus tax)
    sub_out = subtotal
    if best is not None and support >= 2 and best != current:
        if sub_value is not None and sub_value + tax_value != best and items is not None and items + tax_value == best:
            sub_out = str(items)     # the subtotal line was misread the same way; the items confirm the amount
        elif not subtotal and sub_value is not None:
            sub_out = str(sub_value)
        sources = " and ".join(sorted(votes[best] - {"total"})).replace("subtotal", "subtotal plus tax")
        if current is None:
            return str(best), sub_out, (f"No total line could be read; the {sources} agree on {best}, which was used. "
                                        "Check it against the receipt.")
        return str(best), sub_out, (f"The total line read as {current}, but the {sources} agree on {best}; {best} "
                                    "was used. Check it against the receipt.")
    if current is not None and support < 2:
        return str(current), subtotal, ("The total could not be cross-checked against another line of the receipt "
                                        "(subtotal, items or payment); check it against the receipt.")
    if from_loose:
        return str(current), (str(sub_value) if sub_value is not None and not subtotal else subtotal), \
            "The total was read from an unclear 'Total' line; check it against the receipt."
    if current is None and paid:
        return str(paid[0]), subtotal, ("No 'Total' line could be read; the amount on the payment line was used. "
                                        "Check it against the receipt.")
    return total, subtotal, None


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
    if not invoice_date:
        found = _date(text)
        if found:
            fix.invoice_date = found
    if fix.invoice_date and int(fix.invoice_date[:4]) < date.today().year - 5:
        fix.review.add("invoice_date")
        fix.notes.append(f"The date {fix.invoice_date} is more than five years old; the year may be misread. Check it.")
    new_total, new_sub, note = _total(lines, total, subtotal, tax)
    if note:
        fix.total, fix.subtotal = new_total, new_sub
        fix.review.add("total")
        fix.notes.append(note)
    return fix
