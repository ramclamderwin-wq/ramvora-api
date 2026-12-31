"""A grocery receipt with member savings, photographed in a sunlit hand (owner's receipt,
2026-12-19). Made-up shop and text in the same layout."""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

from app import main as core
from app import photo_prep
from app.web import _web_result

# As read from the photo: the "Total:" line unreadable, money saved printed twice.
GREENLEAF = """GREENLEAF FOODS
Springfield SPR 555-0100
10 Oak Blvd
Springfield, CA 90001
SPRING WATER   $7.78 F
CRV SGL 240Z and UP   $0.20
CHEDDAR   $6.35 F
Savings with Member ($1.59)
SINGLE CROISSANT   $3.00 F
CARRY OUT BAG CHARGE   FT
Subtotal ;   $18.92
Total Savings:   -$1.59
Net Sales. ls   $17.33
Bag Fee:   $0.10EA $0.10
fetal:   le   |
Sold Items:   5
VISA   *2666 $17.43
Chip Card: VISA CREDIT
Chip Card AID: A0000000031010
Your Tota] Savings
$1.59
RETURNS: All returns require proof of purchase.
910 79927 12/19/2026 10:58 AM
"""


def test_money_saved_is_never_the_total_and_net_sales_plus_fees_confirms_it():
    r = _web_result(GREENLEAF)
    f = r["fields"]
    assert f["total"] == "17.43"
    assert (f["subtotal"], f["discount"]) == ("18.92", "1.59")
    assert f["invoice_date"] == "2026-12-19"
    assert "total" in r["fields_needing_review"]


def test_the_photo_rescue_keeps_its_own_measure():
    # The second reading's score has its own name; the cleaned-up-photo check still gets a number.
    assert isinstance(core._reading_score(GREENLEAF), float)


def test_a_receipt_in_a_sunlit_hand_is_cut_out_from_the_hand():
    picture = Image.new("RGB", (900, 1200), (20, 20, 20))
    draw = ImageDraw.Draw(picture)
    draw.ellipse((0, 150, 900, 1150), fill=(236, 186, 150))          # a bright palm behind the paper
    draw.rectangle((300, 60, 620, 1140), fill=(246, 246, 244))      # the receipt
    font = ImageFont.load_default()
    for i, y in enumerate(range(100, 1100, 26)):
        draw.text((320, y), f"ITEM {i:02d} SPRING WATER   $3.{i:02d}", fill=(30, 30, 30), font=font)
    found = photo_prep.prepare_photo(picture)
    assert found.cropped
    width = found.image.width if found.turned in (0, 180) else found.image.height
    assert width < 500        # the paper (320 px wide), not the hand (900 px)
