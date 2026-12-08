"""Files made from a read bank statement: a spreadsheet (CSV for Excel), a QuickBooks Online bank
upload (CSV) and a QuickBooks Desktop import (IIF). Built only from the rows the customer sends
back from the review screen; nothing is stored."""
from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.quickbooks import DATE_FORMATS, _ascii, _clean, _csv_safe

TARGETS = ("excel", "online", "desktop")
ACCOUNT_TYPES = ("bank", "credit_card")
DEFAULT_ACCOUNT = {"bank": "Checking", "credit_card": "Credit Card"}
OUT_ACCOUNT = "Uncategorized Expense"
IN_ACCOUNT = "Uncategorized Income"
_ACCOUNT_MAX, _MEMO_MAX = 31, 4000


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


def clean_rows(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate rows from the website. Returns (usable rows, reasons rows were left out)."""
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
        good.append({"date": day, "description": _clean(str(r.get("description") or ""), 300) or "Bank transaction",
                     "money_out": out, "money_in": inn, "balance": _money(r.get("balance")) if r.get("balance") not in (None, "") else None})
    return good, skipped


def excel_csv(rows: list[dict[str, Any]], date_format: str) -> str:
    fmt = DATE_FORMATS[date_format]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(["Date", "Description", "Money out", "Money in", "Balance"])
    for r in rows:
        w.writerow([r["date"].strftime(fmt), _csv_safe(r["description"]),
                    f"{r['money_out']:.2f}" if r["money_out"] else "", f"{r['money_in']:.2f}" if r["money_in"] else "",
                    f"{r['balance']:.2f}" if r["balance"] is not None else ""])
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
        out_account: str = "", in_account: str = "") -> str:
    """QuickBooks Desktop: money out as cheques (or card charges), money in as deposits (or card
    refunds), against the customer's bank or card account. Offsetting accounts default to
    Uncategorized Expense / Uncategorized Income, to be sorted in QuickBooks."""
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
    head = ["TRNSTYPE", "DATE", "ACCNT", "NAME", "AMOUNT", "DOCNUM", "MEMO"]
    lines += [["!TRNS", *head], ["!SPL", *head], ["!ENDTRNS"]]
    for r in rows:
        day, memo = r["date"].strftime(fmt), _clean(r["description"], _MEMO_MAX)
        if r["money_out"]:
            kind = "CHECK" if account_type == "bank" else "CREDIT CARD"
            amt = r["money_out"]
            lines.append(["TRNS", kind, day, acct, "", f"{-amt:.2f}", "", memo])
            lines.append(["SPL", kind, day, out_acct, "", f"{amt:.2f}", "", memo])
        else:
            kind = "DEPOSIT" if account_type == "bank" else "CCARD REFUND"
            amt = r["money_in"]
            lines.append(["TRNS", kind, day, acct, "", f"{amt:.2f}", "", memo])
            lines.append(["SPL", kind, day, in_acct, "", f"{-amt:.2f}", "", memo])
        lines.append(["ENDTRNS"])
    return _ascii("".join("\t".join(x) + "\r\n" for x in lines))


def build(rows: list[dict[str, Any]], target: str, date_format: str, **options: str) -> tuple[str, str, int, list[str]]:
    """(file text, extension, rows written, reasons rows were left out)."""
    if target not in TARGETS or date_format not in DATE_FORMATS:
        raise ValueError("Unknown option.")
    good, skipped = clean_rows(rows)
    if target == "excel":
        return excel_csv(good, date_format), "csv", len(good), skipped
    if target == "online":
        return online_csv(good, date_format), "csv", len(good), skipped
    return iif(good, date_format, options.get("account_type", "bank"), options.get("account", ""),
               options.get("out_account", ""), options.get("in_account", "")), "iif", len(good), skipped


def _stem(filename: str) -> str:
    import os
    import re
    return re.sub(r"[^A-Za-z0-9_-]+", "-", os.path.splitext(filename or "")[0]).strip("-")[:60] or "statement"


SUFFIX = {"excel": "spreadsheet", "online": "quickbooks-online", "desktop": "quickbooks-desktop"}


def folder_zip(statements: list[dict[str, Any]], target: str, date_format: str, *, folder_name: str = "",
               bank_account: str = "", card_account: str = "", out_account: str = "", in_account: str = "",
               ) -> tuple[bytes, int, list[str]]:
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
    cw.writerow(["Statement", "Date", "Description", "Money out", "Money in", "Balance"])
    fmt = DATE_FORMATS[date_format]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for st in statements:
            filename = st.get("filename") or "statement.pdf"
            rows = st.get("transactions") or []
            try:
                good, skipped = clean_rows(rows)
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
                                 f"{r['balance']:.2f}" if r["balance"] is not None else ""])
            elif target == "online":
                text, ext = online_csv(good, date_format), "csv"
            else:
                text, ext = iif(good, date_format, kind, card_account if card else bank_account,
                                out_account, in_account), "iif"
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
