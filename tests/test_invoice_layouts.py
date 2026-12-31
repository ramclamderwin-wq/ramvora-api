"""Made-up US receipts and invoices (tests/invoice_layouts.py) are read exactly, through the same
path a website upload takes. Plus one small test per reading rule added for them (2026-12-15)."""
from decimal import Decimal

import pytest

from app import main as core
from app.extraction import extract_invoice_fields
from app.web import _web_result
from tests import invoice_layouts as L

FIELDS = ["supplier_name", "invoice_number", "invoice_date", "subtotal", "tax", "discount", "shipping", "tip", "total"]


def _read(pdf: bytes) -> dict:
    text, _ocr, _pages, _kind, info = core._process_file_with_info(pdf, ".pdf", "upload.pdf")
    split = core._find_invoices(info.page_texts, info.failed_pages)
    assert not split.multiple and not split.uncertain, "one document must stay one document"
    return _web_result(text)


def _same(field, got, want) -> bool:
    if want is L.ANY:
        return True
    if want is None:
        return got in (None, "") if field in ("discount", "shipping", "tip") else True
    if field == "supplier_name":
        return bool(got) and want.lower().replace(".", "") in got.lower().replace(".", "")
    if field == "invoice_number":
        return str(got or "").lstrip("#") == want
    if field in ("invoice_date",):
        return got == want
    return got is not None and Decimal(str(got)) == Decimal(want)


def _qty(q) -> str | None:
    return None if q in (None, "") else format(Decimal(str(q)).normalize(), "f")


@pytest.mark.parametrize("seed", [1, 7, 13])
@pytest.mark.parametrize("layout", sorted(L.ALL))
def test_common_us_receipts_and_invoices_read_exactly(layout, seed):
    pdf, key = L.ALL[layout](seed)
    result = _read(pdf)
    fields = result["fields"]
    wrong = [(f, key[f], fields.get(f)) for f in FIELDS if not _same(f, fields.get(f), key[f])]
    assert fields.get("currency") in ("USD", None)
    if key.get("items"):
        got = sorted(((_qty(i.get("quantity")), i.get("line_total")) for i in result["line_items"]), key=str)
        want = sorted(((_qty(q), t) for q, t in key["items"]), key=str)
        if got != want:
            wrong.append(("items", want, got))
    assert not wrong, (layout, seed, wrong)


# --------------------------------------------------------------------------- one test per rule

def test_supermarket_balance_line_is_the_total_and_snap_balance_is_not():
    text = ("FAIRFIELD FRESH MARKET\nSTORE 967\nMILK 1GAL   7.79 F\nSC STORE CARD SAVINGS   1.00-\n"
            "PAPER PLATES   10.15 T\nSUBTOTAL   16.94\nTAX   0.63\n**** BALANCE   17.57\nEBT SNAP   7.79\n"
            "SNAP BALANCE   18.33\nVISA   9.78\nCHANGE   0.00\n10/19/2025 7:53pm 321 14 843 1475")
    f = extract_invoice_fields(text)["fields"]
    assert (f["total"], f["subtotal"], f["tax"], f["invoice_date"]) == ("17.57", "16.94", "0.63", "2025-10-19")


def test_two_tax_rates_on_a_till_receipt_are_added():
    text = ("VALUEMART SUPERCENTER\nST# 4868 OP# 767 TE# 34 TR# 4439\nDOG FOOD   19.22 X\nTP 12 ROLL   9.85 O\n"
            "SUBTOTAL   29.07\nTAX 1   7.000 %   1.35\nTAX 2   2.000 %   0.20\nTOTAL   30.62\nDEBIT TEND   30.62\n"
            "CHANGE DUE   0.00\n# ITEMS SOLD 2\n10/19/25 18:24:32")
    f = extract_invoice_fields(text)["fields"]
    assert (f["tax"], f["total"], f["invoice_date"]) == ("1.55", "30.62", "2025-10-19")


def test_store_name_on_the_first_line_beats_the_branch_line_below_it():
    text = ("BULKWAY WHOLESALE CLUB\nNORTHGATE #361\n2031 WAREHOUSE RD\nMember 935351532923\n"
            "E 1090370   TRASH BAGS   37.29 Y\nSUBTOTAL   37.29\nTAX   3.08\n**** TOTAL   40.37\n"
            "AID: A0000000031010 Seq# 4818\nVisa Resp: APPROVED   40.37\n10/19/2025 15:24")
    assert extract_invoice_fields(text)["fields"]["supplier_name"] == "BULKWAY WHOLESALE CLUB"


def test_a_shop_header_with_a_store_number_still_names_the_shop():
    # The rule above must not stop "SPEEDWAY #47234" style headers from naming the shop.
    text = "SPEEDWAY #47234\nPUMP# 4\nDIESEL 120.00\nTOTAL 120.00\nFLEET CARD 120.00\nAUTH# 1234\n12/01/2025"
    assert extract_invoice_fields(text)["fields"]["supplier_name"] == "SPEEDWAY"


