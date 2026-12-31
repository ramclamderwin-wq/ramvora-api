"""AppFolio bill upload file (owner request 2026-12-11: "i need files to be able to be exported into
appfolio format").

AppFolio does not publish its bill upload layout (its help pages are for signed-in customers only),
so the owner chose a best-guess file: one bill per row with the fields AppFolio asks for when a bill
is entered by hand - payee, property, bill date, due date, GL account and amount - plus the
invoice number and a description. The download window says to check the columns against
AppFolio's own template before the first import.

* Which invoices go in, and why any are left out, follows the QuickBooks bill download
  (``quickbooks.plan``): only US dollar bills you received, with a total and a date.
* Invoices don't name a property, so the person types one in the download window; it is used for
  every bill in that file. Left blank, the column is empty, to be filled in before importing.
* The GL account comes from each invoice's tax category; the person can rename each one to match
  their AppFolio chart of accounts.

Nothing existing changes: this is a separate download, switched on with the QuickBooks download
(``QUICKBOOKS_EXPORT``) or on its own with ``APPFOLIO_EXPORT``.
"""
from __future__ import annotations

import csv
import io
import os
from datetime import timedelta
from decimal import Decimal
from typing import Any

from app import quickbooks as qb

COLUMNS = ["Payee Name", "Property", "Unit", "Bill Date", "Due Date", "GL Account", "Amount", "Reference",
           "Description"]
_PROPERTY_MAX, _ACCOUNT_MAX, _NAME_MAX, _DESC_MAX = 100, 100, 100, 250


def enabled() -> bool:
    on = os.getenv("APPFOLIO_EXPORT", "").strip().lower()
    if on in {"0", "false", "no", "off"}:
        return False
    return on in {"1", "true", "yes", "on"} or qb.enabled()


def _reason(text: str) -> str:
    return text.replace("in QuickBooks", "in AppFolio").replace(
        'Download it with "Invoices I sent".', "AppFolio bills are for bills you received.")


def plan(docs: list[dict[str, Any]]) -> qb.Plan:
    p = qb.plan(docs, "bills")
    return qb.Plan(p.entries, [{**s, "reason": _reason(s["reason"])} for s in p.skipped])


def accounts_for(entries: list[qb.Entry], overrides: dict[str, str] | None) -> dict[str, str]:
    overrides = overrides or {}
    return {e.category: qb._clean(overrides.get(e.category), _ACCOUNT_MAX) or qb.DEFAULT_ACCOUNTS.get(e.category)
            or e.category_name or qb.DEFAULT_ACCOUNTS["uncategorised"] for e in entries}


def _description(e: qb.Entry) -> str:
    check = ", ".join(qb._FIELD_WORDS.get(x, x.replace("_", " ")) for x in e.flagged)
    parts = [f"Invoice {e.number}" if e.number else "", f"RAMVORA: check {check}" if check else "",
             "" if e.supplier_known else "payee not read", e.filename]
    return qb._clean(" - ".join(p for p in parts if p), _DESC_MAX)


def build(docs: list[dict[str, Any]], *, property_name: str = "", accounts: dict[str, str] | None = None,
          due_days: int = 0, date_format: str = "mdy") -> tuple[str, qb.Plan]:
    if not 0 <= int(due_days) <= 365:
        raise ValueError("Due date must be 0 to 365 days after the bill date.")
    fmt = qb._date_fmt(date_format)
    p = plan(docs)
    names = accounts_for(p.entries, accounts)
    prop = qb._csv_safe(qb._clean(property_name, _PROPERTY_MAX))
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(COLUMNS)
    for e in p.entries:
        w.writerow([qb._csv_safe(qb._clean(e.supplier, _NAME_MAX)), prop, "", e.day.strftime(fmt),
                    (e.day + timedelta(days=int(due_days))).strftime(fmt), qb._csv_safe(names[e.category]),
                    qb._money(e.total), qb._csv_safe(e.number), qb._csv_safe(_description(e))])
    return buf.getvalue(), p


def summary(docs: list[dict[str, Any]]) -> dict[str, Any]:
    """What the download window shows before the file is made."""
    p = plan(docs)
    cats: dict[str, int] = {}
    names: dict[str, str] = {}
    for e in p.entries:
        cats[e.category] = cats.get(e.category, 0) + 1
        names[e.category] = qb.DEFAULT_ACCOUNTS.get(e.category) or e.category_name
    return {
        "included": len(p.entries),
        "total": qb._money(sum((e.total for e in p.entries), Decimal("0.00"))),
        "flagged": sum(1 for e in p.entries if e.flagged),
        "payee_missing": sum(1 for e in p.entries if not e.supplier_known),
        "skipped": p.skipped,
        "categories": [{"category": c, "count": n, "default_account": names[c]} for c, n in cats.items()],
        "columns": COLUMNS,
    }
