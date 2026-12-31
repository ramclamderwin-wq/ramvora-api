"""Launch checklist item 4 (2026-12-02): known accuracy gaps from the QA package.
Inputs are written here from the patterns, not copied from benchmark files."""
from __future__ import annotations

import pytest

from app.extraction import extract_invoice_fields as x


def doc(*lines):
    return "\n".join(["Acme Supplies (Pty) Ltd", "TAX INVOICE", "Invoice No: INV-1", "Date: 15 March 2026", *lines])


def rate_warning(r):
    return [w for w in r["warnings"] if "rate printed" in w]


def test_wrong_vat_amount_is_flagged():
    """Q18 pattern: 'VAT 15%' but the amount is 10% of the subtotal; the totals still add up."""
    r = x(doc("Subtotal   ZAR 5,966.37", "VAT 15%   ZAR 596.64", "TOTAL   ZAR 6,563.01"))
    assert r["review_required"] is True and "tax" in r["fields_needing_review"]
    assert "894.96" in rate_warning(r)[0]


@pytest.mark.parametrize("lines", [
    ("Subtotal   ZAR 5,966.37", "VAT 15%   ZAR 894.96", "TOTAL   ZAR 6,861.33"),                 # correct VAT
    ("Subtotal   USD 100.00", "Discount   -10.00", "Sales Tax 8%   7.20", "Total   USD 97.20"),   # tax after discount
    ("Subtotal   USD 100.00", "Shipping   20.00", "Sales Tax 10%   12.00", "Total   USD 132.00"),  # shipping taxed
    ("Subtotal   ZAR 1,150.00", "VAT 15%   ZAR 150.00", "TOTAL   ZAR 1,150.00"),                    # prices include VAT
    ("Subtotal   R -3,397.84", "VAT 15%   R -509.68", "TOTAL   R -3,907.52"),                       # credit note
    ("Fee   1   500.00   15%", "Disbursement   1   9,045.85   0%", "Subtotal   R9 545.85",
     "VAT 15% on fees   R75.00", "TOTAL   R9 620.85"),                                               # VAT on fees only
    ("Subtotal   NAD 1,000.00", "Withholding tax 10%   -100.00", "Total   NAD 900.00"),              # withholding
    ("Subtotal   ZAR 1,000.00", "VAT 0%   ZAR 0.00", "TOTAL   ZAR 1,000.00"),                       # zero-rated
    ("Subtotal   GBP 100.00", "VAT 20%   20.01", "TOTAL   GBP 120.01"),                              # rounding
])
def test_correct_or_unjudgeable_tax_is_not_flagged_by_the_rate_check(lines):
    assert rate_warning(x(doc(*lines))) == []


DUAL = ["Vaalrand Clearing & Forwarding (Pty) Ltd   TAX INVOICE", "Invoice #:   2026/0001", "Date:   18/11/2025",
        "Description   Qty   Unit USD   Amount USD   Amount ZAR", "Customs clearance fee   1   105.04   105.04   1,938.11",
        "Cargo inspection   1   74.58   74.58   1,376.09", "Subtotal   US$ 179.62", "TOTAL USD   US$ 179.62",
        "Exchange rate: 1 USD = 18.4512 ZAR", "TOTAL INVOICE AMOUNT PAYABLE   ZAR   R 3 314,20"]


def test_dual_currency_subtotal_is_converted_to_the_total_currency():
    """Q07 pattern: subtotal printed in USD, amount payable in ZAR, exchange rate printed."""
    r = x("\n".join(DUAL))
    f = r["fields"]
    assert (f["currency"], f["subtotal"], f["total"]) == ("ZAR", "3314.20", "3314.20")
    assert any("converted to ZAR 3314.20" in w for w in r["warnings"])
    assert not any("does not equal the extracted total" in w for w in r["warnings"])


