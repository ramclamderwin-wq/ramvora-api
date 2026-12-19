"""QA addendum 5 (FATURA sample on b294830): one test per finding. Inputs are written here from the
patterns quoted in the addendum, not copied from FATURA. Each failed on b294830."""
from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.extraction import extract_invoice_fields as extract
from app.layout import Word


def test_underscored_subtotal_and_compound_tax_label():
    f = extract("Acme Corp\nInvoice No: INV-12\nSUB_TOTAL : 725.30 EUR\nTAX:VAT (3.88%): 28.18 EUR\nTOTAL : 753.48 EUR")["fields"]
    assert (f["subtotal"], f["tax"], f["total"]) == ("725.30", "28.18", "753.48")


@pytest.mark.parametrize("read,fixed", [("264,255.00", "264.25"), ("17,200.00", "172.00")])
def test_total_with_a_misplaced_decimal_point_uses_the_consistent_reading(read, fixed):
    sub, tax = {"264.25": ("240.00", "24.25"), "172.00": ("160.00", "12.00")}[fixed]
    r = extract(f"Acme Corp\nInvoice No: INV-1\nSubtotal: {sub}\nTax: {tax}\nTotal: {read}")
    assert r["fields"]["total"] == fixed and "total" in r["fields_needing_review"]
    assert any("misread decimal point" in w for w in r["warnings"])


def test_discount_with_a_lost_decimal_point():
    r = extract("Acme Corp\nInvoice No: INV-3\nSubtotal: 100.00\nDiscount: 148\nTax: 10.00\nTotal: 95.20")
    assert r["fields"]["discount"] == "14.80" and "discount" in r["fields_needing_review"]


def test_a_near_miss_is_flagged_never_rewritten():
    r = extract("Acme Corp\nInvoice No: INV-4\nSubtotal: 900.00\nTax: 37.51\nTotal: 997.51")
    assert r["fields"]["total"] == "997.51" and "total" in r["fields_needing_review"]
    r = extract("Acme Corp\nInvoice No: INV-5\nSubtotal: 1000.00\nFreight: 100.00\nTotal: 1150.00")
    assert r["fields"]["total"] == "1150.00"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "a5.db"))
    import app.main as main
    from app.security import create_api_key
    monkeypatch.setattr(main, "_require_tesseract", lambda: None)
    with TestClient(main.app) as c:
        key, _ = create_api_key("a5", 50)
        yield main, c, {"Authorization": f"Bearer {key}"}


def _words(lines, low=()):
    out = []
    for i, line in enumerate(lines):
        x = 10
        for t in line.split():
            out.append(Word(t, x, 10 + 40 * i, x + 12 * len(t), 30 + 40 * i, (1, i), 40.0 if t in low else 95.0))
            x += 12 * len(t) + 12
    return out


def test_values_read_with_low_ocr_confidence_are_flagged_per_field(api, monkeypatch):
    main, client, headers = api
    lines = ["Acme Supplies LLC", "Invoice No: INV-7781", "Date: 2026-03-15", "Subtotal: USD 100.00",
             "Tax: USD 8.25", "Total: USD 108.25"]
    buf = io.BytesIO(); Image.new("L", (600, 400), 255).save(buf, "PNG")
    monkeypatch.setattr(main, "words_from_image", lambda image, **k: _words(lines, low={"INV-7781"}))
    body = client.post("/v1/extract-file", headers=headers, files={"file": ("a.png", buf.getvalue(), "image/png")}).json()
    assert body["fields"]["invoice_number"] == "INV-7781"
    assert "invoice_number" in body["fields_needing_review"] and body["review_required"] is True
    assert "supplier_name" not in body["fields_needing_review"]
    assert any("hard to read" in w for w in body["warnings"])


def test_a_city_line_with_a_country_code_is_never_the_supplier():
    text = "Markville, AK 58294 US\nNorthgate Trading Inc\n12 Harbor Way\nInvoice No: INV-9\nTotal: USD 10.00"
    assert extract(text)["fields"]["supplier_name"] == "Northgate Trading Inc"


