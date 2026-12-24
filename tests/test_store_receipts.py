"""Shop and restaurant receipts scanned into one PDF (owner report 2026-12-14).

All receipts here are made up. The owner's real receipts stay on their machine; these copy the
problems seen on them: the tip taken as the total, a stray margin mark before "Total Due", a
faint "9.7" total, a subtotal read as "$44,959", the chain's name only in the footer, a
"06-Dec-2026" date, and receipts with no invoice number kept together as one document.
"""
from app import main
from app.bundles import split_pages
from app.main import extract_invoice_fields


def fields(text):
    return extract_invoice_fields(text)["fields"]


RESTAURANT = """Palm Taqueria
12 Harbor Road, Springfield, FL 33000
12/04/2026 7:35 PM   Ref#: 50011
Cashier: Sam
Tacos   $30.00
Drinks   $10.00
4 SubTotal   $40.00
m@ 'otal Tax   $2.80
CARDHOLDER/VISA   Auth: 111111
CONTACTLESS   Acc# 0000
A Tip Amount By VISA(0000)   $8.00
7 Total Due   $50.80
Paid On VISA (0000)   $50.80
Thank You For Visiting Us!
"""


def test_tip_is_never_the_total_and_total_due_wins():
    f = fields(RESTAURANT)
    assert f["total"] == "50.80"
    assert f["subtotal"] == "40.00"
    assert f["tax"] == "2.80"
    assert f["invoice_date"] == "2026-12-04"


FAINT = """Burger Corner #120
TEL 555-0100
Thank You Valued Customer
KS# 2   12/09/2026 07:48 A
1 Breakfast Meal   5.00
Subtotal   6 1
Tax   0.40
Take-Out Total   6.5
Cashless   6.5
CONTACTLESS
AUTHORIZATION CODE - 222222
AID: A0000000980840
TRANSACTION AMOUNT   6.5
"""


def test_faint_total_printed_twice_is_used_and_flagged():
    r = extract_invoice_fields(FAINT)
    assert r["fields"]["total"] == "6.50"
    assert r["fields"]["invoice_date"] == "2026-12-09"
    assert "total" in r["fields_needing_review"]


BAR = """Harbor Bar & Grill
1 Ocean Avenue, Springfield, FL 33000
Server: AL
Check #49   Table
Ordered:   12/5/26 8:09 PM
4 Drinks   $20.00
1 Plate   $24.95
Subtata |   $44,959
Tax   $3.15
Tota]   $48.10.
If you use a credit card, we charge a 3% surcharge.
"""


def test_impossible_subtotal_is_left_empty_not_shown():
    r = extract_invoice_fields(BAR)
    assert r["fields"]["total"] == "48.10"
    assert r["fields"]["subtotal"] is None
    assert "subtotal" in r["fields_needing_review"]
    assert r["fields"]["invoice_date"] == "2026-12-05"


LIQUOR = """SEASIDE SPIRITS
1 Pier Street, Springfield FL 33000
Cashier: Employee
06-Dec-2026 6:51:38P
Transaction 144063
2 Bottle   $85.98
Subtotal   ey
$99.00 | Method: CONTACTLESS
VISA CARDHOLDER
Auth ID: 80769D
A SALE   $99.00
"""


def test_day_month_year_date_and_payment_total():
    f = fields(LIQUOR)
    assert f["invoice_date"] == "2026-12-06"
    assert f["total"] == "99.00"


PHARMACY = """#06416 960 2 POWER
12/04/2026 7:49 PM
MNY RE AS
CANDY   4.00
SNACK   6.00
SUBTOTAL   10.00
SALES TAX A=7.0%   0.70
TOTAL   10.70
DEBIT CARD   10.70
AUTH CODE   933074
PIN Verified
US DEBIT
THANK YOU FOR SHOPPING AT WALGREENS
"""


def test_chain_name_from_the_footer():
    f = fields(PHARMACY)
    assert f["supplier_name"] == "Walgreens"
    assert f["total"] == "10.70"
    assert f["tax"] == "0.70"


