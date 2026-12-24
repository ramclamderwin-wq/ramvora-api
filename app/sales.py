"""Invoices the customer SENT (sales), as opposed to bills they received (owner request 2026-12-11:
"these are invoices outgoing").

On the upload page the person picks "Bills I received" (the default, exactly as before) or
"Invoices I sent". For an invoice they sent:

* the business on the invoice (``supplier_name``) is their own business, and the customer it was
  sent to is read from the "Bill To" block (``fields.customer_name``);
* its category is "Sales income" (Schedule C line 1), not an expense, and the supplier memory for
  expenses is not used or changed;
* QuickBooks downloads of bills or paid receipts leave it out (it is not a bill), and it can be
  downloaded as a QuickBooks sales invoice instead.

The choice can be changed later on the invoice page. Left on "Bills I received", nothing changes.
"""
from __future__ import annotations

import re
from typing import Any

SENT = "sent"
RECEIVED = "received"
SALES_CATEGORY = "sales_income"


def valid(direction: str | None) -> str | None:
    """"sent" for invoices the customer sent; None for bills received (the default)."""
    value = (direction or "").strip().lower()
    if value in ("", RECEIVED, "bills", "bill"):
        return None
    if value in (SENT, "sales", "sale"):
        return SENT
    raise ValueError("Choose bills you received or invoices you sent.")


def is_sale(result: dict[str, Any] | None) -> bool:
    return isinstance(result, dict) and result.get("direction") == SENT


# ----------------------------------------------------------------------------- the customer

_BILL_TO = re.compile(r"^\s*(?:bill(?:ed)?\s+to|sold\s+to|invoice\s+to|customer|client)\b\s*[:\-]?\s*(.*)$", re.I)
_CONTACT_LINE = re.compile(r"@|\b(?:phone|tel|cell|fax|mobile|email|e-mail|www)\b|\bTIN\b|\(\d{3}\)\s*\d", re.I)
_STOP = re.compile(r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d[.,]\d{2}\b|^\s*(?:description|qty|quantity|item|total|date)\b", re.I)


def _name_like(text: str, seller: str | None) -> str | None:
    from app.extraction import _COMPANY_END, _looks_like_a_name, _looks_like_address_or_contact
    cand = re.sub(r"\s{2,}.*$", "", text.strip()).strip(" .,:;|-")
    if len(cand) < 3 or (seller and cand.lower().replace("'", "") == seller.lower().replace("'", "")):
        return None
    if _looks_like_address_or_contact(cand) or not re.search(r"[A-Za-z]{2}", cand):
        return None
    letters = sum(ch.isalpha() for ch in cand)
    if letters < 3 or letters < len(cand.replace(" ", "")) * 0.7:
        return None                                    # OCR noise ("ve", "ae] imac]")
    words = cand.split()
    if _looks_like_a_name(cand) or _COMPANY_END.search(cand) or (
            1 <= len(words) <= 6 and all(w[0].isupper() or not w[0].isalpha() for w in words) and letters >= 4):
        return cand[:120]
    return None


def customer_name(text: str, seller: str | None = None) -> tuple[str | None, str]:
    """(name, how it was found) of the customer an invoice was sent to.

    1. The line after (or on) a "Bill To" / "Sold To" / "Customer" label.
    2. On scans where that label was lost: the first name-like line after the letterhead's contact
       lines (phone, e-mail, tax number), before the dates and amounts begin."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    for i, line in enumerate(lines):
        m = _BILL_TO.match(line)
        if not m:
            continue
        for cand in [m.group(1)] + lines[i + 1:i + 3]:
            name = _name_like(cand, seller)
            if name:
                return name, "label"
        break
    first_contact = next((i for i, line in enumerate(lines[:25]) if _CONTACT_LINE.search(line)), None)
    if first_contact is None:
        return None, ""
    for line in lines[first_contact + 1:first_contact + 9]:
        if _STOP.search(line):
            break
        if _CONTACT_LINE.search(line):
            continue                                   # more of the letterhead (e-mail under the phone)
        name = _name_like(line, seller)
        if name:
            return name, "position"
    return None, ""


# ----------------------------------------------------------------------------- applying the choice

def _sales_block() -> dict[str, Any]:
    from app.categories import BY_ID, DISCLAIMER
    cat = BY_ID[SALES_CATEGORY]
    return {"category": cat.id, "name": cat.name, "schedule_c_line": cat.line, "status": "suggested",
            "reason": "An invoice you sent: money coming in from a customer.", "disclaimer": DISCLAIMER}


def bill_to(text: str, seller: str | None) -> dict[str, Any] | None:
    """What reading saves for every website upload, so the choice can be made (or changed) later."""
    name, how = customer_name(text, seller)
    return {"name": name, "found_by": how} if name else None


def _apply_one(result: dict[str, Any]) -> None:
    fields = result.get("fields")
    if not isinstance(fields, dict):
        return
    result["direction"] = SENT
    found = result.get("bill_to") or {}
    if not fields.get("customer_name"):
        fields["customer_name"] = found.get("name")
        if found.get("found_by") != "label":
            review = set(result.get("fields_needing_review") or [])
            review.add("customer_name")
            result["fields_needing_review"] = sorted(review)
    result["tax_category"] = _sales_block()
    for item in result.get("line_items") or []:
        if isinstance(item, dict) and item.get("tax_category"):
            item["tax_category"] = {"category": SALES_CATEGORY, "schedule_c_line": "1", "status": "from_invoice"}


def apply(result: dict[str, Any], direction: str | None) -> dict[str, Any]:
    """Mark a reading result (and each invoice of a multi-invoice file) as an invoice the customer sent."""
    if direction != SENT or not isinstance(result, dict):
        return result
    for part in result.get("invoices") or []:
        if isinstance(part, dict) and part.get("status", "ok") == "ok":
            _apply_one(part)
    _apply_one(result)
    return result


def unapply(result: dict[str, Any]) -> dict[str, Any]:
    """Back to a bill received: the sales marks and the sales category are removed."""
    result.pop("direction", None)
    if (result.get("tax_category") or {}).get("category") == SALES_CATEGORY:
        result.pop("tax_category", None)
    result["fields_needing_review"] = [f for f in (result.get("fields_needing_review") or []) if f != "customer_name"]
    for item in result.get("line_items") or []:
        if isinstance(item, dict) and (item.get("tax_category") or {}).get("category") == SALES_CATEGORY:
            item.pop("tax_category", None)
    return result
