"""Files made from a read bank statement: a spreadsheet (CSV for Excel), a QuickBooks Online bank
upload (CSV) and a QuickBooks Desktop import (IIF). Built only from the rows the customer sends
back from the review screen; nothing is stored."""
from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app import transaction_categories as tc
from app.quickbooks import COGS_CATEGORIES, DATE_FORMATS, DEFAULT_ACCOUNTS, _ascii, _clean, _csv_safe

TARGETS = ("excel", "online", "desktop")
ACCOUNT_TYPES = ("bank", "credit_card")
DEFAULT_ACCOUNT = {"bank": "Checking", "credit_card": "Credit Card"}
OUT_ACCOUNT = "Uncategorized Expense"
IN_ACCOUNT = "Uncategorized Income"
_ACCOUNT_MAX, _MEMO_MAX = 31, 4000

# QuickBooks Desktop account (name, type) per category, used when the customer chooses "book each
# transaction to its category". Expense names match the invoice export. Transfers, loans, refunds and
# uncategorised rows have no safe account to guess, so they keep the money out / money in accounts.
_EXTRA_ACCOUNTS = {
    "bank_fees": ("Bank Charges & Fees", "EXP"),
    "interest_expense": ("Interest Paid", "EXP"),
    "wages": ("Payroll Expenses", "EXP"),
    "income": ("Sales", "INC"),
    "interest_income": ("Interest Earned", "EXINC"),
    "owner_draw": ("Owner's Draw", "EQUITY"),
    "owner_contribution": ("Owner's Investment", "EQUITY"),
}


def category_account(category: str | None, custom: dict[str, Any] | None = None) -> tuple[str, str] | None:
    """(QuickBooks account name, IIF account type) for a category, or None to use the defaults.
    ``custom``: the customer's own category (an expense goes to an account with its name)."""
    if custom:
        if custom.get("group") != "expense":
            return None
        return _clean(custom["name"], _ACCOUNT_MAX), "COGS" if str(custom.get("schedule_c_line")).startswith("Part III") else "EXP"
    if category in _EXTRA_ACCOUNTS:
        return _EXTRA_ACCOUNTS[category]
    if category and category != "uncategorised" and category in DEFAULT_ACCOUNTS:
        return DEFAULT_ACCOUNTS[category], "COGS" if category in COGS_CATEGORIES else "EXP"
    return None


def _cat_cells(r: dict[str, Any]) -> list[str]:
    own = r.get("_custom")
    if own:
        return [own["name"], "" if own["schedule_c_line"] == "-" else own["schedule_c_line"]]
    c = tc.BY_ID.get(r.get("category") or "")
    if not c:
        return ["", ""]
    return [c.name, "" if c.line == "-" else c.line]


def _money(text: Any) -> Decimal | None:
    if text in (None, ""):
        return None
    try:
        value = Decimal(str(text).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError("An amount is not a number.")
    if value < 0 or value >= Decimal("1e12"):
        raise ValueError("An amount is out of range.")
    return value.quantize(Decimal("0.01"))


def clean_rows(rows: list[dict[str, Any]], custom: dict[str, dict[str, Any]] | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate rows from the website. Returns (usable rows, reasons rows were left out).
    ``custom``: the account's own categories (custom_categories.all_for); others are dropped."""
    good, skipped = [], []
    for n, r in enumerate(rows, start=1):
        try:
            day = date.fromisoformat(str(r.get("date") or ""))
        except ValueError:
            skipped.append(f"Row {n}: no date.")
            continue
        out, inn = _money(r.get("money_out")), _money(r.get("money_in"))
        if (out or 0) == 0 and (inn or 0) == 0:
            skipped.append(f"Row {n}: no amount.")
            continue
        if out and inn:
            skipped.append(f"Row {n}: has both money in and money out.")
            continue
        own = (custom or {}).get(r.get("category") or "")
        cat = r.get("category") if (r.get("category") in tc.BY_ID or own) else None
        good.append({"date": day, "description": _clean(str(r.get("description") or ""), 300) or "Bank transaction",
                     "money_out": out, "money_in": inn, "balance": _money(r.get("balance")) if r.get("balance") not in (None, "") else None,
                     "category": cat, "_custom": own})
    return good, skipped


def excel_csv(rows: list[dict[str, Any]], date_format: str) -> str:
    fmt = DATE_FORMATS[date_format]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["Date", "Description", "Money out", "Money in", "Balance", "Category", "Schedule C line"])
    for r in rows:
        w.writerow([r["date"].strftime(fmt), _csv_safe(r["description"]),
                    f"{r['money_out']:.2f}" if r["money_out"] else "", f"{r['money_in']:.2f}" if r["money_in"] else "",
                    f"{r['balance']:.2f}" if r["balance"] is not None else "", *_cat_cells(r)])
    return "﻿" + buf.getvalue()           # Excel opens UTF-8 correctly with the marker


def online_csv(rows: list[dict[str, Any]], date_format: str) -> str:
    """QuickBooks Online 'Upload from file': Date, Description, Amount (money out negative)."""
    fmt = DATE_FORMATS[date_format]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["Date", "Description", "Amount"])
    for r in rows:
        amount = -r["money_out"] if r["money_out"] else r["money_in"]
        w.writerow([r["date"].strftime(fmt), _csv_safe(r["description"][:200]), f"{amount:.2f}"])
    return buf.getvalue()


