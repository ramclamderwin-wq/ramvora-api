"""Independent QA report v2 (public benchmark, 22d95e4): one test per reported failure pattern.
Inputs are written here in the layout RAMVORA's text reader produces (3+ spaces = new column);
they are not copied from the benchmark. Each failed on 22d95e4."""
from __future__ import annotations

import pytest

from app.extraction import extract_invoice_fields as extract

US = """Bill To: Hayes & Mitchell LLP
  100 Federal Plaza, Suite 1800
  Chicago, IL 60603

Greenleaf Office Supply   INVOICE
2200 Peachtree Road NE
Atlanta, GA 30309   Invoice #:   GLO-9301
Tel (404) 555-0178 | billing@greenleaf-office.com   Date:   04/22/2024
Tax ID: 58-5678901   Due Date:   05/22/2024

Subtotal   $1,000.00
Sales Tax   $82.50
Total Due   $1,082.50"""

ZA = """Bill To: Ostwall Trucking (Pty) Ltd Ostwall Trucking (Pty) Ltd
  407 Dock Road 407 Dock Road
  Cape Town, 8001 Cape Town, 8001
  VAT No: 4123456789

TAX INVOICE   Blouberg Tyre & Parts (Pty) Ltd
39 Church Street   Invoice No . :   2026/2251
Gqeberha, 6001   Date :   18/01/2026
Tel +27 41 555 0101 | ar@bloubergtyre.co.za

Subtotal   R21 279.25
VAT 15%   R3 191.89
TOTAL   R24 471.14"""


def test_supplier_is_the_letterhead_not_the_buyer_address():
    assert extract(US)["fields"]["supplier_name"] == "Greenleaf Office Supply"
    assert extract(ZA)["fields"]["supplier_name"] == "Blouberg Tyre & Parts (Pty) Ltd"


def test_doubled_bold_text_is_collapsed_and_never_the_supplier():
    f = extract(ZA)["fields"]
    assert "Ostwall" not in (f["supplier_name"] or "")


def test_invoice_number_is_never_part_of_a_company_name():
    text = "INVOICE   Northwind Logistics LLC\nInvoice #:   NWL-20240410-012\nTotal: USD 10.00"
    assert extract(text)["fields"]["invoice_number"] == "NWL-20240410-012"
    assert extract(ZA)["fields"]["invoice_number"] == "2026/2251"


def test_date_in_a_right_hand_column_is_found():
    assert extract(US)["fields"]["invoice_date"] == "2024-04-22"
    assert extract(ZA)["fields"]["invoice_date"] == "2026-01-18"


def test_day_month_order_from_due_date_and_terms():
    text = ("Acme Ltd\nInvoice No: A-1\nDate: 09/11/2025\nTerms: 30 days\nDue Date: 09/12/2025\n"
            "Total: GBP 10.00")
    r = extract(text)
    assert r["fields"]["invoice_date"] == "2025-11-09" and "invoice_date" not in r["fields_needing_review"]


def test_day_month_order_from_another_unambiguous_date():
    text = "Acme Ltd\nInvoice No: A-2\nDate: 05/06/2025\nDue Date: 25/07/2025\nTotal: EUR 10.00"
    assert extract(text)["fields"]["invoice_date"] == "2025-06-05"


@pytest.mark.parametrize("label", ["Credit Date", "Datum", "Tax Point"])
def test_more_date_labels(label):
    assert extract(f"Acme GmbH\nInvoice No: A-3\n{label}:   2026-06-21\nTotal: EUR 1.00")["fields"]["invoice_date"] == "2026-06-21"


def test_local_currency_symbols():
    assert extract(ZA)["fields"]["currency"] == "ZAR"
    assert extract("Kalahari Supplies (Pty) Ltd\nInvoice No: N-1\nTotal   N$ 498.00")["fields"]["currency"] == "NAD"
    assert extract("Copperline Supplies Ltd\nInvoice No: Z-1\nTotal   K 1,250.00")["fields"]["currency"] == "ZMW"


def test_dollar_sign_on_a_namibian_invoice_is_nad():
    text = "Erongo Parts (Pty) Ltd\nTel +264 64 555 0101\nInvoice No: N-2\nTotal: $ 100.00"
    assert extract(text)["fields"]["currency"] == "NAD"


def test_product_codes_and_tyre_sizes_are_not_currencies():
    text = ("Acme Supply Co\nInvoice No: P-1\nCOP120 Copy paper 2 5.00 10.00\n"
            "TRU921 Truck tyre 315/80R22.5 drive 1 300.00 300.00\nTotal: $ 310.00")
    assert extract(text)["fields"]["currency"] == "USD"


def test_rand_amount_written_against_the_symbol_keeps_all_digits():
    f = extract(ZA)["fields"]
    assert (f["subtotal"], f["tax"], f["total"]) == ("21279.25", "3191.89", "24471.14")


def test_payable_total_wins_on_dual_currency_invoices():
    text = ("Acme (Pty) Ltd\nInvoice No: D-1\nTOTAL USD   US$ 179.62\n"
            "TOTAL INVOICE AMOUNT PAYABLE   ZAR   R 3 314,20")
    assert extract(text)["fields"]["total"] == "3314.20"


def test_review_required_only_with_a_reason():
    clean = extract(US)
    # Item 4d (2026-12-02): '$' on an invoice with US addresses (IL 60603, GA 30309) is USD without a flag.
    assert clean["fields"]["currency"] == "USD" and clean["review_required"] is False
    abroad = extract(US.replace("Chicago, IL 60603", "Toronto, ON M5V 3L9"))   # another dollar country present
    assert "currency" in abroad["fields_needing_review"] and abroad["review_required"] is True
    complete = extract(US.replace("$", "USD "))
    assert complete["review_required"] is False and complete["fields_needing_review"] == []
    missing = extract("Acme LLC\nInvoice No: A-9")
    assert missing["review_required"] is True and "total" in missing["fields_needing_review"]


def test_currency_follows_the_payable_total_and_multi_currency_is_flagged():
    """QA addendum 4: dual-currency invoices took the currency of the other total; a multi-currency
    freight invoice's wrong currency was not flagged."""
    dual = ("Acme (Pty) Ltd\nInvoice No: D-2\nCurrency:   EUR\nSubtotal   € 162.48\nTOTAL EUR   € 162.48\n"
            "Exchange rate: 1 EUR = 19.9871 NAD\nTOTAL INVOICE AMOUNT PAYABLE   NAD   N$ 3,247.51")
    r = extract(dual)
    assert (r["fields"]["currency"], r["fields"]["total"]) == ("NAD", "3247.51") and "currency" in r["fields_needing_review"]
    multi = ("Walvis Freight (Pty) Ltd\nInvoice No: F-1\nOcean freight   USD   1 803,93   18,4500   33 282,51\n"
             "Port dues   ZAR   2 317,48\nSubtotal   R 35 600,00\nTOTAL   R 35 600,00")
    r = extract(multi)
    assert r["fields"]["currency"] == "ZAR" and "currency" in r["fields_needing_review"]
    single = extract("Acme LLC\nInvoice No: S-1\nSubtotal: USD 10.00\nTotal: USD 10.00")
    assert "currency" not in single["fields_needing_review"]