def test_no_conversion_without_a_matching_printed_rate():
    lines = [l for l in DUAL if not l.startswith("Exchange rate")]
    r = x("\n".join(lines))
    assert r["fields"]["subtotal"] == "179.62" and "subtotal" in r["fields_needing_review"]


@pytest.mark.parametrize("line,amount", [("Subtotal   US$ 179.62", "179.62"), ("Subtotal   N$ 50,240.32", "50240.32")])
def test_a_space_after_a_currency_symbol_is_a_normal_label(line, amount):
    r = x(doc(line, "TOTAL   " + line.split("   ")[1]))
    assert r["fields"]["subtotal"] == amount
    assert not any("unclear label" in w for w in r["warnings"])


def us(addr, *lines):
    return "\n".join(["Acme Industrial Supply Co", addr, "INVOICE", "Invoice No: ACM-1", "Date: March 15, 2026", *lines])


def test_dollar_sign_with_a_us_address_is_usd_without_a_flag():
    r = x(us("100 Main St, Austin, TX 78701", "Subtotal $100.00", "Sales Tax $8.25", "Total $108.25"))
    assert r["fields"]["currency"] == "USD" and "currency" not in r["fields_needing_review"]
    assert not any("inferred from a '$' sign" in w for w in r["warnings"])


@pytest.mark.parametrize("addr", ["200 King St W, Toronto, ON M5V 3L9", "1 George St, Sydney, Australia 2000"])
def test_dollar_sign_from_another_dollar_country_is_still_flagged(addr):
    r = x(us(addr, "Subtotal $100.00", "Tax $13.00", "Total $113.00"))
    assert "currency" in r["fields_needing_review"]


def test_dollar_sign_with_no_address_is_usd_without_a_flag():
    r = x(us("No address line", "Subtotal $100.00", "Tax $13.00", "Total $113.00"))
    assert r["fields"]["currency"] == "USD" and "currency" not in r["fields_needing_review"]


def test_clear_credit_note_is_labelled_but_not_forced_into_review():
    r = x("\n".join(["Severn Workshop Supplies plc", "CREDIT NOTE", "Credit Note No: CN060662", "Date: 23 June 2026",
                     "Subtotal   GBP -3,154.44", "VAT 20%   GBP -630.89", "TOTAL   GBP -3,785.33"]))
    assert r["extraction_metadata"]["document_type"] == "credit_note"
    assert any("credit note" in w for w in r["warnings"]) and r["review_required"] is False


def test_credit_note_that_does_not_add_up_is_still_flagged():
    r = x("\n".join(["Severn Workshop Supplies plc", "CREDIT NOTE", "Credit Note No: CN1", "Date: 23 June 2026",
                     "Subtotal   GBP -3,154.44", "VAT 20%   GBP -630.89", "TOTAL   GBP -4,785.33"]))
    assert r["review_required"] is True and "total" in r["fields_needing_review"]


def test_us_customer_of_a_canadian_supplier_keeps_the_dollar_flag():
    text = "\n".join(["Maple Parts Ltd", "55 Bay St, Toronto, ON M5J 2T3, Canada", "Bill To: Acme Inc, Austin, TX 78701",
                     "INVOICE", "Invoice No: MP-1", "Date: March 15, 2026", "Subtotal $100.00", "Total $100.00"])
    assert "currency" in x(text)["fields_needing_review"]


def test_no_currency_printed_with_a_us_address_is_usd_without_a_flag():
    # Many receipts print bare numbers (owner's decision 2026-12-23).
    r = x(us("96 Water Street, Bayside, NC 32162", "Subtotal 71.04", "Sales Tax 4.97", "Total 76.01"))
    assert r["fields"]["currency"] == "USD" and "currency" not in r["fields_needing_review"]


def test_no_currency_printed_and_no_us_address_is_still_flagged():
    r = x(us("No address line", "Subtotal 71.04", "Sales Tax 4.97", "Total 76.01"))
    assert r["fields"]["currency"] is None and "currency" in r["fields_needing_review"]