@pytest.mark.parametrize("line", ["INVOICE number INV/72-06/714", "Invoice number INVS2471762", "Invoice No. INVI62-40/219"])
def test_supplier_is_never_left_over_invoice_number_text(line):
    """QA addendum 6: removing the word INVOICE left 'number INV/72-06/714' as the supplier."""
    text = f"{line}\nNorthgate Trading Inc\n12 Harbor Way\nTotal: USD 10.00"
    assert extract(text)["fields"]["supplier_name"] == "Northgate Trading Inc"
    assert not (extract(f"{line}\nTotal: USD 10.00")["fields"]["supplier_name"] or "").lower().startswith("number")


def test_fatura_style_total_with_currency_symbol_read_as_a_digit():
    """QA addendum 6, Template11_Instance0: OCR read 'TOTAL : 264.25 $' as '264.255' (-> 264255.00).
    FATURA's own amounts don't add up exactly (266.80 - 12.33 + 10.26 = 264.73), so a decimal
    reading within 2% of the implied total is used, flagged and explained."""
    text = ("Acme Ltd\nInvoice No: INV-11\nDISCOUNT(4.62%): (-) 12.33\nSUB_TOTAL : 266.80 $\n"
            "TAX:VAT (3.85%): 10.26 $\nTOTAL : 264.255")
    r = extract(text)
    assert r["fields"]["total"] == "264.25" and "total" in r["fields_needing_review"]
    assert any("misread decimal point" in w for w in r["warnings"])


@pytest.mark.parametrize("text,field", [
    ("Acme Ltd\nInvoice No: INV-14\nWidget 2 85.00 170.00\nDISCOUNT(3.36%): () 5.73\nTOTAL: 17200 $", "total"),
    ("Acme Ltd\nInvoice No: INV-22\nDISCOUNT(2.56%):() 148\nTAX.VAT (3.70%): 21.38 EUR\nTOTAL: 571.99 EUR", "discount"),
])
def test_amount_printed_without_decimals_is_flagged(text, field):
    r = extract(text)
    assert field in r["fields_needing_review"] and any("without a decimal point" in w for w in r["warnings"])


def test_whole_number_amounts_on_a_whole_number_invoice_are_not_flagged():
    r = extract("Acme Ltd\nInvoice No: INV-30\nSubtotal: 100\nTax: 8\nTotal: 108 USD")
    assert not any("without a decimal point" in w for w in r["warnings"])


def test_lost_decimal_point_flagged_with_one_other_decimal_amount():
    """QA addendum 7, Template21_Instance50: 'TOTAL : 463.77 USD' OCR'd as 'TOTAL #46377 USD'; the
    only other amount with decimals is the tax."""
    r = extract("Acme Ltd\nInvoice No: INV-21\nTOTAL #46377 USD\nTAX:VAT (5.80%): 26.14 USD")
    assert "total" in r["fields_needing_review"] and any("without a decimal point" in w for w in r["warnings"])


@pytest.mark.parametrize("junk", ["Property range", "ID 5898-554", "EN Y", "BILL_TO", "YA 4 ¡PJ", "¿AS", "COMMERCIAL INV"])
def test_non_name_supplier_text_is_returned_as_empty(junk):
    """QA addendum 7: values like 'Property range' or 'ID 5898-554' were returned as the supplier."""
    r = extract(f"{junk}\nInvoice No: INV-50\nTotal: USD 10.00")
    assert r["fields"]["supplier_name"] is None and "supplier_name" in r["fields_needing_review"]


@pytest.mark.parametrize("name", ["Buchanan and Sons", "Foster, Wells and Martin", "Global Trade 01", "Wolds Workshop Supplies ple"])
def test_real_names_without_a_company_ending_still_count(name):
    assert extract(f"{name}\nInvoice No: INV-51\nTotal: USD 10.00")["fields"]["supplier_name"] == name


@pytest.mark.parametrize("name", ["king, Richards and Roy", "Duran, Morgan andl Lopez"])
def test_firm_names_with_one_ocr_garbled_word_are_kept(name):
    """QA addendum 8 (N4): these two real names were blanked by the junk filter."""
    assert extract(f"{name}\nInvoice No: INV-52\nTotal: USD 10.00")["fields"]["supplier_name"] == name