LONG = """Give us feedback @ survey.walmart.com
Walmart
WM Supercenter
4 ITEMS SOLD 4
BREAD   2.00
MILK   3.00
]   SUBTOTAL   168.28
a   TAX! 10.250 %.   4.52
]   otal,   172-80
di   CHANGE DUE   0.00
"""


def test_total_with_misread_decimal_point_matches_subtotal_plus_tax():
    f = fields(LONG)
    assert f["total"] == "172.80"
    assert f["subtotal"] == "168.28"
    assert f["supplier_name"] == "Walmart"


DINER_BILL = """Sunrise Diner
1 Main Street, Springfield, FL 33000
Server: Pat
Check #29   Table 25
Guest Count: 2
Ordered: 12/5/26 9:30 AM
2 Coffee   $6.00
1 Eggs   $12.00
Subtotal   $18.00
Tax   $1.26
Total   $19.26
Suggested Tip:
22%: (Tip $3.96 Total $23.22)
"""
DINER_SLIP = DINER_BILL.replace("Server: Pat", "Server: Pat\nCard Reader BBPOS\nTransaction Type Sale") + \
    "Amount   $19.26\nUS DEBIT\nApproval Code 123456\n"


def test_receipts_from_different_shops_are_one_document_each():
    pages = [RESTAURANT, PHARMACY, BAR, LONG]
    split = split_pages(pages, extract_invoice_fields)
    assert not split.uncertain
    assert split.ranges == [(1, 1), (2, 2), (3, 3), (4, 4)]


def test_suggested_tip_table_is_not_the_total():
    assert fields(DINER_BILL)["total"] == "19.26"


def test_same_purchase_scanned_twice_is_kept_but_flagged():
    pages = [PHARMACY, DINER_BILL, DINER_SLIP]
    split = main._find_invoices(pages)
    assert split.ranges == [(1, 1), (2, 2), (3, 3)]
    result, unbilled = main._bundle_result(split, pages, "\n".join(pages), extract_invoice_fields, True,
                                           main._OcrInfo())
    entries = result["invoices"]
    assert len(entries) == 3 and unbilled == 0
    assert "possible_duplicate_of_page" not in entries[1]
    assert entries[2]["possible_duplicate_of_page"] == 2
    assert entries[2]["review_required"] is True
    assert any("same purchase as page 2" in w for w in entries[2]["warnings"])


def test_different_totals_from_the_same_shop_are_not_flagged():
    other = DINER_BILL.replace("$19.26", "$25.00")
    pages = [DINER_BILL, other]
    split = main._find_invoices(pages)
    result, _ = main._bundle_result(split, pages, "\n".join(pages), extract_invoice_fields, True, main._OcrInfo())
    assert all("possible_duplicate_of_page" not in e for e in result["invoices"])


def test_duplicate_found_when_one_page_lost_the_shop_name():
    unnamed = DINER_BILL.replace("Sunrise Diner\n", "")
    pages = [unnamed, DINER_SLIP]
    split = main._find_invoices(pages)
    assert split.ranges == [(1, 1), (2, 2)]
    result, _ = main._bundle_result(split, pages, "\n".join(pages), extract_invoice_fields, True, main._OcrInfo())
    assert result["invoices"][1].get("possible_duplicate_of_page") == 1


def test_tip_is_its_own_field_and_the_receipt_adds_up():
    r = extract_invoice_fields(RESTAURANT)
    assert r["fields"]["tip"] == "8.00"
    assert not any("does not equal" in w for w in r["warnings"])
    assert not any("unclear 'Total' line" in w for w in r["warnings"])
    assert not {"subtotal", "tax", "total"} & set(r["fields_needing_review"])


def test_results_without_a_tip_keep_their_exact_fields():
    assert "tip" not in fields(PHARMACY)
    assert "tip" not in fields(DINER_BILL)     # the suggested-tip table is not a tip


