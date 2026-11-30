"""Regression tests for the 29 Nov review addendum (branch @ 218d7bf).

Each test was run and FAILED on 218d7bf before its fix (see the addendum response),
then passed after the change.
"""
from __future__ import annotations

import pytest

from app.extraction import extract_invoice_fields as extract


# ---------------------------------------------------------------- C: numeral formats

@pytest.mark.parametrize("amount, expected", [
    ("1'234.50", "1234.50"),            # Swiss straight apostrophe
    ("1’234.50", "1234.50"),       # Swiss typographic apostrophe
    ("12'345'678.90", "12345678.90"),
    ("1,23,456.00", "123456.00"),       # Indian lakh grouping
    ("1 234,50", "1234.50"),       # thin space thousands, comma decimals
    ("1 234.50", "1234.50"),       # narrow no-break space
])
def test_grouped_amounts_read_correctly(amount, expected):
    r = extract(f"ACME AG\nInvoice No: Z-3\nDate: 2026-11-20\nTotal CHF {amount}")
    assert r["fields"]["total"] == expected, r["fields"]["total"]


@pytest.mark.parametrize("line", [
    "Total: USD 1#234.50",       # unknown separator between digit groups
    "Total: 1_234.50",
    "Total: 12'34.50",           # apostrophe group of 2: not a valid thousands group
    "Total: 1.234.5678",
    "Total: 9·999.00",      # middle dot
])
def test_truncated_numbers_are_flagged_not_silently_shortened(line):
    r = extract(f"ACME AG\nInvoice No: Z-4\nDate: 2026-11-20\n{line}")
    assert r["fields"]["total"] is None or "total" in r["fields_needing_review"], (r["fields"]["total"], r["warnings"])
    if r["fields"]["total"] is not None:
        assert any("may be cut off" in w for w in r["warnings"]), r["warnings"]


# ---------------------------------------------------------------- B: supplier

def test_supplier_is_never_an_amount_or_field_line():
    r = extract("Bill To: Customer Corp\nINVOICE\nInvoice No: A-8\nDate: 2026-11-20\nTotal: 10.00")
    assert r["fields"]["supplier_name"] is None
    assert "supplier_name" in r["fields_needing_review"]
    assert any("Supplier name was not confidently identified" in w for w in r["warnings"])


@pytest.mark.parametrize("first_line", ["Balance due: 55.00", "Amount: $10.00", "Subtotal 99.00", "Due 2026-12-01", "USD 1,200.00"])
def test_supplier_skips_label_value_and_amount_lines(first_line):
    r = extract(f"{first_line}\nAcme Supplies LLC\nInvoice No: A-9\nTotal: USD 1.00")
    assert r["fields"]["supplier_name"] == "Acme Supplies LLC"


def test_address_first_still_works():
    assert extract("123 Main Street\nAcme Supplies LLC\nInvoice No: A-8\nTotal: 1.00")["fields"]["supplier_name"] == "Acme Supplies LLC"


# ---------------------------------------------------------------- D: ambiguous lone separator

def test_lone_three_digit_group_gets_a_separator_warning():
    r = extract("Acme LLC\nInvoice No: A-5\nDate: 2026-01-01\nTotal: EUR 1.250")
    assert r["fields"]["total"] == "1250.00"
    assert any("decimal or thousands separator" in w for w in r["warnings"])
    clean = extract("Acme LLC\nInvoice No: A-5\nDate: 2026-01-01\nTotal: EUR 1.250,00")
    assert not any("decimal or thousands separator" in w for w in clean["warnings"])


def test_swiss_amounts_in_line_items():
    from app.commercial_invoice import extract_commercial_invoice
    text = ("ACME AG\nDescription            Qty   Unit Price   Amount\n"
            "Steel hammer 500g      26 pcs   152.61   3'967.86\n"
            "Copper wire 10m        3 pcs   1'250.00   3'750.00\nSubtotal: 7'717.86")
    items = extract_commercial_invoice(text)["line_items"]
    assert [(i["quantity"], i["unit_price"], i["line_total"]) for i in items] == [("26", "152.61", "3967.86"), ("3", "1250.00", "3750.00")]
