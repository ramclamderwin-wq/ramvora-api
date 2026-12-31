"""Several invoices in one file (QA addendum 9, owner request 2026-12-01).

A customer may scan a stack of invoices into one PDF. Each page is looked at on its own
and the file is cut into invoices where a new one clearly starts:

* A page starts a new invoice when it shows an invoice (or credit-note) number that differs
  from the current invoice's, together with a supplier, a date or a total. Pages marked
  "(continued)" or "Page 2 of 3" always continue the current invoice.
* A page with no number, or the same number, continues the current invoice. This keeps
  multi-page invoices (totals on the last page) in one piece.
* Till receipts (fuel stops, shops) are one per page: once a receipt has shown its total,
  the next page starts a new document, and a receipt from another shop (or after an
  unreadable page) does too, even when no invoice number could be read.
* When the signals disagree (the same number on two pages that each carry their own,
  different total; or a "continued" page with a different number) the file is NOT cut:
  it stays one result, marked as possibly holding several invoices, for a person to check.

Nothing is ever dropped silently: if the file seems to hold more than one invoice the
response says so (``multiple_invoices_detected``), even when it cannot be split safely.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from app.receipts import is_receipt

_CONTINUED = re.compile(r"\(\s*continued\s*\)|\bcontinued\s+from\b|\bcont(?:inued|'d|\.)\s+(?:from\s+)?(?:page|p\.)", re.I)
_PAGE_OF = re.compile(r"\bpage\s*(\d{1,3})\s*(?:of|/)\s*(\d{1,3})\b", re.I)
# The top of a till receipt: the shop's "City, ST 12345" line or its phone number. The middle or
# end of a long receipt never starts like this.
_TOP_ADDRESS = re.compile(r"[A-Za-z]{3,}[,.]?\s+[A-Z]{2}\.?\s+\d{5}(?:-\d{4})?\b")
_TOP_PHONE = re.compile(r"(?<!\d)\(?\d{3}\)?[\s.-]{0,2}\d{3}[\s.-]\d{4}(?!\d)")
_TOP_LINES = 8


def starts_like_a_receipt(text: str) -> bool:
    top = [ln for ln in text.splitlines() if ln.strip()][:_TOP_LINES]
    return any(_TOP_ADDRESS.search(ln) or _TOP_PHONE.search(ln) for ln in top)
_STATEMENT = re.compile(r"\bstatement\s+of\s+account\b|\baccount\s+statement\b|^\s*statement\b", re.I | re.M)


@dataclass
class PageFacts:
    number: str | None
    supplier: str | None
    date: str | None
    total: str | None
    has_header: bool
    continued: bool
    page_of: tuple[int, int] | None
    statement: bool
    receipt: bool = False   # a till receipt (fuel stop, shop): one per page, finished once it shows a total
    blank: bool = False     # nothing readable on the page
    shop_top: bool = False  # starts with the shop's address or phone (the top of a receipt)


@dataclass
class Split:
    """Page ranges (1-based, inclusive) of each invoice found in the file."""
    ranges: list[tuple[int, int]]
    uncertain: bool = False          # looks like several invoices but was not cut
    reasons: list[str] = field(default_factory=list)
    flag_pages: list[int] = field(default_factory=list)   # 1-based pages behind each reason

    @property
    def multiple(self) -> bool:
        return len(self.ranges) > 1 or self.uncertain


def _norm_number(value: str | None) -> str | None:
    return re.sub(r"[^A-Z0-9]", "", value.upper()) if value else None


def page_facts(text: str, extractor: Callable[[str], dict[str, Any]]) -> PageFacts:
    result = extractor(text) if text.strip() else {}
    fields = result.get("fields") or {}
    is_statement = (result.get("extraction_metadata") or {}).get("document_type") == "statement"
    page_of = _PAGE_OF.search(text)
    return PageFacts(
        number=_norm_number(fields.get("invoice_number")),
        supplier=fields.get("supplier_name"),
        date=fields.get("invoice_date"),
        total=fields.get("total"),
        has_header=bool(fields.get("supplier_name") or fields.get("invoice_date")),
        continued=bool(_CONTINUED.search(text)) or bool(page_of and int(page_of.group(1)) > 1),
        page_of=(int(page_of.group(1)), int(page_of.group(2))) if page_of else None,
        statement=is_statement or bool(_STATEMENT.search(text)),
        receipt=is_receipt(text),
        blank=not (fields.get("invoice_number") or fields.get("supplier_name") or fields.get("invoice_date")
                   or fields.get("total")),
        shop_top=starts_like_a_receipt(text),
    )


def split_pages(page_texts: list[str], extractor: Callable[[str], dict[str, Any]], *,
                keep_whole_when_unsure: bool = True) -> Split:
    """Decide where each invoice starts. One page (or none) is always one invoice.

    ``keep_whole_when_unsure=False`` (very large files read in the background): never fall back
    to one result for the whole file; cut where the file clearly changes and report the pages
    that looked uncertain in ``flag_pages`` so those invoices are marked for review."""
    if len(page_texts) <= 1:
        return Split([(1, max(1, len(page_texts)))])
    facts = [page_facts(t, extractor) for t in page_texts]
    starts = [0]
    reasons: list[str] = []
    flag_pages: list[int] = []
    uncertain = False
    current = facts[0]
    current_number = current.number
    totals_in_current = [current.total] if current.total else []
    text_on = [bool(t.strip()) for t in page_texts]
    current_blank = current.blank
    for i, f in enumerate(facts[1:], start=1):
        receipt_done = bool(current.receipt and totals_in_current)
        new_number = bool(f.number and f.number != current_number)
        if f.statement and not current.statement:
            # A statement after an invoice is a separate document.
            new = True
        elif f.statement and current.statement:
            # A statement lists many invoice numbers; never cut it on those. A statement from
            # another supplier (not a continuation page) is a separate document.
            new = bool(not f.continued and f.supplier and current.supplier
                       and f.supplier.lower() != current.supplier.lower())
        elif f.continued:
            new = False
            if new_number and current_number:
                uncertain = True
                flag_pages.append(i + 1)
                reasons.append(f"page {i + 1} says it continues the previous page but shows another invoice number")
        elif new_number and (f.has_header or f.total):
            new = True
        elif receipt_done and text_on[i]:
            # A till receipt that already showed its total is finished: the next page is another
            # document (photos of several receipts scanned into one PDF), unless it says it continues.
            new = True
        elif f.receipt and (f.has_header or f.total) and (current_blank or (
                f.supplier and current.supplier and f.supplier.lower() != current.supplier.lower())):
            # A receipt from another shop, or one after an unreadable page, starts its own document.
            new = True
        elif f.receipt and current.receipt and f.shop_top and not f.page_of and text_on[i]:
            # Another receipt that starts with its shop's address or phone, after a receipt whose
            # total (or this one's shop name) could not be read: still its own receipt
            # (owner's 11-receipt scan on the live server, 2026-12-15: pages 8 and 9 were joined).
            new = True
        elif f.page_of and f.page_of[0] == 1 and (f.has_header or f.total) and totals_in_current:
            # "Page 1 of N" after a finished invoice: a new document even without a readable number.
            new = True
        else:
            new = False
            if f.total and totals_in_current and f.total not in totals_in_current and f.has_header:
                uncertain = True
                flag_pages.append(i + 1)
                reasons.append(f"page {i + 1} has its own header and a different total "
                               f"but {'the same' if f.number else 'no'} invoice number")
        if new:
            starts.append(i)
            current, current_number = f, f.number
            totals_in_current = [f.total] if f.total else []
            current_blank = f.blank
        else:
            current_blank = current_blank and f.blank
            if f.number and not current_number:
                current_number = f.number
            if f.total:
                totals_in_current.append(f.total)
    bounds = starts + [len(page_texts)]
    ranges = [(bounds[k] + 1, bounds[k + 1]) for k in range(len(starts))]
    if uncertain and keep_whole_when_unsure:
        # Do not guess: keep the file whole and ask a person to check it.
        return Split([(1, len(page_texts))], uncertain=True, reasons=reasons, flag_pages=flag_pages)
    return Split(ranges, uncertain=uncertain, reasons=reasons, flag_pages=flag_pages)
