"""Phone scans of fuel-stop receipts, several per PDF (owner request 2026-12-03, free improvements only).

Built from an 11-page CamScanner file of truck-stop receipts. The texts below are invented, but
keep the OCR noise seen on those pages (misread letters, a total read with one decimal, the
buyer's company name printed at the bottom, a per-gallon fuel-tax note). Each test failed
before the change: the supplier came out as the buyer or the card network, the total as the
misread line, "per gallon" tax as the tax, receipts without a readable number were merged
into one document, more than 5 scanned pages were refused, and one slow page failed the file.
"""
from __future__ import annotations

import io

from app.bundles import split_pages
from app.extraction import extract_invoice_fields
from tests.test_qa_addendum9 import api, used  # noqa: F401 (fixture)

FUEL_STOP = """a   +
Northway Travel Stop #595
9240 County Farm Road
Gulfport, MS 39503
| 04/01/2026 Tkt #2001391
Tvpe: SALE   (ORIGINAL)
aty Name   Price   Total
DIESEL   275.04
Pump:   17
Gallons:   51.038
Price / Gal:   5.389
DEF   12.55
Subtotal   287.59
Sales fax   0.00
| Total   287.5
Recel ved:
TCH Fleet   287.59
axxkrxkix/514 = SWIPED
Auth No: 316976
TNVOTCE# 39056
Signature:
VehicleID   993
TruckingCompanyName   ACME HAULING
"""

TAX_NOTE = """Westway Express Hills #0292
19210 North Highway 93
White Hills AZ 86445
Mon Apr 06, 2026
Register #41
Qty Name   Price   Total
1 Diesel #2   536.39
1 DEF   36.32
Sale Total   572.71
Received
TCH Fleet   572.71
Auth. Code: 313928
Invoice NO. 84657
Swiped Inside
TruckingCompanyName: ACME HAULING
HAVE $0.26 FUEL TAX PER GALLON
Please come again!
"""

NO_NUMBER = """SHELL
2210 Desert Road
Kingman AZ 86401
Mon Apr 06, 2026
Pump 4   Diesel
Gallons 61.200
Price/Gal 5.199
Fuel Sale   318.18
Total   318.18
Card: Fleet   APPROVED
Auth 551200
"""

HANDWRITTEN = """~ ae ri
we ln ~~
"""


def fields(text):
    return extract_invoice_fields(text)


def test_supplier_is_the_shop_not_the_buyer_or_the_card():
    f = fields(FUEL_STOP)["fields"]
    assert f["supplier_name"] and "northway" in f["supplier_name"].lower()
    assert "acme" not in (f["supplier_name"] or "").lower()
    assert "tch" not in (f["supplier_name"] or "").lower()


def test_misread_invoice_label_still_finds_the_number_and_date():
    f = fields(FUEL_STOP)["fields"]
    assert f["invoice_number"] == "39056"
    assert f["invoice_date"] == "2026-04-01"


def test_total_misread_with_one_decimal_is_corrected_by_subtotal_and_card_payment():
    r = fields(FUEL_STOP)
    assert r["fields"]["total"] == "287.59"


def test_per_gallon_fuel_tax_note_is_not_the_tax():
    r = fields(TAX_NOTE)
    f = r["fields"]
    assert f["total"] == "572.71"
    assert f["tax"] in (None, "0.00", "0")
    assert f["invoice_number"] == "84657"
    assert f["invoice_date"] == "2026-04-06"
    assert "westway" in (f["supplier_name"] or "").lower()


def test_an_old_or_impossible_year_is_not_trusted_silently():
    r = fields(FUEL_STOP.replace("04/01/2026", "04/01/2006"))
    assert r["fields"]["invoice_date"] is None or "invoice_date" in r["fields_needing_review"]
    r = fields(FUEL_STOP.replace("04/01/2026", "04/01/2086"))
    assert r["fields"]["invoice_date"] != "2086-04-01"


def test_normal_invoices_are_not_treated_as_receipts():
    from app.receipts import is_receipt
    from tests.test_qa_addendum9 import A
    assert not is_receipt("\n".join(A))
    assert is_receipt(FUEL_STOP) and is_receipt(TAX_NOTE) and is_receipt(NO_NUMBER)


def test_receipts_without_numbers_and_a_handwritten_page_are_not_merged():
    split = split_pages([FUEL_STOP, TAX_NOTE, HANDWRITTEN, NO_NUMBER], extract_invoice_fields)
    assert split.ranges == [(1, 1), (2, 2), (3, 3), (4, 4)] and not split.uncertain


