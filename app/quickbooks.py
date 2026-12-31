"""Files for QuickBooks Desktop and QuickBooks Online, built from saved invoice results.

RAMVORA does not connect to QuickBooks. It writes files in formats QuickBooks already imports:

* QuickBooks Desktop: an IIF file (File > Utilities > Import > IIF Files).
  - "bills": one BILL per invoice (Accounts Payable -> expense account).
  - "paid": one CHECK (bank account) or CREDIT CARD charge per receipt.
* QuickBooks Online:
  - "bills": a CSV laid out like Intuit's bill import (Settings > Import data > Bills).
  - "paid": a bank-upload CSV (Date, Description, Amount; money out is negative), uploaded to the
    bank or card account the receipts were paid from. QuickBooks Online then shows each line under
    "For review", where it can be matched with the bank feed, so nothing is counted twice.

The customer chooses "bills" (not paid yet) or "paid" (receipts already paid) before downloading.
Each invoice goes to one expense account, chosen from its suggested tax category. The account names
can be changed by the customer so they match the names in their own QuickBooks.

Invoices that cannot be imported safely are left out and listed with the reason (no total, no
date, a credit note, a statement, another currency, failed reading).

Switched off unless QUICKBOOKS_EXPORT is "on" (or 1/true/yes).
"""
from __future__ import annotations

import csv
import io
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

TARGETS = ("desktop", "online")
MODES = ("bills", "paid", "sales")   # sales: invoices the customer sent (app/sales.py)
PAYMENT_TYPES = ("bank", "credit_card")

# Default account per suggested tax category. Names follow QuickBooks' usual expense accounts;
# the customer can rename any of them in the download window.
DEFAULT_ACCOUNTS: dict[str, str] = {
    "advertising": "Advertising & Marketing",
    "car_truck": "Car & Truck",
    "commissions_fees": "Commissions & Fees",
    "contract_labor": "Contract Labor",
    "equipment": "Equipment",
    "insurance": "Insurance",
    "legal_professional": "Legal & Professional Services",
    "office_expense": "Office Supplies",
    "rent_equipment": "Rent & Lease",
    "rent_property": "Rent & Lease",
    "repairs_maintenance": "Repairs & Maintenance",
    "supplies": "Supplies & Materials",
    "taxes_licenses": "Taxes & Licenses",
    "travel": "Travel",
    "meals": "Meals",
    "utilities": "Utilities",
    "software_subscriptions": "Software & Subscriptions",
    "inventory": "Cost of Goods Sold",
    "sales_income": "Sales",
    "uncategorised": "Uncategorized Expense",
}
AR_ACCOUNT = "Accounts Receivable"
SALES_TAX_ACCOUNT = "Sales Tax Payable"
UNKNOWN_CUSTOMER = "Customer to check"
COGS_CATEGORIES = {"inventory"}
DEFAULT_PAYMENT_ACCOUNT = {"bank": "Checking", "credit_card": "Credit Card"}
AP_ACCOUNT = "Accounts Payable"
UNKNOWN_SUPPLIER = "Supplier to check"

# QuickBooks Desktop limits: names 41 characters, account names 31 per level, reference numbers 11
# (checks). Longer text is cut; the full invoice number always stays in the memo.
_NAME_MAX, _ACCOUNT_MAX, _DOCNUM_MAX, _MEMO_MAX = 41, 31, 11, 4000