def test_receipt_on_the_website_has_no_table_header_note():
    from app.web import _web_result
    r = _web_result(RESTAURANT)
    assert not any("table header" in i["message"] for i in r["line_item_issues"])


def test_tip_column_in_csv_only_when_a_receipt_has_one():
    from app import invoice_store
    doc = lambda f: {"filename": "r.pdf", "result": {"fields": f}}
    with_tip = invoice_store.export_csv([doc({"total": "50.80", "tip": "8.00"})])
    without = invoice_store.export_csv([doc({"total": "10.70"})])
    assert with_tip.splitlines()[0].endswith(",tip") and with_tip.splitlines()[1].endswith(",8.00")
    assert "tip" not in without.splitlines()[0]


def test_app_shows_tip_and_counts_it_in_other_charges():
    html = open("app/static/app.html").read()
    assert '["tip", "Tip"]' in html
    assert 'amt("insurance") + amt("fees") + amt("tip")' in html


def test_a_receipt_number_line_is_not_taken_as_the_shop_name():
    # Live check 2026-12-15: a made-up receipt with "Receipt #1001" under the shop name came out as
    # shop "Receipt". Lines made only of label words are not the shop's name.
    from app.receipts import _supplier
    for label in ("Receipt #1001", "Sales Receipt # 22", "Invoice No #5", "Transaction #88231", "Cashier #12"):
        lines = ["Sunny Corner Cafe", "123 Example St", label, "Coffee 4.50", "Total 4.82"]
        assert _supplier(lines, "Sunny Corner Cafe")[0] == "Sunny Corner Cafe", label
    # A real store header with a store number still wins (chains such as "SHELL #675").
    assert _supplier(["SHELL #675", "Receipt #1001"], None) == ("SHELL", "header")


def test_a_receipt_that_starts_with_its_shop_address_is_its_own_receipt():
    # Owner's 11-receipt scan on the live server (2026-12-15): the slower server missed the total
    # on one receipt and the shop name on the next, and the two were joined as one. A receipt
    # page that opens with the shop's address or phone is a new receipt. Made-up receipts.
    first = ("Big Box Supercenter\nStore 1234\nGroceries\nMILK 3.49\nBREAD 2.99\nCOFFEE 8.99\n"
             "SUBTOTAL 15.47\nVISA TEND 15.47\nCHANGE DUE 0.00\nThank you for shopping\n")
    second = ("Circus Lounge\n100 Example Avenue\nSpringfield, FL 33000\n(555) 010-0199\nServer: Ann\n"
              "Table 4   Guest count: 2\n12/05/2026 9:10 PM\nWings 12.00\nSoda 3.00\nSubtotal 15.00\n"
              "Tax 1.05\nTotal 16.05\nVISA CARDHOLDER\nTip:\nThank you for visiting\n")
    unnamed_second = "\n".join(ln for ln in second.splitlines() if ln != "Circus Lounge")
    assert split_pages([first, unnamed_second], extract_invoice_fields).ranges == [(1, 1), (2, 2)]


def test_a_long_receipt_on_two_pages_stays_one_receipt():
    top = ("Big Box Supercenter\n100 Example Road\nSpringfield, FL 33000\n(555) 010-0100\n"
           "12/05/2026 10:00 AM\nMILK 3.49\nBREAD 2.99\nEGGS 4.29\nAPPLES 5.10\nRICE 6.00\n")
    rest = ("BEANS 1.99\nSOAP 4.50\nSUBTOTAL 28.36\nTAX 1.20\nTOTAL 29.56\nVISA TEND 29.56\n"
            "CHANGE DUE 0.00\nApproval code 00123\nThank you for shopping\n")
    assert split_pages([top, rest], extract_invoice_fields).ranges == [(1, 2)]


