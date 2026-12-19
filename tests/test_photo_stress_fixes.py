"""Fixes from a stress test of made-up receipts photographed five ways (2026-12-19)."""
from __future__ import annotations

import io

from PIL import Image

from app import photo_prep
from app.web import _web_result
from tests import invoice_layouts as L
from tests import photo_receipts as P

BRANCH = """IA TT
|   BULKWAY WHOLESALE CLUB
|   NORTHGATE #469   ]
|   2870 WAREHOUSE RD
Member 992219197304   |
| E 627608   OLIVE OIL 2L   29.84
| E 1003179   TRASH BAGS   37.90 Y
|   SUBTOTAL   67.74
|   TAX   5.38   |
|   *e* TOTAL   73.12
| XXXXXXXXXXXX3895 CHIP Read
AID: A0000000031010 Seq# 6327
| Visa Resp: APPROVED   73.12
' 02/16/2025 12:18 622 17 468 75
"""

TIP_MISREAD = """Harbor Grill
96 Water Street
Bayside, NC 32162
| Server: Sam   Table 26
¿ Check #6048   Guests 3
|   02/16/2025 20:23   |
| 2 Burger   37.46
| 2 Shrimp Basket   28.96
|   1 Key Lime Pie   4.62   |
|   Subtotal   71.04
|   Sales Tax   4.97
Amount   76.01   |
|   Tp:   13.68
Total:   89.69
Suggested tip: 18% 12.79 20% 14.21
"""


def test_the_store_name_above_a_branch_line_is_the_store():
    assert _web_result(BRANCH)["fields"]["supplier_name"] == "BULKWAY WHOLESALE CLUB"


def test_a_tip_read_as_tp_is_still_the_tip():
    f = _web_result(TIP_MISREAD)["fields"]
    assert (f["total"], f["tip"]) == ("89.69", "13.68")


def test_an_ampersand_read_as_8_in_a_store_name():
    text = BRANCH.replace("BULKWAY WHOLESALE CLUB", "DEALWISE FASHION 8 HOME")
    assert _web_result(text)["fields"]["supplier_name"] == "DEALWISE FASHION & HOME"


def test_an_upright_receipt_on_a_grainy_table_in_a_dark_room_stays_upright():
    for name in ("grocery", "pharmacy"):
        pdf, _key = L.ALL[name](2)
        found = photo_prep.prepare_photo(Image.open(io.BytesIO(P.photo(pdf, "hard", 2))))
        assert found.cropped and found.turned == 0, name
        assert found.image.height > found.image.width, name
