"""Receipt photo brief (2026-12-22): the same three store receipts, sent again through a chat app
that recompressed them. Made-up shops and numbers in the layouts the reader saw:
- a faded tax amount ("$0.66" for 0.68) on a line that prints its own rate and base
  ("TAX 11.25000 on $6.00"), with an unreadable total line and a payment line misread too;
- an item marked "N" (not taxed), so the printed rate applies to the other items only;
- OCR noise from a barcode spelling a currency code ("HULU ULE DOP AAN") on a $ receipt;
- an item line ending in stray marks ("Goodfel 1 W&Co   [   $6.00   p")."""
from __future__ import annotations

from app.web import _web_result

FADED_RATE = """Springfield Oak - 555-0100
10 Oak Blvd
Springfield, California 90001
11/29/2026 07:03 PM
4 apPAREL
343134098 Demofel 1 W&Co   [   $6.00   p
Regular Price $10.00   .
SUBTOTAL   $6.00   ]
|   Y = CA TAX 11.25000 on $6.00   $0.66
P   TOTAL   $6.€é
x8574 VISA CHARGE   $6.64   ,
AID: A0000000031010
VISA CREDIT
AUTH CODE:   00381
WHEN YOU RETURN ANY ITEM, YOUR
RETURN CREDIT WILL NOT INCLUDE ANY
PROMOTIONAL. DISCOUNT OR COUPON
YOUR TOTAL SAVINGS THIS TRIP:
{   $4.00   |
Help make your shopping trip better.
Take a 2 minute survey about today's trip:
Please take this survey within 7 days
"""

UNTAXED_ITEM = """BRIGHTWAY
11 OAK AVENUE
SPRINGFIELD, CA 90001
United States
REGULAR SALE
73-BATH & BODY/WE 027480984   $7.99 |
94-MISCELLANEOUS 083487677   $0.99 |
81-STATIONERY   090210068   $4.99 |
g5-GOURMET FOOD 026546309   $3.99 N
73-BATH & BODY/WE 0668693962   97,99 |
subtota]   25,95
CA 10,250% Sales Tax   a
Tota]   $28.20
MINA A AA ast 48.90 al
TRANSACTION RECORD
PURCHASE
EXPIRES #4/#* CONTACTLESS
AUTH# 915123
APPLICATION LABEL VISA CREDIT
1782464   1479462   12-15-2026 17:32:4
APPROVED
Change   $0.00
BRIGHTWAY VALUES YOUR FEEDBACK!
Respond by 12/29/26
Sold Item Count = 5
HULU ULE DOP AAN
Customer Copy
"""


def test_a_faded_tax_amount_is_settled_by_the_rate_printed_on_its_line():
    r = _web_result(FADED_RATE)
    f = r["fields"]
    assert (f["subtotal"], f["tax"], f["total"]) == ("6.00", "0.68", "6.68")
    assert {"tax", "total"} <= set(r["fields_needing_review"])        # used, but flagged for checking
    assert any("0.68" in w and "Check it against the receipt" in w for w in r["warnings"])


def test_the_item_line_keeps_its_name_without_stray_marks():
    from app.receipts import receipt_items
    text = ("DEMO STORE\nAPPAREL\n343134098 Demofel 1 W&Co   [   $6.00   p\nSUBTOTAL   $6.00\n"
            "TAX 0.68\nTOTAL 6.68\n")
    items, _ = receipt_items(text, "6.00", "6.68", "0.68")
    assert [(i["description"], i["line_total"]) for i in items] == [("Demofel 1 W&Co", "6.00")]


def test_an_untaxed_item_is_left_out_of_the_tax_rate_check():
    r = _web_result(UNTAXED_ITEM)
    f = r["fields"]
    assert (f["subtotal"], f["tax"], f["total"]) == ("25.95", "2.25", "28.20")
    assert not any("does not match the 10.25% rate" in w for w in r["warnings"])
    # The worked-out tax is exactly 10.25% of the taxed items, so the total is cross-checked.
    assert not any("could not be cross-checked" in w for w in r["warnings"])
    assert "total" not in r["fields_needing_review"] and "tax" in r["fields_needing_review"]
    assert any("exactly the 10.25% tax rate on the taxed items" in w for w in r["warnings"])


def test_barcode_noise_is_not_a_currency_code():
    assert _web_result(UNTAXED_ITEM)["fields"]["currency"] == "USD"


def test_a_currency_code_in_words_still_counts():
    text = "Maple Supply Ltd\nInvoice No: MS-12\nDate: 2026-03-02\nAll amounts in CAD\nWidgets $40.00\nTotal $40.00\n"
    assert _web_result(text)["fields"]["currency"] == "CAD"