def test_a_multipage_invoice_is_still_kept_together():
    from tests.test_qa_addendum9 import test_a_multipage_invoice_is_not_split
    test_a_multipage_invoice_is_not_split()


def test_handwritten_page_gets_no_invented_total():
    assert fields(HANDWRITTEN)["fields"]["total"] is None


# ---- scanned PDFs: page limit, resolution, time per page -------------------------------------------------

def _scan_pdf(n, size=(1240, 1754), dpi=150):
    """n image-only pages, each holding one bitmap at the given pixel size and dpi."""
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    w, h = size[0] * 72 / dpi, size[1] * 72 / dpi
    c = canvas.Canvas(buf, pagesize=(w, h))
    img = io.BytesIO(); Image.new("L", size, 255).save(img, "PNG")
    for _ in range(n):
        c.drawImage(ImageReader(io.BytesIO(img.getvalue())), 0, 0, w, h)
        c.showPage()
    c.save()
    return buf.getvalue()


def test_scanned_pages_are_rendered_at_their_scan_resolution():
    import pypdfium2 as pdfium
    import app.main as main
    doc = pdfium.PdfDocument(_scan_pdf(1, dpi=250))
    page = doc[0]
    scale = main._scan_scale(page, *page.get_size())
    assert abs(scale - 250 / 72) < 0.05          # was always 2.0 (144 dpi)
    doc = pdfium.PdfDocument(_scan_pdf(1, dpi=100))
    page = doc[0]
    assert main._scan_scale(page, *page.get_size()) == 2.0   # never below the old scale


def test_eleven_scanned_pages_are_accepted_and_get_more_time(api, monkeypatch):
    import app.main as main
    _m, client, headers, _key = api
    monkeypatch.setattr(main, "_require_tesseract", lambda: None)
    budgets = []
    texts = iter([FUEL_STOP, TAX_NOTE, NO_NUMBER] * 4)

    def ocr(image, *a, **k):
        budgets.append(main._budget_seconds())
        return next(texts)
    monkeypatch.setattr(main, "_ocr_image", ocr)
    r = client.post("/v1/extract-file", headers=headers,
                    files={"file": ("scan.pdf", _scan_pdf(11, size=(400, 560)), "application/pdf")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["invoice_count"] == 11
    assert max(budgets) > main.OCR_REQUEST_BUDGET_SECONDS


def test_one_slow_page_does_not_fail_the_whole_file(api, monkeypatch):
    from fastapi import HTTPException
    import app.main as main
    _m, client, headers, key = api
    monkeypatch.setattr(main, "_require_tesseract", lambda: None)
    calls = {"n": 0}

    def ocr(image, *a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise HTTPException(408, "too slow")
        return [FUEL_STOP, None, NO_NUMBER][calls["n"] - 1]
    monkeypatch.setattr(main, "_ocr_image", ocr)
    r = client.post("/v1/extract-file", headers=headers,
                    files={"file": ("scan.pdf", _scan_pdf(3, size=(400, 560)), "application/pdf")})
    assert r.status_code == 200, r.text
    inv = r.json()["invoices"]
    assert [i["status"] for i in inv] == ["ok", "unreadable", "ok"]
    assert "share of the time limit" in inv[1]["error"] and "Not charged" in inv[1]["error"]
    assert used(key) == 2


def test_a_noisy_page_with_only_a_stray_dollar_sign_is_not_an_invoice(api, monkeypatch):
    """QA sample Q21: page 1 is scanner noise, page 2 the invoice. A stray "$" in the noise was read
    as a currency, page 1 counted as an invoice, and its empty fields replaced the real ones."""
    import app.main as main
    _m, client, headers, key = api
    monkeypatch.setattr(main, "_require_tesseract", lambda: None)
    pages = iter(["e\nse » .\n$ 4 ' ' . . ?\n. ' a .", NO_NUMBER.replace("SHELL", "SHELL\nInvoice No: 77120")])
    monkeypatch.setattr(main, "_ocr_image", lambda image, *a, **k: next(pages))
    r = client.post("/v1/extract-file", headers=headers,
                    files={"file": ("scan.pdf", _scan_pdf(2, size=(400, 560)), "application/pdf")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [i["status"] for i in body["invoices"]] == ["unreadable", "ok"]
    assert body["fields"]["invoice_number"] == "77120" and body["fields"]["total"] == "318.18"
    assert used(key) == 1