def test_hardware_receipt_number_and_unlabelled_date():
    text = ("OAK STREET HARDWARE\nStore 967 1133 Commerce Dr\nSALE   Receipt # 76496171\n10/19/2025 19:38\n"
            "DUCT TAPE   5.48\nSUBTOTAL   5.48\nSALES TAX 6%   0.33\nTOTAL   $5.81\nDEBIT   5.81\n"
            "RETURN POLICY: 90 DAYS WITH RECEIPT")
    f = extract_invoice_fields(text)["fields"]
    assert (f["invoice_number"], f["invoice_date"], f["total"]) == ("76496171", "2025-10-19", "5.81")


@pytest.mark.parametrize("label", ["MERCHANDISE SUBTOTAL", "Merchandise Total", "Item(s) Subtotal:"])
def test_us_shop_subtotal_labels(label):
    text = f"ACME\nInvoice # 7\nDate: 01/02/2025\n{label}   $100.00\nSales Tax   $8.00\nTotal   $108.00"
    assert extract_invoice_fields(text)["fields"]["subtotal"] == "100.00"


@pytest.mark.parametrize("printed,expected", [("-$242.49", "-242.49"), ("($242.49)", "-242.49"),
                                              ("$-242.49", "-242.49"), ("242.49-", "-242.49"), ("$242.49", "242.49")])
def test_credit_memo_minus_before_the_dollar_sign_is_kept(printed, expected):
    text = f"Coastline Supply\nCREDIT MEMO\nCredit Memo # CM-1\nDate 01/02/2025\nSubtotal {printed}\nTotal Credit {printed}"
    f = extract_invoice_fields(text)["fields"]
    assert (f["subtotal"], f["total"]) == (expected, expected)


def test_a_dash_after_a_label_is_still_a_separator():
    text = "ACME\nInvoice # 5\nDate: 01/02/2025\nWidget - 12.00\nTotal - 12.00"
    assert extract_invoice_fields(text)["fields"]["total"] == "12.00"


def test_online_order_number_date_tax_items_and_shop():
    text = ("Cartwell.com\nFinal Details for Order #747-4912743-5652168\nOrder Placed: March 27, 2025\n"
            "Order Total: $114.50\nItems Ordered   Price\n2 of: AA Batteries, 24 Count   $24.63\n"
            "Sold by: BrightDeals LLC\n3 of: Desk Organizer Tray   $19.10\nSold by: Northwind Goods\n"
            "Item(s) Subtotal:   $106.56\nShipping & Handling:   $0.00\nTotal before tax:   $106.56\n"
            "Estimated tax to be collected:   $7.94\nGrand Total:   $114.50")
    r = _web_result(text)
    f = r["fields"]
    assert (f["supplier_name"], f["invoice_number"], f["invoice_date"], f["subtotal"], f["tax"], f["total"]) == \
        ("Cartwell.com", "747-4912743-5652168", "2025-03-27", "106.56", "7.94", "114.50")
    assert [(i["quantity"], i["unit_price"], i["line_total"]) for i in r["line_items"]] == \
        [("2", "24.63", "49.26"), ("3", "19.10", "57.30")]


def test_order_items_that_do_not_add_up_are_not_guessed():
    text = ("Cartwell.com\nOrder #747-4912743-5652168\nOrder Placed: March 27, 2025\n"
            "2 of: AA Batteries   $24.63\nItem(s) Subtotal:   $99.99\nGrand Total:   $99.99")
    assert _web_result(text)["line_items"] == []


def test_order_date_is_only_a_fallback_when_an_invoice_date_is_printed():
    text = "ACME\nInvoice # 5\nOrder Date: 01/02/2025\nInvoice Date: 02/03/2025\nTotal 5.00"
    assert extract_invoice_fields(text)["fields"]["invoice_date"] == "2025-02-03"


def test_date_printed_under_its_label_in_the_next_row():
    text = ("Pixel Pine Studio\n846 Front St, Ridgeway, WA 72779\nInvoice #003822   $590.97\n"
            "Billed to   Date of issue\nRiverside Property Group   Mar 27, 2025\nTotal   $590.97")
    f = extract_invoice_fields(text)["fields"]
    assert (f["invoice_date"], f["supplier_name"]) == ("2025-03-27", "Pixel Pine Studio")


def test_state_sales_tax_label():
    text = "Riverbend Water & Power\nStatement Date   03/27/2025\nCustomer Charge   $32.00\nState Sales Tax 4%   $1.28\nTOTAL AMOUNT DUE   $33.28"
    assert extract_invoice_fields(text)["fields"]["tax"] == "1.28"


def test_web_addresses_are_still_not_shop_names():
    text = "www.acme-supply.com\nInvoice # 5\nDate: 01/02/2025\nTotal 5.00"
    assert extract_invoice_fields(text)["fields"]["supplier_name"] != "www.acme-supply.com"