SUPERMARKET = ["CORNER GROCERS", "STORE 12", "891 Market St Millbrook", "SPARKLING WTR 2.47 F", "CEREAL OAT 2.05 F",
               "MFR COUPON 0.25-", "MILK 1GAL 5.86 F", "SUBTOTAL 10.13", "TAX 0.33", "**** BALANCE 10.46",
               "EBT SNAP 10.46", "CHANGE 0.00", "TOTAL NUMBER OF ITEMS SOLD = 3", "STORE CARD SAVINGS + COUPONS 0.25",
               "03/19/2025 2:47pm 684 7 481 2596"]


def test_a_supermarket_receipt_that_adds_up_is_not_flagged():
    # Made-up copy of the supermarket check receipt (owner request 2026-12-23): an item count is not a
    # total without decimals, EBT SNAP means US dollars, and a receipt prints no invoice number.
    r = x("\n".join(SUPERMARKET))
    assert r["fields"]["total"] == "10.46" and r["fields"]["currency"] == "USD"
    assert r["fields_needing_review"] == [], (r["fields_needing_review"], r["warnings"])
    assert not any("without a decimal point" in w for w in r["warnings"])


FEE_RECEIPT = ["CORNER GROCERS", "225 Main St", "Venice, CA 90291", "PIZZA SLICE $12.49 T", "Qty 3 Reg $4.49 ea",
               "Savings with Prime ($0.98)", "SPRING WATER $1.58 F", "CRV SGL 24OZ and UP $0.20", "CARRY OUT BAG CHARGE FT",
               "Subtotal: $15.25", "Total Savings: -$0.98", "Net Sales: $14.27", "Bag Fee: $0.10EA $0.10",
               "Tax: 10.25% $1.28", "Total: $15.65", "Sold Items: 6", "VISA $15.65", "CHANGE $0.00",
               "12/24/2026 11:14 AM", "Thank you for shopping"]


def test_a_bag_fee_is_counted_so_a_correct_receipt_adds_up():
    # Made-up copy of a grocery receipt layout (owner request 2026-12-24): 15.25 - 0.98 + 0.10 bag fee
    # + 1.28 tax = 15.65. Without the fee every amount was flagged.
    r = x("\n".join(FEE_RECEIPT))
    f = r["fields"]
    assert (f["subtotal"], f["tax"], f["total"], f.get("fees")) == ("15.25", "1.28", "15.65", "0.10")
    assert not {"subtotal", "tax", "total", "discount"} & set(r["fields_needing_review"]), r["fields_needing_review"]


def test_item_prices_after_savings_add_up_and_need_no_ai_reader():
    # "PIZZA SLICE 12.49" is already after its savings: the items add up to the Net Sales line,
    # so the receipt is not flagged and the paid AI reader is not called for it.
    from app.web import _web_result
    from app.ai_fallback import problems
    r = _web_result("\n".join(FEE_RECEIPT))
    assert [i["line_total"] for i in r["line_items"]] == ["12.49", "1.58", "0.20"]
    assert r["fields_needing_review"] == ["invoice_number"] or not r["fields_needing_review"], r["fields_needing_review"]
    assert problems(r) == []


@pytest.mark.parametrize("label", ["Service Fee", "Delivery Fee", "Convenience Fee", "Surcharge"])
def test_other_fees_are_counted_too(label):
    r = x(us("100 Main St, Austin, TX 78701", "Subtotal $40.00", f"{label} $2.50", "Sales Tax $3.30", "Total $45.80"))
    assert r["fields"].get("fees") == "2.50" and "total" not in r["fields_needing_review"]


def test_a_fee_that_does_not_close_the_gap_is_not_used():
    r = x(us("100 Main St, Austin, TX 78701", "Subtotal $40.00", "Service Fee $2.50", "Sales Tax $3.30", "Total $49.00"))
    assert "fees" not in r["fields"] and "total" in r["fields_needing_review"]
