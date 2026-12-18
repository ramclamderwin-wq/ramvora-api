"""A clean, upright cafe check photographed on a grainy table (tester photo, 2026-12-17).

The receipt is a long narrow strip with a right-hand price column and a QR code. Those columns
stood out more than the text lines, so the photo step turned the upright receipt on its side and
the reader got garbage. The check also uses cafe wording ("Closed Check", "Host:", "Order Type",
"To Go Total", "VISA**") that was not recognised as a receipt. Made-up shop and values only.
"""
from __future__ import annotations

import io
import random

from PIL import Image
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from app import main as core
from app import photo_prep
from app.web import _web_result
from tests import photo_receipts as P


def _cafe_check_pdf(seed: int = 3) -> bytes:
    rnd = random.Random(seed)
    width, height = 72 * mm, 230 * mm
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(width, height))
    y = height - 14 * mm

    def line(text: str, right: str = "", size: float = 8.5, font: str = "Courier") -> None:
        nonlocal y
        c.setFont(font, size)
        c.drawString(5 * mm, y, text)
        if right:
            c.drawRightString(width - 5 * mm, y, right)
        y -= size * 1.45

    line("MAPLE LANTERN CAFE", size=12, font="Helvetica-Bold")
    line("Maple Lantern Cafe")
    line("88 Harbor View Road, Suite 4")
    line("Cafe #12")
    y -= 6
    line("        Closed Check")
    y -= 6
    line("Host: Ana", "12/17/2026")
    line("30418", "3:25 PM")
    line("", "30418")
    line("Order Type:  To Go")
    y -= 6
    line("2 L Latte (@6.25)", "12.50")
    line("  (2)Oat Milk")
    line("1 Sparkling Water (@3.10)", "3.10")
    y -= 6
    line("Subtotal", "15.60")
    line("To Go Total", "15.60")
    line("VISA**", "15.60")
    line("  Auth:552901")
    y -= 14
    line("----------------------------------")
    line("     WE LOVE TO HEAR FROM YOU!")
    line("    Scan the QR Code below or")
    line("     share your feedback at:")
    line("  https://example.com/feedback/")
    y -= 8
    # A QR-like block: a large, dense square of black cells in the middle of the strip.
    cell, cells = 1.6 * mm, 25
    x0 = (width - cell * cells) / 2
    top = y
    for row in range(cells):
        for col in range(cells):
            corner = (row < 7 or row >= cells - 7) and (col < 7 or col >= cells - 7) and not (row >= cells - 7 and col >= cells - 7)
            if corner or rnd.random() < 0.5:
                c.rect(x0 + col * cell, top - (row + 1) * cell, cell, cell, stroke=0, fill=1)
    y = top - cells * cell - 12
    line("----------------------------------")
    line("Have a question or need help?")
    line("  Visit example.com/contact-us")
    line("        --- Check Closed ---")
    c.showPage()
    c.save()
    return buf.getvalue()


def _photo() -> Image.Image:
    return Image.open(io.BytesIO(P.photo(_cafe_check_pdf(), "good", 3)))


def test_an_upright_narrow_receipt_with_a_qr_code_is_not_turned_sideways():
    prepared = photo_prep.prepare_photo(_photo())
    assert prepared.cropped
    assert prepared.turned in (0, 180)            # it was upright: never turned a quarter
    assert prepared.image.height > prepared.image.width


def test_the_sideways_check_does_not_trust_the_line_measure_against_the_paper_shape(monkeypatch):
    # The line measure says "sideways" (ratio 4) but the paper is a tall strip: the words decide.
    monkeypatch.setattr(photo_prep, "_good_words", lambda image: 40 if image.height > image.width else 5)
    tall = Image.new("L", (300, 900), 255)
    assert photo_prep._sideways(tall, 0.0, 0.0, 4.0, shape=3.0) is False
    # A wide strip with the same measure is still turned without reading.
    monkeypatch.setattr(photo_prep, "_good_words", lambda image: (_ for _ in ()).throw(AssertionError("read")))
    assert photo_prep._sideways(tall, 0.0, 0.0, 4.0, shape=0.4) is True


def test_when_the_quick_reading_fails_a_tall_receipt_stays_upright(monkeypatch):
    # On a busy server the quick reading can run out of time; the shape then decides.
    def slow(image):
        raise RuntimeError("Tesseract process timeout")
    monkeypatch.setattr(photo_prep, "_good_words", slow)
    tall = Image.new("L", (300, 900), 255)
    assert photo_prep._sideways(tall, 0.0, 0.0, 4.0, shape=3.0) is False


def test_the_cafe_check_photo_is_read():
    buf = io.BytesIO()
    _photo().save(buf, format="JPEG", quality=90)
    text = core._process_file_with_info(buf.getvalue(), ".jpg", "check.jpg")[0]
    result = _web_result(text)
    fields = result["fields"]
    assert fields["invoice_date"] == "2026-12-17"
    assert fields["total"] == "15.60"
    assert fields["subtotal"] == "15.60"
    assert [i["line_total"] for i in result["line_items"]] == ["12.50", "3.10"]


CAFE_TEXT = """MAPLE LANTERN CAFE
Maple Lantern Cafe
Cafe #12
Closed Check
Host: Ana   12/17/2026   |
30418   3:25 PM
Order Type: To Go
2 L Latte (06.25)   12.50   l
(2) Oat Milk
| 1 Sparkling Water (03.10)   3.10
| Subtotal   15.60
To Go Total   15.60
VISAxx   15:60
Auth:552901"""


def test_cafe_wording_is_read_as_a_receipt_with_its_date_total_and_items():
    result = _web_result(CAFE_TEXT)
    fields = result["fields"]
    assert fields["invoice_date"] == "2026-12-17"
    assert fields["total"] == "15.60"
    assert [i["line_total"] for i in result["line_items"]] == ["12.50", "3.10"]
    # "VISAxx 15:60" (the dot read as a colon) confirms the total, so it needs no check.
    assert "total" not in result["fields_needing_review"]


def test_a_time_on_a_payment_line_never_becomes_the_total():
    text = CAFE_TEXT.replace("To Go Total   15.60\n", "").replace("| Subtotal   15.60\n", "").replace("VISAxx   15:60", "VISA   3:25 PM")
    assert _web_result(text)["fields"]["total"] != "3.25"


def test_a_lighter_price_column_is_not_painted_over():
    # The same check as a phone-sized JPEG on a light table (live check, 2026-12-18): the prices
    # print lighter than the names and were left outside the paper, so "12.50" read as "125".
    image = _photo().convert("RGB")
    image.thumbnail((1600, 1600))
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=90)
    text = core._process_file_with_info(buf.getvalue(), ".jpg", "check.jpg")[0]
    result = _web_result(text)
    assert result["fields"]["total"] == "15.60"
    assert result["fields"]["invoice_date"] == "2026-12-17"
    assert [i["line_total"] for i in result["line_items"]] == ["12.50", "3.10"]
