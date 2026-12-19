"""The server ran out of memory (512 MB) on 2026-12-16 while several long receipts were opened in a
row: each page preview was drawn 2000 px WIDE before being shrunk, which for a long receipt is a
2000 x 8300 px picture (over 200 MB). Previews are now drawn at most 2000 px on their longer side."""
from __future__ import annotations

import io

import pypdfium2 as pdfium
from PIL import Image
from reportlab.pdfgen import canvas

from tests.test_web_app import env, register  # noqa: F401 (fixture)


def _long_receipt_pdf() -> bytes:
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=(230, 1100))    # a till receipt: narrow and very long
    for i, line in enumerate(["Corner Market", "Receipt", "MILK 3.58", "BREAD 2.02", "SUBTOTAL 5.60",
                              "TAX 0.00", "TOTAL 5.60", "DEBIT 5.60", "THANK YOU"]):
        cv.drawString(20, 1060 - 22 * i, line)
    cv.save()
    return buf.getvalue()


def test_a_long_receipt_preview_is_drawn_small_not_drawn_big_and_shrunk(env, monkeypatch):  # noqa: F811
    drawn = []
    real = pdfium.PdfPage.render

    def render(self, *a, **k):
        bitmap = real(self, *a, **k)
        drawn.append((bitmap.width, bitmap.height))
        return bitmap
    c = register(env)
    doc = c.post("/web/api/invoices", files={"file": ("receipt.pdf", _long_receipt_pdf(), "application/pdf")}).json()
    monkeypatch.setattr(pdfium.PdfPage, "render", render)
    r = c.get(f"/web/api/invoices/{doc['id']}/preview")
    assert r.status_code == 200
    assert drawn and max(drawn[-1]) <= 2001                  # never 2000 px wide x 9500 px tall
    shown = Image.open(io.BytesIO(r.content))
    assert max(shown.size) <= 2000 and shown.size[1] > shown.size[0]


def test_the_server_image_limits_malloc_arenas():
    # Python threads each keep their own memory pool otherwise; on the 512 MB server memory stayed
    # high after uploads and quick previews then pushed it over (measured: 359 MB -> 266 MB peak).
    text = open("Dockerfile").read()
    assert "MALLOC_ARENA_MAX=2" in text