def enabled() -> bool:
    return os.getenv("QUICKBOOKS_EXPORT", "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Entry:
    doc_id: str
    supplier: str
    supplier_known: bool
    number: str
    day: date
    total: Decimal
    category: str
    flagged: list[str]
    filename: str
    category_name: str = ""        # the customer's own category: its name is the account name
    customer: str = ""             # invoices the customer sent: who it was sent to
    tax: Decimal = Decimal("0")    # invoices the customer sent: the sales tax/GST on it


@dataclass
class Plan:
    entries: list[Entry]
    skipped: list[dict[str, Any]]


def _clean(text: Any, limit: int | None = None) -> str:
    """One line of plain text: no tabs, line breaks or double quotes (they break IIF and CSV rows)."""
    value = re.sub(r"[\t\r\n\"]+", " ", "" if text is None else str(text))
    value = re.sub(r"\s{2,}", " ", value).strip()
    return value[:limit].rstrip() if limit else value


def _ascii(text: str) -> str:
    """QuickBooks Desktop reads IIF files as Windows text: keep plain letters ("Café" -> "Cafe")."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


_FIELD_WORDS = {"supplier_name": "supplier", "invoice_number": "invoice number", "invoice_date": "date",
                "line_items": "line items"}


def _amount(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        out = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return out.quantize(Decimal("0.01")) if out.is_finite() else None


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def plan(docs: list[dict[str, Any]], mode: str = "bills") -> Plan:
    """Decide which invoices go into the file, and why any are left out. Bills and paid receipts
    never include invoices the customer sent; the "sales" file has only those."""
    entries: list[Entry] = []
    skipped: list[dict[str, Any]] = []
    for d in docs:
        res = d.get("result") or {}
        f = res.get("fields") or {}
        label = f.get("supplier_name") or f.get("invoice_number") or d.get("filename") or "Invoice"
        def skip(reason: str) -> None:
            skipped.append({"id": d.get("id"), "label": _clean(label, 80), "reason": reason})
        if d.get("status") not in (None, "done"):
            skip("It could not be read.")
            continue
        sent = res.get("direction") == "sent"
        if sent and mode != "sales":
            skip("It is an invoice you sent (sales), not a bill. Download it with \"Invoices I sent\".")
            continue
        if not sent and mode == "sales":
            skip("It is a bill you received, not an invoice you sent.")
            continue
        kind = (d.get("document_type") or res.get("document_type") or "invoice").lower()
        if kind == "statement":
            skip("It is a statement, not a bill or receipt.")
            continue
        if kind == "credit_note":
            skip("It is a credit note. Enter credits in QuickBooks by hand.")
            continue
        total = _amount(f.get("total"))
        if total is None:
            skip("No total was found. Add it on the invoice page first.")
            continue
        if total <= 0:
            skip("The total is zero or negative. Enter credits in QuickBooks by hand.")
            continue
        currency = (f.get("currency") or "").upper()
        if currency and currency != "USD":
            skip(f"It is in {currency}. Only US dollar invoices can be exported for now.")
            continue
        day = _day(f.get("invoice_date"))
        if day is None:
            skip("No date was found. Add it on the invoice page first.")
            continue
        supplier = _clean(f.get("supplier_name"), _NAME_MAX)
        if sent:
            tax = _amount(f.get("tax")) or Decimal("0")
            if tax < 0 or tax >= total:
                tax = Decimal("0")
            entries.append(Entry(
                doc_id=str(d.get("id") or ""), supplier=supplier or UNKNOWN_SUPPLIER, supplier_known=bool(supplier),
                number=_clean(f.get("invoice_number")), day=day, total=total, category="sales_income",
                flagged=list(d.get("needs_review") or res.get("fields_needing_review") or []),
                filename=_clean(d.get("filename"), 120),
                customer=_clean(f.get("customer_name"), _NAME_MAX) or UNKNOWN_CUSTOMER, tax=tax))
            continue
        tc = res.get("tax_category") or {}
        category = tc.get("category") if tc.get("category") in DEFAULT_ACCOUNTS else "uncategorised"
        own_name = ""
        if _is_custom(tc.get("category")) and tc.get("name") and tc.get("schedule_c_line") != "-":
            category, own_name = tc["category"], _clean(tc["name"], _ACCOUNT_MAX)   # the customer's own category
        entries.append(Entry(
            doc_id=str(d.get("id") or ""), supplier=supplier or UNKNOWN_SUPPLIER, supplier_known=bool(supplier),
            number=_clean(f.get("invoice_number")), day=day, total=total, category=category, category_name=own_name,
            flagged=list(d.get("needs_review") or res.get("fields_needing_review") or []),
            filename=_clean(d.get("filename"), 120)))
    return Plan(entries, skipped)


def _is_custom(category_id: Any) -> bool:
    from app.custom_categories import is_custom
    return is_custom(category_id)


def accounts_for(entries: list[Entry], overrides: dict[str, str] | None) -> dict[str, str]:
    """Account name per category: the customer's name if given, otherwise the default."""
    overrides = overrides or {}
    out = {}
    for e in entries:
        name = _clean(overrides.get(e.category), _ACCOUNT_MAX) or DEFAULT_ACCOUNTS.get(e.category) or e.category_name \
            or DEFAULT_ACCOUNTS["uncategorised"]
        out[e.category] = name
    return out


def _memo(e: Entry) -> str:
    check = ", ".join(_FIELD_WORDS.get(x, x.replace("_", " ")) for x in e.flagged)
    parts = [f"Invoice {e.number}" if e.number else "", f"RAMVORA: check {check}" if check else "",
             ("customer not read" if e.customer == UNKNOWN_CUSTOMER else "") if e.customer
             else ("" if e.supplier_known else "supplier not read"), e.filename]
    return _clean(" - ".join(p for p in parts if p), _MEMO_MAX)


def _money(x: Decimal) -> str:
    return f"{x:.2f}"


# QuickBooks reads dates the way the computer is set up: month first (US) or day first
# (UK, Canada, Europe and most other countries). The customer picks; month first is the default.
DATE_FORMATS = {"mdy": "%m/%d/%Y", "dmy": "%d/%m/%Y"}


def _date_fmt(date_format: str) -> str:
    if date_format not in DATE_FORMATS:
        raise ValueError("Unknown date format.")
    return DATE_FORMATS[date_format]


def _sales_iif(entries: list[Entry], accounts: dict[str, str], fmt: str) -> str:
    """Invoices the customer sent, as QuickBooks Desktop invoices: Accounts Receivable is debited with
    the total; the income account is credited with the amount before tax and the tax goes to a
    sales tax liability account."""
    income = accounts.get("sales_income") or DEFAULT_ACCOUNTS["sales_income"]
    rows: list[list[str]] = [["!ACCNT", "NAME", "ACCNTTYPE"], ["ACCNT", AR_ACCOUNT, "AR"], ["ACCNT", income, "INC"]]
    if any(e.tax for e in entries):
        rows.append(["ACCNT", SALES_TAX_ACCOUNT, "OCLIAB"])
    rows.append(["!CUST", "NAME"])
    for name in dict.fromkeys(e.customer for e in entries):
        rows.append(["CUST", name])
    head = ["TRNSTYPE", "DATE", "ACCNT", "NAME", "AMOUNT", "DOCNUM", "MEMO"]
    rows += [["!TRNS", *head], ["!SPL", *head], ["!ENDTRNS"]]
    for e in entries:
        day, num, memo = e.day.strftime(fmt), _clean(e.number, _DOCNUM_MAX), _memo(e)
        rows.append(["TRNS", "INVOICE", day, AR_ACCOUNT, e.customer, _money(e.total), num, memo])
        rows.append(["SPL", "INVOICE", day, income, e.customer, _money(-(e.total - e.tax)), num, memo])
        if e.tax:
            rows.append(["SPL", "INVOICE", day, SALES_TAX_ACCOUNT, e.customer, _money(-e.tax), num, memo])
        rows.append(["ENDTRNS"])
    return _ascii("".join("\t".join(r) + "\r\n" for r in rows))


def iif(entries: list[Entry], mode: str, accounts: dict[str, str], *, payment_type: str = "bank",
        payment_account: str = "", date_format: str = "mdy") -> str:
    """QuickBooks Desktop IIF (tab-separated). Lists first so missing accounts and vendors are added."""
    if mode not in MODES or payment_type not in PAYMENT_TYPES:
        raise ValueError("Unknown option.")
    fmt = _date_fmt(date_format)
    if mode == "sales":
        return _sales_iif(entries, accounts, fmt)
    pay_name = _clean(payment_account, _ACCOUNT_MAX) or DEFAULT_PAYMENT_ACCOUNT[payment_type]
    rows: list[list[str]] = [["!ACCNT", "NAME", "ACCNTTYPE"]]
    seen: set[str] = set()
    def account(name: str, kind: str) -> None:
        if name not in seen:
            seen.add(name)
            rows.append(["ACCNT", name, kind])
    if mode == "bills":
        account(AP_ACCOUNT, "AP")
    else:
        account(pay_name, "BANK" if payment_type == "bank" else "CCARD")
    for e in entries:
        account(accounts[e.category], "COGS" if e.category in COGS_CATEGORIES else "EXP")
    rows.append(["!VEND", "NAME"])
    for name in dict.fromkeys(e.supplier for e in entries):
        rows.append(["VEND", name])
    head = ["TRNSTYPE", "DATE", "ACCNT", "NAME", "AMOUNT", "DOCNUM", "MEMO"]
    rows += [["!TRNS", *head], ["!SPL", *head], ["!ENDTRNS"]]
    kind = "BILL" if mode == "bills" else ("CHECK" if payment_type == "bank" else "CREDIT CARD")
    top_account = AP_ACCOUNT if mode == "bills" else pay_name
    for e in entries:
        day, num, memo = e.day.strftime(fmt), _clean(e.number, _DOCNUM_MAX), _memo(e)
        rows.append(["TRNS", kind, day, top_account, e.supplier, _money(-e.total), num, memo])
        rows.append(["SPL", kind, day, accounts[e.category], e.supplier, _money(e.total), num, memo])
        rows.append(["ENDTRNS"])
    return _ascii("".join("\t".join(r) + "\r\n" for r in rows))


def _csv_safe(text: str) -> str:
    """Stop spreadsheet formula injection in text cells (amounts are written as plain numbers)."""
    return "'" + text if text and text[0] in "=+-@" else text


def online_csv(entries: list[Entry], mode: str, accounts: dict[str, str], *, date_format: str = "mdy") -> str:
    """QuickBooks Online: bill import CSV ("bills") or bank-upload CSV ("paid")."""
    if mode not in MODES:
        raise ValueError("Unknown option.")
    fmt = _date_fmt(date_format)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    if mode == "sales":
        # QuickBooks Online invoice import: one line per invoice, amount before tax plus the tax.
        income = accounts.get("sales_income") or DEFAULT_ACCOUNTS["sales_income"]
        w.writerow(["Invoice no.", "Customer", "Invoice date", "Due date", "Memo", "Item(Product/Service)",
                    "Item description", "Item quantity", "Item rate", "Item amount", "Item tax amount"])
        for e in entries:
            day = e.day.strftime(fmt)
            w.writerow([_csv_safe(e.number), _csv_safe(e.customer), day, day, _csv_safe(_memo(e)), _csv_safe(income),
                        _csv_safe(f"Invoice {e.number}".strip()), "1", _money(e.total - e.tax), _money(e.total - e.tax),
                        _money(e.tax)])
        return buf.getvalue()
    if mode == "bills":
        w.writerow(["Bill no.", "Supplier", "Bill date", "Due date", "Memo", "Account", "Line description", "Line amount"])
        for e in entries:
            day = e.day.strftime(fmt)
            # Receipts are due when issued; QuickBooks needs a due date, so it is the bill date.
            w.writerow([_csv_safe(e.number), _csv_safe(e.supplier), day, day, _csv_safe(_memo(e)),
                        _csv_safe(accounts[e.category]), _csv_safe(f"{e.supplier} {e.number}".strip()), _money(e.total)])
    else:
        w.writerow(["Date", "Description", "Amount"])
        for e in entries:
            desc = " - ".join(p for p in (e.supplier, f"Invoice {e.number}" if e.number else "",
                                           accounts[e.category]) if p)
            w.writerow([e.day.strftime(fmt), _csv_safe(_clean(desc, 200)), _money(-e.total)])
    return buf.getvalue()


def build(docs: list[dict[str, Any]], target: str, mode: str, *, accounts: dict[str, str] | None = None,
          payment_type: str = "bank", payment_account: str = "", date_format: str = "mdy") -> tuple[str, str, Plan]:
    """(file text, file extension, plan) for one download."""
    if target not in TARGETS or mode not in MODES or payment_type not in PAYMENT_TYPES:
        raise ValueError("Unknown option.")
    _date_fmt(date_format)
    p = plan(docs, mode)
    names = accounts_for(p.entries, accounts)
    if target == "desktop":
        return iif(p.entries, mode, names, payment_type=payment_type, payment_account=payment_account,
                   date_format=date_format), "iif", p
    return online_csv(p.entries, mode, names, date_format=date_format), "csv", p


def summary(docs: list[dict[str, Any]]) -> dict[str, Any]:
    """What the download window shows before the file is made."""
    p = plan(docs)
    sales = plan(docs, "sales")
    cats: dict[str, int] = {}
    names: dict[str, str] = {}
    for e in p.entries:
        cats[e.category] = cats.get(e.category, 0) + 1
        names[e.category] = DEFAULT_ACCOUNTS.get(e.category) or e.category_name
    return {
        "included": len(p.entries),
        "total": _money(sum((e.total for e in p.entries), Decimal("0.00"))),
        "flagged": sum(1 for e in p.entries if e.flagged),
        "supplier_missing": sum(1 for e in p.entries if not e.supplier_known),
        "skipped": p.skipped,
        "categories": [{"category": c, "count": n, "default_account": names[c]} for c, n in cats.items()],
        "default_payment_account": DEFAULT_PAYMENT_ACCOUNT,
        # Invoices the customer sent: downloaded separately ("Invoices I sent").
        "sales": {"included": len(sales.entries), "total": _money(sum((e.total for e in sales.entries), Decimal("0.00"))),
                  "customer_missing": sum(1 for e in sales.entries if e.customer == UNKNOWN_CUSTOMER),
                  "default_account": DEFAULT_ACCOUNTS["sales_income"], "skipped": sales.skipped},
    }
