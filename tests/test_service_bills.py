"""Bookkeeper review 2026-12-22: a waste-service bill read with the logo in the supplier name, no
date, no invoice number, no total and no lines, and a year "2022" read as an amount. Made-up
bills in the same patterns (no customer data)."""
from decimal import Decimal

from app.commercial_invoice import extract_line_items
from app.web import _web_result

WASTE = """& 7 Summit Ridge Waste Services
PO Box 4410, Phoenix, AZ 85001 (800) 555-0142
Account Number   Invoice Number   Invoice Date   Due Date
3-0412-0098812   0412-002281734   02/01/2022   02/21/2022
Service Address: 1180 W Camelback Rd, Phoenix AZ
Bill To: Desert Bloom Dental LLC, 22 E Palm Ln, Phoenix AZ 85004
Description   Service Period   Amount
2 Yd Container Service 1X Per Week   01/01/2022 - 01/31/2022   142.18
Fuel Recovery Fee   01/01/2022 - 01/31/2022   21.33
Environmental Recovery Fee   01/01/2022 - 01/31/2022   18.47
Container Rental 2022   12.00
Admin Fee   4.99
Current Charges   198.97
Previous Balance   176.40
Payment Received 01/14/2022 - Thank -176.40 You
Total Amount Due   $198.97
Please return this portion with your payment. Amount Due by 02/21/2022
"""


def test_service_bill_header_is_read():
    r = _web_result(WASTE)
    f = r["fields"]
    assert f["supplier_name"] == "Summit Ridge Waste Services"          # not "& 7 Summit ..."
    assert f["invoice_number"] == "0412-002281734"                        # not the account number
    assert f["invoice_date"] == "2022-02-01"                              # not the due date
    assert f["total"] == "198.97"
    assert "total" not in r["fields_needing_review"]


def test_service_bill_lines_without_a_quantity_column():
    r = _web_result(WASTE)
    assert [(i["description"], i["line_total"]) for i in r["line_items"]] == [
        ("2 Yd Container Service 1X Per Week", "142.18"), ("Fuel Recovery Fee", "21.33"),
        ("Environmental Recovery Fee", "18.47"), ("Container Rental 2022", "12.00"), ("Admin Fee", "4.99")]
    assert r["line_items_total"] == "198.97" and "line_items" not in r["fields_needing_review"]


def test_amount_only_lines_are_kept_only_when_they_add_up():
    # One amount changed: the rows no longer reach the bill's figure, so nothing is guessed.
    items, _ = extract_line_items(WASTE.replace("4.99", "5.99"), "USD", Decimal("198.97"))
    assert items == []


def test_a_year_in_the_description_is_not_a_quantity():
    for text in ("Qty   Description   Rate   Amount\n1   Annual Permit 2022   35.00   35.00\n"
                 "2   Container Rental 2022   12.00   24.00\nSubtotal   59.00",
                 "Description   Qty   Amount\nAnnual Permit 2022   1   35.00\nService for 2022   1   24.00\nSubtotal   59.00",
                 "Qty   Description   Amount\n1   Annual Permit 2022   35.00\n1   Service Jan 2022   24.00\nTotal   59.00"):
        items, _ = extract_line_items(text, "USD", None)
        assert [i["description"].endswith("2022") for i in items] == [True, True], text
        assert all(i["quantity"] in ("1", "2") for i in items), text


def test_a_real_quantity_like_a_year_is_kept_when_the_sum_proves_it():
    items, _ = extract_line_items("Description   Qty   Price   Amount\nWashers   2020   0.01   20.20\n"
                                  "Bolts   2000   0.01   20.00\nSubtotal   40.20", "USD", None)
    assert [(i["description"], i["quantity"]) for i in items] == [("Washers", "2020"), ("Bolts", "2000")]


def test_a_count_in_brackets_stays_in_the_description():
    items, _ = extract_line_items("Qty   Description   Rate   Amount\n1   Rodent Bait Station Check (6)   45.00   45.00\n"
                                  "2   Fly Light Refill   18.50   37.00\nSubtotal   82.00", "USD", None)
    assert [(i["description"], i["quantity"]) for i in items] == [("Rodent Bait Station Check (6)", "1"), ("Fly Light Refill", "2")]