def iif(rows: list[dict[str, Any]], date_format: str, account_type: str = "bank", account: str = "",
        out_account: str = "", in_account: str = "", use_categories: bool = False) -> str:
    """QuickBooks Desktop: money out as cheques (or card charges), money in as deposits (or card
    refunds), against the customer's bank or card account. Offsetting accounts default to
    Uncategorized Expense / Uncategorized Income, to be sorted in QuickBooks. With
    ``use_categories`` each row goes to its category's account instead (listed first, so QuickBooks
    adds the ones it does not have); rows without a usable category keep the defaults."""
    if account_type not in ACCOUNT_TYPES:
        raise ValueError("Unknown account type.")
    fmt = DATE_FORMATS[date_format]
    acct = _clean(account, _ACCOUNT_MAX) or DEFAULT_ACCOUNT[account_type]
    out_acct = _clean(out_account, _ACCOUNT_MAX) or OUT_ACCOUNT
    in_acct = _clean(in_account, _ACCOUNT_MAX) or IN_ACCOUNT
    lines = [["!ACCNT", "NAME", "ACCNTTYPE"],
             ["ACCNT", acct, "BANK" if account_type == "bank" else "CCARD"]]
    if out_acct != acct:
        lines.append(["ACCNT", out_acct, "EXP"])
    if in_acct not in (acct, out_acct):
        lines.append(["ACCNT", in_acct, "INC"])
    seen = {acct, out_acct, in_acct}
    split_for: dict[int, str] = {}
    if use_categories:
        for n, r in enumerate(rows):
            found = category_account(r.get("category"), r.get("_custom"))
            if not found or found[0] == acct:
                continue
            split_for[n] = found[0]
            if found[0] not in seen:
                seen.add(found[0])
                lines.append(["ACCNT", found[0], found[1]])
    head = ["TRNSTYPE", "DATE", "ACCNT", "NAME", "AMOUNT", "DOCNUM", "MEMO"]
    lines += [["!TRNS", *head], ["!SPL", *head], ["!ENDTRNS"]]
    for n, r in enumerate(rows):
        day, memo = r["date"].strftime(fmt), _clean(r["description"], _MEMO_MAX)
        if r["money_out"]:
            kind = "CHECK" if account_type == "bank" else "CREDIT CARD"
            amt = r["money_out"]
            lines.append(["TRNS", kind, day, acct, "", f"{-amt:.2f}", "", memo])
            lines.append(["SPL", kind, day, split_for.get(n, out_acct), "", f"{amt:.2f}", "", memo])
        else:
            kind = "DEPOSIT" if account_type == "bank" else "CCARD REFUND"
            amt = r["money_in"]
            lines.append(["TRNS", kind, day, acct, "", f"{amt:.2f}", "", memo])
            lines.append(["SPL", kind, day, split_for.get(n, in_acct), "", f"{-amt:.2f}", "", memo])
        lines.append(["ENDTRNS"])
    return _ascii("".join("\t".join(x) + "\r\n" for x in lines))