def test_scanned_pages_get_enough_reading_time_on_the_live_server():
    # Owner's 11-receipt scan (2026-12-15): on the slower live server 20 s per extra page left no
    # time for the careful second reading, so totals were missed ($172.80 blank, $18.02 as 0.00).
    # Checked by running the file at live speed: 35 s per page reads them all.
    import os
    for name in ("OCR_SECONDS_PER_EXTRA_PAGE", "OCR_MAX_REQUEST_BUDGET_SECONDS"):
        assert name not in os.environ
    assert main.OCR_SECONDS_PER_EXTRA_PAGE >= 35
    assert main.OCR_REQUEST_BUDGET_SECONDS + 10 * main.OCR_SECONDS_PER_EXTRA_PAGE <= main.OCR_MAX_REQUEST_BUDGET_SECONDS


# Owner report 2026-12-15: receipts showed no item lines. Till receipts have no table header, so
# their own item lines are read: name, optional quantity, price, checked against the subtotal.
_DINER = ("Corner Diner\n100 Example Ave\nSpringfield, FL 33000\nServer: Ann   Check #12\nTable 4   Guest count: 2\n"
          "12/05/2026 9:30 AM\n2 Coffee   $6.56\n1 Veggie Bowl\n$14.99\n2x margarita   $24.72\n"
          "2 x shot   514.42\nSubtotal   $60.69\nTax   $4.25\nTotal   $64.94\nVISA CARDHOLDER\nThank you for visiting\n")


def test_receipt_item_lines_are_read_and_add_up():
    from app.web import _web_result
    r = _web_result(_DINER)
    items = [(i["quantity"], i["description"], i["unit_price"], i["line_total"]) for i in r["line_items"]]
    assert items == [("2", "Coffee", "3.28", "6.56"), ("1", "Veggie Bowl", "14.99", "14.99"),
                     ("2", "margarita", "12.36", "24.72"), ("2", "shot", "7.21", "14.42")]
    assert r["line_items_total"] == "60.69"
    # "$14.42" read as "514.42" is corrected only because that makes the items add up, and said so.
    assert any("514.42" in i["message"] for i in r["line_item_issues"])


def test_receipt_items_that_do_not_add_up_are_marked_for_checking():
    from app.web import _web_result
    r = _web_result(_DINER.replace("$14.99", "$19.99").replace("514.42", "$14.42"))
    assert len(r["line_items"]) == 4 and all(i["fields_needing_review"] == ["line_total"] for i in r["line_items"])
    assert "line_items" in r["fields_needing_review"]
    assert "add up to 65.69 but the subtotal is 60.69" in r["line_item_issues"][0]["message"]


def test_receipt_with_only_scraps_readable_shows_no_items():
    from app.web import _web_result
    faded = _DINER.replace("2 Coffee   $6.56\n1 Veggie Bowl\n$14.99\n2x margarita   $24.72\n", "")
    faded = faded.replace("2 x shot   514.42\n", "a RY asp Nk 4.99\n")
    r = _web_result(faded)
    assert r["line_items"] == [] and r["line_item_issues"] == []


def test_walmart_style_items_drop_barcodes_and_tax_letters():
    from app.receipts import receipt_items
    text = ("Big Box Supercenter\nSpringfield, FL 33000\nGV MILK 078742351870 F   3.49 N\n"
            "BREAD 007225003712 F   2.99 N\nSUBTOTAL   6.48\nTAX1 7.000 %   0.45\nTOTAL   6.93\nDEBIT TEND   6.93\n")
    items, issues = receipt_items(text, "6.48", "6.93", "0.45")
    assert [(i["description"], i["line_total"]) for i in items] == [("GV MILK", "3.49"), ("BREAD", "2.99")]
    assert issues == [] and all(i["fields_needing_review"] == [] for i in items)


def test_csv_adds_a_fees_column_only_when_a_receipt_has_fees():
    from app import invoice_store
    doc = lambda f: {"filename": "r.pdf", "result": {"fields": f}}
    with_fee = invoice_store.export_csv([doc({"total": "15.65", "fees": "0.10"})])
    without = invoice_store.export_csv([doc({"total": "10.70"})])
    assert with_fee.splitlines()[0].endswith(",fees") and with_fee.splitlines()[1].endswith(",0.10")
    assert "fees" not in without.splitlines()[0]
