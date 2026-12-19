"""Store receipt photos read on the site (owner's own receipts, 2026-12-19). Made-up shops and
numbers in the same layouts: a survey deadline taken as the date, a chain named only in its logo
and footer, a misread total that the printed tax rate settles, an unreadable tax amount, and item
lines with stray marks from the paper's edge."""
from __future__ import annotations

from app.web import _web_result

DEPT_STORE = """BRIGHTWAY
11 OAK AVENUE
SPRINGFIELD, CA 90001
REGULAR SALE
73-BATH & BODY/HE 027480984   $7.99. |
94-MISCELLANEOUS 083487677   $0.99 |
81-STATIONERY   090210068   $4.99 |
85-GOURMET FOOD   0265463999   $3.99 N
73-BATH & BODY/WE 066869362   97,99 1
Subtota]   25,95
CA 10,250% Sales Tax   0035
Total   $28.20
CONTACTLESS
AUTH# 915123
APPROVED
BRIGHTWAY VALUES YOUR FEEDBACK!
Respond by 12/29/26
Sold Item Count = 5
100693 5 3671 12/15/2026 17:32:22   1055
Customer Copy
"""

BULLSEYE = """Springfield Oak - 555-0100
10 Oak Blvd
Springfield, California 90001
11/29/2026 07:03 PM
APPAREL
243134098 Goodfellow Shirt   $6.00   )
Regular Price $10.00
SUBTOTAL   $6.00
-T = CA TAX 11.25000 on $6.00   go.ce   b
TOTAL   $6.66.»
x8974 VISA CHARGE   $6. 6c
AID: A0000000031010
VISA CREDIT
AUTH CODE:   0038.1
WHEN YOU RETURN ANY ITEM, YOUR RETURN CREDIT WILL NOT INCLUDE ANY
Help make your Target Run better.
Take a 2 minute survey about today's trip
informtarget.com
"""


def test_a_survey_deadline_is_not_the_purchase_date():
    assert _web_result(DEPT_STORE)["fields"]["invoice_date"] == "2026-12-15"


def test_department_store_items_tax_and_total():
    r = _web_result(DEPT_STORE)
    f = r["fields"]
    assert (f["subtotal"], f["total"]) == ("25.95", "28.20")
    # "Sales Tax 0035": unreadable; worked out as total minus subtotal and flagged.
    assert f["tax"] == "2.25" and "tax" in r["fields_needing_review"]
    # "STATIONERY" is an item (not a fuel station line); "97,99 1" is "$7.99 T".
    assert [i["line_total"] for i in r["line_items"]] == ["7.99", "0.99", "4.99", "3.99", "7.99"]


def test_a_chain_named_only_in_its_footer_and_a_misread_total():
    r = _web_result(BULLSEYE)
    f = r["fields"]
    assert f["supplier_name"] == "Target"
    # "TOTAL $6.66" for 6.68: 11.25% on $6.00 is 0.68, and 6/8 look alike on a photo.
    assert f["total"] == "6.68" and f["tax"] == "0.68" and "total" in r["fields_needing_review"]
    assert [i["line_total"] for i in r["line_items"]] == ["6.00"]


def test_a_printed_rate_does_not_override_a_total_that_differs_by_more_than_a_lookalike_digit():
    text = BULLSEYE.replace("TOTAL   $6.66.»", "TOTAL   $7.50")
    assert _web_result(text)["fields"]["total"] == "7.50"


def test_a_purchase_date_on_a_deadline_free_receipt_is_unchanged():
    text = DEPT_STORE.replace("Respond by 12/29/26\n", "")
    assert _web_result(text)["fields"]["invoice_date"] == "2026-12-15"