def build(rows: list[dict[str, Any]], target: str, date_format: str, **options: Any) -> tuple[str, str, int, list[str]]:
    """(file text, extension, rows written, reasons rows were left out)."""
    if target not in TARGETS or date_format not in DATE_FORMATS:
        raise ValueError("Unknown option.")
    good, skipped = clean_rows(rows, options.get("custom"))
    if target == "excel":
        return excel_csv(good, date_format), "csv", len(good), skipped
    if target == "online":
        return online_csv(good, date_format), "csv", len(good), skipped
    return iif(good, date_format, options.get("account_type", "bank"), options.get("account", ""),
               options.get("out_account", ""), options.get("in_account", ""),
               bool(options.get("use_categories"))), "iif", len(good), skipped


def _stem(filename: str) -> str:
    import os
    import re
    return re.sub(r"[^A-Za-z0-9_-]+", "-", os.path.splitext(filename or "")[0]).strip("-")[:60] or "statement"


SUFFIX = {"excel": "spreadsheet", "online": "quickbooks-online", "desktop": "quickbooks-desktop"}


def folder_zip(statements: list[dict[str, Any]], target: str, date_format: str, *, folder_name: str = "",
               bank_account: str = "", card_account: str = "", out_account: str = "", in_account: str = "",
               use_categories: bool = False, custom: dict[str, dict[str, Any]] | None = None) -> tuple[bytes, int, list[str]]:
    """Every saved statement in a folder, as one ZIP: a file per statement for the chosen target (each
    statement keeps its own account type: bank or credit card), plus a notes file. For Excel, also one
    combined spreadsheet with a Statement column. Returns (zip bytes, statements included, notes)."""
    import zipfile
    if target not in TARGETS or date_format not in DATE_FORMATS:
        raise ValueError("Unknown option.")
    buf = io.BytesIO()
    used: set[str] = set()
    notes: list[str] = []
    included = 0
    combined = io.StringIO()
    cw = csv.writer(combined, lineterminator="\r\n")
    cw.writerow(["Statement", "Date", "Description", "Money out", "Money in", "Balance", "Category", "Schedule C line"])
    fmt = DATE_FORMATS[date_format]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for st in statements:
            filename = st.get("filename") or "statement.pdf"
            rows = st.get("transactions") or []
            try:
                good, skipped = clean_rows(rows, custom)
            except ValueError as exc:
                notes.append(f"{filename}: left out ({exc})")
                continue
            if not good:
                notes.append(f"{filename}: left out (no rows with a date and an amount)")
                continue
            card = st.get("document_type") == "credit_card_statement"
            kind = "credit_card" if card else "bank"
            if target == "excel":
                text, ext = excel_csv(good, date_format), "csv"
                for r in good:
                    cw.writerow([_csv_safe(filename), r["date"].strftime(fmt), _csv_safe(r["description"]),
                                 f"{r['money_out']:.2f}" if r["money_out"] else "",
                                 f"{r['money_in']:.2f}" if r["money_in"] else "",
                                 f"{r['balance']:.2f}" if r["balance"] is not None else "", *_cat_cells(r)])
            elif target == "online":
                text, ext = online_csv(good, date_format), "csv"
            else:
                text, ext = iif(good, date_format, kind, card_account if card else bank_account,
                                out_account, in_account, use_categories), "iif"
            name = f"{_stem(filename)}-{SUFFIX[target]}.{ext}"
            n = 2
            while name in used:
                name = f"{_stem(filename)}-{n}-{SUFFIX[target]}.{ext}"
                n += 1
            used.add(name)
            z.writestr(name, text.encode("utf-8"))
            included += 1
            line = f"{filename}: {len(good)} transaction(s) -> {name}" + (" (credit card)" if card else "")
            if skipped:
                line += f"; {len(skipped)} row(s) left out: " + " ".join(skipped[:20])
            notes.append(line)
        if target == "excel" and included:
            z.writestr("all-statements-spreadsheet.csv", ("﻿" + combined.getvalue()).encode("utf-8"))
        head = [f"RAMVORA export of the folder \"{folder_name or 'Unfiled'}\"",
                f"Dates in the files: {'month first (12/31/2026)' if date_format == 'mdy' else 'day first (31/12/2026)'}", ""]
        if target == "desktop":
            head += ["QuickBooks Desktop: import each .iif file (File > Utilities > Import > IIF Files).",
                     "Bank statements go into the bank account, credit card statements into the card account.", ""]
        elif target == "online":
            head += ["QuickBooks Online: upload each .csv into its own account",
                     "(Transactions > Bank transactions > Upload from file).", ""]
        z.writestr("READ_ME.txt", "\r\n".join(head + notes) + "\r\n")
    return buf.getvalue(), included, notes
