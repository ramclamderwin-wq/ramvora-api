"""The customer's own currency choice for an upload (owner request 2026-12-05).

On the website the person uploading can pick one currency for everything in that upload, before
uploading. Their choice replaces the currency the reader found: it is saved as the invoice's
currency and no longer needs review. If the document clearly printed a different currency, a
warning says so (the choice still wins). Amounts are never changed or converted.

Left on "Auto" (the default; the website reads the currency from each document), nothing changes: results are exactly as before.
"""
from __future__ import annotations

from typing import Any

from app.extraction import _CURRENCY_CODES

# Shown first in the upload menu; the rest follow alphabetically.
COMMON = ("USD", "CAD", "EUR", "GBP", "MXN", "AUD")
# Every code that could be chosen before stays choosable (saved choices keep working).
_MORE = {"XCD", "BBD", "BSD", "KYD", "BMD", "AWG", "ANG", "GYD", "SRD", "HTG"}
CHOICES: tuple[str, ...] = COMMON + tuple(sorted((set(_CURRENCY_CODES) | _MORE) - set(COMMON)))


def valid(code: str | None) -> str | None:
    """The chosen code ("" or None = read from each document). Raises ValueError for unknown codes."""
    value = (code or "").strip().upper()
    if not value:
        return None
    if value not in CHOICES:
        raise ValueError("Unknown currency.")
    return value


def _apply_one(result: dict[str, Any], code: str) -> None:
    fields = result.get("fields")
    if not isinstance(fields, dict):
        return
    found = (fields.get("currency") or "").upper() or None
    fields["currency"] = code
    review = [f for f in (result.get("fields_needing_review") or []) if f != "currency"]
    result["fields_needing_review"] = review
    warnings = [w for w in (result.get("warnings") or []) if "currenc" not in str(w).lower()]
    if found and found != code:
        warnings.append(f"You chose {code} for this upload; the document appears to show {found}. "
                        "Amounts were not converted.")
    result["warnings"] = warnings
    result["currency_source"] = "customer_choice"
    if "review_required" in result:
        result["review_required"] = bool(review)


def apply(result: dict[str, Any], code: str | None) -> dict[str, Any]:
    """Set the chosen currency on a reading result (and on each invoice of a multi-invoice file)."""
    if not code or not isinstance(result, dict):
        return result
    for part in result.get("invoices") or []:
        if isinstance(part, dict):
            _apply_one(part, code)
    _apply_one(result, code)
    return result
