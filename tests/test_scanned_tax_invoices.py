"""Scanned "Tax Invoice" pages made with QuickBooks-style programs (owner report 2026-12-11:
"its reading them [in]correct and these are clear").

A 22-page scan of a workshop's invoices came out as 2 results with the wrong supplier, a word as the
invoice number and no dates. Each page has the date and invoice number in a small ruled box at
the top right, a Bill To box, "Make all checks payable to <business>", amounts marked "T" (taxable)
and no "Qty / Description" table header. Everything below is invented; it keeps the layout and the
OCR noise seen on those pages. Each test failed before the change.
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from PIL import Image, ImageDraw, ImageFont

from app import header_box, layout
from app.bundles import split_pages
from app.commercial_invoice import extract_commercial_invoice, extract_line_items
from app.extraction import extract_invoice_fields


def fields(text):
    return extract_invoice_fields(text)["fields"]


def page_text(number="7012", day="11/10/2026", customer="Harbor View Bakery", total="157.50"):
    """The OCR text of one page, as read after the boxed header is rescued."""
    return f"""Invoice No: {number}
Invoice Date: {day}
Tax Invoice
Bill To
Tel: 555-0142 Tin# 000123456
{customer}
Coastal Road, Seaside Village
Description Amount
Labour to replace brake pads 2 50.00 100.00T
Brake pads 1 40.00 40.00T
Subtotal 140.00
GST (12.5%) 17.50
Total $157.50
Make all checks payable to Riverbend Repair Shop. Thank you for your business!
""".replace("157.50", total)


# ----------------------------------------------------------------- who sent it, and the invoice number

def test_the_seller_comes_from_make_checks_payable_to():
    f = fields(page_text())
    assert f["supplier_name"] == "Riverbend Repair Shop"


@pytest.mark.parametrize("line,want", [
    ("Make all checks payable to Acme Inc. Thank you", "Acme Inc."),
    ("Please make cheques payable to J. R. Ramos Ltd. Thanks", "J. R. Ramos Ltd."),
    ("Make checks payable to Blue Hole Trading Ltd.", "Blue Hole Trading Ltd."),
])
def test_payable_to_keeps_company_endings(line, want):
    f = fields("Invoice No: 55\nDate: 01/02/2026\nTotal 10.00\n" + line)
    assert f["supplier_name"] == want


def test_a_factoring_company_on_the_payable_to_line_is_not_the_seller():
    f = fields("Northgate Hauling LLC\nInvoice No: 55\nDate: 01/02/2026\nTotal 10.00\n"
                               "Make checks payable to Summit Capital Funding")
    assert f["supplier_name"] != "Summit Capital Funding"


def test_an_invoice_number_must_contain_a_digit():
    # "Invoice # Riverbend" was taken as the number before; a word is never an invoice number.
    f = fields("Tax Invoice\nInvoice # Riverbend\nTotal 10.00")
    assert f["invoice_number"] is None


def test_the_rescued_header_gives_the_number_and_date():
    f = fields(page_text())
    assert f["invoice_number"] == "7012" and f["invoice_date"] == "2026-11-10"


# ----------------------------------------------------------------- line items without a table header

def test_amounts_marked_t_are_line_items_when_they_add_up_to_the_subtotal():
    out = extract_commercial_invoice(page_text())
    items = out["line_items"]
    assert [(i["description"], i["line_total"]) for i in items] == [
        ("Labour to replace brake pads", "100.00"), ("Brake pads", "40.00")]


def test_headerless_rows_that_do_not_add_up_are_dropped():
    text = "Labour 2 50.00 100.00T\nParts 1 40.00 40.00T\nSubtotal 999.00\nTotal 999.00"
    items, _ = extract_line_items(text, expected_total=Decimal("999.00"))
    assert items == []
    items, _ = extract_line_items(text.replace("999.00", "140.00"), expected_total=Decimal("140.00"))
    assert [i["line_total"] for i in items] == ["100.00", "40.00"]


def test_a_tax_mark_read_as_1_is_still_understood():
    text = "Oil change 1 45.00 45.00T\nFilter 1 12.00 12.001\nSubtotal 57.00"
    items, _ = extract_line_items(text, expected_total=Decimal("57.00"))
    assert [i["line_total"] for i in items] == ["45.00", "12.00"]


def test_a_tax_mark_read_as_7_is_still_understood():
    # Owner report 2026-12-12 (page 13 of the workshop scan): "117.32T" was read as "117.327",
    # the lines no longer added up and none were shown.
    text = "2 | Engine oil   ea   58.66   117.327\n1 | Grease   ea   5.00   5.00T\nGST   12.50%   15.29\nTotal   $137.61"
    out = extract_commercial_invoice(text)
    assert [(i["quantity"], i["unit_price"], i["line_total"]) for i in out["line_items"]] == [
        ("2", "58.66", "117.32"), ("1", "5.00", "5.00")]


def test_a_three_decimal_amount_is_left_alone_without_tax_marks():
    # Only documents that mark taxable amounts with "T" have a trailing 7 treated as a misread T.
    from app.commercial_invoice import _strip_tax_marks
    assert _strip_tax_marks("Item   2   1.250   2.507") == "Item   2   1.250   2.507"


GARBLED = """Bill To
Harbor View Bakery
i TOO ICI CI
Service van, replace wiper blades and check lights | hr   120.00   120.00T
3 | Fuse   ea   yyy)   4,50T
1 | Wiper blade   ea   18.25   18.25T
GST   12.50%   17.84
Total   $160.59"""


def test_a_row_whose_price_was_misread_is_kept_and_flagged():
    # Owner report 2026-12-12: "nothing shows on the line items". The scan lost the table header
    # ("i TOO ICI CI") and read one unit price as "yyy)", so that row was dropped, the lines no
    # longer added up to the total and every line was thrown away.
    out = extract_commercial_invoice(GARBLED)
    rows = [(i["quantity"], i["unit_of_measure"], i["unit_price"], i["line_total"]) for i in out["line_items"]]
    assert rows == [("1", "hr", "120.00", "120.00"), ("3", "ea", "1.50", "4.50"), ("1", "ea", "18.25", "18.25")]
    fuse = out["line_items"][1]
    assert fuse["description"] == "Fuse" and fuse["fields_needing_review"] == ["unit_price"]
    assert any("could not be read" in i["message"] for i in out["issues"])


def test_a_misread_price_does_not_make_lines_that_do_not_add_up():
    # The total still has to match: otherwise nothing is guessed, as before.
    out = extract_commercial_invoice(GARBLED.replace("$160.59", "$999.00"))
    assert out["line_items"] == []


@pytest.mark.parametrize("line", [
    "2 | Brake service   hr   labour   80.00",       # a word, not a misread price
    "Fuse   ea   yyy)   4,50",                      # no quantity first
    "3 | Fuse   yyy)   4,50",                       # no unit of measure
])
def test_only_the_exact_misread_price_shape_is_rescued(line):
    from app.commercial_invoice import _garbled_price_row
    assert _garbled_price_row(line.split(), None) is None


def test_a_village_line_is_an_address_not_a_name():
    f = fields("Coastal Road, Seaside Village\nInvoice No: 12\nDate: 01/02/2026\nTotal 5.00")
    assert f["supplier_name"] != "Coastal Road, Seaside Village"


def _words(rows):
    """Words laid out as rows (y) of (x, text) - like OCR output."""
    out = []
    for y, items in rows:
        for x, text in items:
            out.append(layout.Word(text, x, y, x + 12 * len(text), y + 30))
    return out


def test_the_bill_to_block_stops_at_the_first_table_row():
    words = _words([(100, [(80, "Bill"), (130, "To")]), (140, [(80, "Harbor"), (170, "View"), (240, "Bakery")]),
                    (180, [(80, "Labour"), (170, "brake"), (240, "pads"), (900, "100.00"), (1100, "100.00")]),
                    (220, [(80, "Total"), (1100, "100.00")])])
    blocks = layout.party_blocks(layout.group_lines(words))
    assert blocks and all("pads" not in " ".join(values) for _, values in blocks)
    assert any("Harbor View Bakery" in " ".join(values) for _, values in blocks)


# ----------------------------------------------------------------- many invoices in one scan

def test_a_stack_of_scanned_invoices_splits_one_per_page():
    pages = [page_text(str(7012 - i), f"11/{10 - i:02d}/2026", total=f"{150 + i}.00") for i in range(6)]
    found = split_pages(pages, extract_invoice_fields, keep_whole_when_unsure=False)
    assert found.ranges == [(i, i) for i in range(1, 7)] and not found.flag_pages
    assert split_pages(pages, extract_invoice_fields).ranges == [(i, i) for i in range(1, 7)]


# ----------------------------------------------------------------- the boxed header on the image

def _font(size):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    pytest.skip("no TrueType font on this machine")


def boxed_page(number="7012", day="11/10/2026"):
    """A white page with a big title and a ruled Date | Invoice # box at the top right."""
    img = Image.new("L", (1700, 2200), 255)
    d = ImageDraw.Draw(img)
    d.text((80, 90), "Riverbend Repair Shop", font=_font(44), fill=0)
    d.text((1150, 70), "Tax Invoice", font=_font(64), fill=0)
    x0, y0, w, hgt = 1100, 190, 500, 70
    for row in range(3):
        d.rectangle([x0, y0 + row * hgt, x0 + w, y0 + (row + 1) * hgt], outline=0, width=4)
    d.line([x0 + w // 2, y0, x0 + w // 2, y0 + 2 * hgt], fill=0, width=4)
    d.text((x0 + 70, y0 + 18), "Date", font=_font(34), fill=0)
    d.text((x0 + w // 2 + 40, y0 + 18), "Invoice #", font=_font(34), fill=0)
    d.text((x0 + 30, y0 + hgt + 18), day, font=_font(34), fill=0)
    d.text((x0 + w // 2 + 80, y0 + hgt + 18), number, font=_font(34), fill=0)
    d.rectangle([80, 400, 800, 600], outline=0, width=4)
    d.text((100, 420), "Bill To", font=_font(32), fill=0)
    d.text((100, 480), "Harbor View Bakery", font=_font(32), fill=0)
    return img


def test_header_values_are_parsed_from_the_box_text():
    assert header_box.parse_values("11/10/2026 7012") == header_box.HeaderBox("7012", "11/10/2026")
    assert header_box.parse_values("| 1/9/2026 | 6453 |") == header_box.HeaderBox("6453", "1/9/2026")
    assert header_box.parse_values("nothing here") == header_box.HeaderBox(None, None)


def test_box_lines_are_lightened_and_text_is_kept():
    img = boxed_page()
    out = header_box.unrule(img)
    # A long box line is gone (now light), the text inside the box is still dark.
    assert out.getpixel((1350, 191)) > 200
    assert out.crop((1130, 270, 1300, 320)).getextrema()[0] < 80


def test_the_number_and_date_are_read_from_the_ruled_box():
    pytest.importorskip("pytesseract")
    got = header_box.read(boxed_page(), timeout=20)
    assert got is not None and got.number == "7012" and got.date == "11/10/2026"
    assert header_box.as_lines(got) == "Invoice No: 7012\nInvoice Date: 11/10/2026"


def test_the_rescue_can_be_switched_off(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "HEADER_BOX_RESCUE", False)
    called = []
    monkeypatch.setattr(header_box, "read", lambda *a, **k: called.append(1))
    assert main._header_box_rescue(boxed_page(), "Tax Invoice\nTotal 10.00") == "Tax Invoice\nTotal 10.00"
    assert called == []


def test_the_rescue_is_skipped_when_the_page_already_has_a_number_and_date(monkeypatch):
    from app import main
    called = []
    monkeypatch.setattr(header_box, "read", lambda *a, **k: called.append(1))
    text = "Invoice No: 55\nDate: 01/02/2026\nTotal 10.00"
    assert main._header_box_rescue(boxed_page(), text) == text and called == []


def test_the_rescue_adds_only_the_missing_lines(monkeypatch):
    from app import main
    monkeypatch.setattr(header_box, "read", lambda *a, **k: header_box.HeaderBox("7012", "11/10/2026"))
    out = main._header_box_rescue(boxed_page(), "Tax Invoice\nTotal 10.00")
    assert out.startswith("Invoice No: 7012\nInvoice Date: 11/10/2026") and out.endswith("Total 10.00")
