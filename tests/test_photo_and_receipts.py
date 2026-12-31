"""Hard photos and receipts: lenient labels, photo rescue, OCR slip fixes (no external AI)."""
from PIL import Image, ImageDraw

from app.extraction import extract_invoice_fields
from app.photo import best_reading, consistency, flatten_lighting, is_believable


def test_garbled_receipt_labels_are_read_but_flagged():
    text = "KOPI SHOP\nSUBTTL   28. 182\nPB-1 10%   2.818\nTotal SANS   31,000\nCASH   50,000"
    result = extract_invoice_fields(text)
    assert result["fields"]["subtotal"] == "28182.00"
    assert result["fields"]["total"] == "31000.00"
    assert {"subtotal", "total"} <= set(result["fields_needing_review"])
    assert any("unclear label" in w for w in result["warnings"])


def test_item_count_on_total_line_is_not_the_total():
    assert extract_invoice_fields("Shop\nTOTAL (Qty 2.00 60,000")["fields"]["total"] == "60000.00"
    assert extract_invoice_fields("Shop\nTOTAL (2 items) 20,000.00")["fields"]["total"] == "20000.00"
    assert extract_invoice_fields("Shop\nTOTAL ITEMS 3\nTotal: 45.00")["fields"]["total"] == "45.00"


def test_misread_colon_after_label_is_accepted():
    fields = extract_invoice_fields("Acme LLC\nSubtotal: 100.00\nTax? 8.00\nTotal: USD 108.00")["fields"]
    assert fields["tax"] == "8.00"


def test_printed_currency_label_beats_an_ocr_symbol():
    text = "Iberia Olive Oil SL\nCurrency: CAD\nOlive oil 1£   478 pcs 143.41 68,549.98\nTotal: 68,549.98"
    assert extract_invoice_fields(text)["fields"]["currency"] == "CAD"


def test_company_ending_case_is_restored():
    assert extract_invoice_fields("Seller: Iberia Olive Oil sL\nTotal: EUR 5.00")["fields"]["supplier_name"] == "Iberia Olive Oil SL"


def test_consistency_prefers_reconciling_readings():
    good = "Shop\nSubtotal 45,455\nTax 4,545\nTotal 50,000\nCash 50,000\nChange 0"
    bad = "Shop\nTOTAL (2 ten) 20,000\nTotal 2"
    assert is_believable(good)
    assert consistency(good)[0] > consistency(bad)[0]


def test_best_reading_picks_the_self_consistent_version():
    readings = iter([("Shop\nSubtotal 45,455\nTax 4,545\nTotal 50,000", 80.0)])
    image = Image.new("RGB", (200, 100), "white")
    text, version = best_reading(image, "Shop\nBe 45,455", lambda _im: next(readings, ("", 0.0)))
    assert "Total 50,000" in text and version == "even_lighting"


def test_flatten_lighting_removes_a_shadow():
    # Paper fades from dark (shadow, left) to bright (right), as in a phone photo.
    image = Image.new("L", (400, 200))
    image.putdata([70 + (160 * x) // 399 for _y in range(200) for x in range(400)])
    draw = ImageDraw.Draw(image)
    draw.text((20, 90), "Total 50,000", fill=0)
    flat = flatten_lighting(image)
    before = image.getpixel((380, 20)) - image.getpixel((40, 20))
    after = abs(flat.getpixel((380, 20)) - flat.getpixel((40, 20)))
    assert before > 120 and after < before / 2   # paper brightness is much more even
    assert flat.getpixel((40, 20)) - flat.crop((15, 85, 100, 105)).getextrema()[0] > 120  # text still dark


def test_invoice_number_with_confusable_characters_is_flagged_not_changed():
    result = extract_invoice_fields("Acme LLC\nInvoice No: C1-2025-6252\nTotal: USD 5.00")
    assert result["fields"]["invoice_number"] == "C1-2025-6252"
    assert "invoice_number" in result["fields_needing_review"]
    clean = extract_invoice_fields("Acme LLC\nInvoice No: INV-2025-6252\nTotal: USD 5.00")
    assert "invoice_number" not in clean["fields_needing_review"]


def test_invoice_number_after_misread_colon():
    assert extract_invoice_fields("Acme LLC\nInvoice No? F-2025-4147\nTotal: USD 5.00")["fields"]["invoice_number"] == "F-2025-4147"
