"""Phone photos of receipts (2026-12-16).

A phone photo is the receipt lying on a table: tilted, unevenly lit, sometimes sideways. Before
this change every such photo ran past the 30-second limit (the OCR engine reads the whole table
texture as thousands of false letters). app/photo_prep.py now crops to the receipt, evens out the
light, straightens and turns it upright, like a scanner app. These tests hold that in place, and
check that scans and clean images are left exactly as they were.
"""
import io

import pytest
from PIL import Image, ImageDraw

from app import main as core
from app import photo_prep
from app.web import _web_result
from tests import invoice_layouts as L
from tests import photo_receipts as P
from tests.test_invoice_layouts import FIELDS, _same


def _photo(name: str, level: str, seed: int) -> tuple[Image.Image, dict]:
    pdf, key = L.ALL[name](seed)
    return Image.open(io.BytesIO(P.photo(pdf, level, seed))), key


# ------------------------------------------------------------------ the preparation step itself

def test_a_receipt_on_a_table_is_cropped_to_the_paper():
    image, _key = _photo("grocery", "typical", 1)
    prepared = photo_prep.prepare_photo(image)
    assert prepared.cropped
    assert prepared.image.width * prepared.image.height < 0.6 * image.width * image.height
    # The table is gone: the border of the result is plain white.
    gray = prepared.image.convert("L")
    border = [gray.getpixel((x, 0)) for x in range(0, gray.width, 7)]
    assert sum(border) / len(border) > 240


def test_a_sideways_photo_is_turned_so_the_lines_run_across():
    image, _key = _photo("pharmacy", "sideways", 1)
    prepared = photo_prep.prepare_photo(image)
    assert prepared.cropped and prepared.turned in (90, 270)
    _upright, _across, ratio = photo_prep._skew(prepared.image.convert("L"))
    assert ratio < 1.0          # the lines now stand out most running across


def test_a_tilted_photo_is_straightened():
    image, _key = _photo("supermarket", "typical", 7)
    prepared = photo_prep.prepare_photo(image)
    assert prepared.cropped and abs(prepared.angle) >= 2
    angle, _across, _ratio = photo_prep._skew(prepared.image.convert("L"))
    assert abs(angle) < 1.0


def test_a_scan_or_clean_image_is_left_untouched():
    # A clean receipt image filling the frame (a scan, a screenshot, a PDF page).
    pdf, _key = L.ALL["grocery"](1)
    page = P._render(pdf, dpi=150)
    prepared = photo_prep.prepare_photo(page)
    assert not prepared.cropped and prepared.image is page


def test_a_full_page_scan_is_left_untouched():
    page = Image.new("L", (1275, 1650), 250)
    draw = ImageDraw.Draw(page)
    for row in range(40):
        draw.text((80, 80 + row * 36), f"Line {row}  Widget part number {row * 37}    {row * 3}.50", fill=20)
    prepared = photo_prep.prepare_photo(page)
    assert not prepared.cropped and prepared.image is page


@pytest.mark.parametrize("image", [Image.new("RGB", (1, 1)), Image.new("L", (640, 480), 255),
                                   Image.new("L", (640, 480), 0), Image.new("RGBA", (300, 200), (90, 70, 50, 255))])
def test_odd_images_never_raise_and_come_back_unchanged(image):
    prepared = photo_prep.prepare_photo(image)
    assert not prepared.cropped and prepared.image is image


def test_photo_preparation_can_be_switched_off(monkeypatch):
    calls = []
    monkeypatch.setattr(core, "PHOTO_PREP", False)
    monkeypatch.setattr(core, "prepare_photo", lambda image: calls.append(1))
    pdf, _key = L.ALL["grocery"](1)
    buf = io.BytesIO()
    P._render(pdf, dpi=200).save(buf, "PNG")
    core._process_file_with_info(buf.getvalue(), ".png", "receipt.png")
    assert not calls


def test_only_photos_uploaded_as_images_are_prepared_never_pages_inside_a_pdf(monkeypatch):
    # Scanner apps (CamScanner, phone "scan document") already crop and straighten their pages;
    # PDF pages are read exactly as before the photo step existed.
    calls = []
    real = core.prepare_photo
    monkeypatch.setattr(core, "prepare_photo", lambda image: calls.append(1) or real(image))
    pdf, _key = L.ALL["grocery"](1)
    photo = Image.open(io.BytesIO(P.photo(pdf, "typical", 1))).convert("RGB")
    buf = io.BytesIO()
    photo.save(buf, "PDF", resolution=200)
    core._process_file_with_info(buf.getvalue(), ".pdf", "scan.pdf")
    assert not calls
    jpg = io.BytesIO()
    photo.save(jpg, "JPEG", quality=90)
    core._process_file_with_info(jpg.getvalue(), ".jpg", "photo.jpg")
    assert calls


class _Info:
    def __init__(self, readings):
        self.readings = readings


def test_the_photo_as_taken_wins_when_the_cleaned_up_copy_reads_as_noise():
    noise = "i | ; a ."
    good = "Chicken Baked Rice 33,000\nMushroom Soup 35,000"
    info = _Info({noise: {"aoa": 40.0, "sinc": 75.0},
                  good: {"chicken": 91.0, "baked": 90.0, "rice": 88.0, "33000": 85.0, "mushroom": 92.0,
                         "soup": 90.0, "35000": 86.0}})
    assert core._original_reads_better(info, noise, good)
    # ...but a cleaned-up copy that reads as well or better is kept.
    assert not core._original_reads_better(info, good, noise)
    assert not core._original_reads_better(info, good, good)


# ------------------------------------------------------------------ read through the upload path

PHOTOS = [("grocery", "good", 1), ("supermarket", "typical", 7), ("pharmacy", "typical", 1),
          ("restaurant", "sideways", 7), ("bigbox", "sideways", 1), ("offprice", "sideways", 7),
          ("grocery", "hard", 7), ("hardware", "hard", 11), ("restaurant", "typical", 1)]


@pytest.mark.parametrize("name,level,seed", PHOTOS)
def test_phone_photos_of_receipts_read_exactly(name, level, seed):
    pdf, key = L.ALL[name](seed)
    data = P.photo(pdf, level, seed)
    text, _ocr, _pages, _kind, _info = core._process_file_with_info(data, ".jpg", "photo.jpg")
    fields = _web_result(text)["fields"]
    wrong = [(f, key[f], fields.get(f)) for f in FIELDS if not _same(f, fields.get(f), key[f])]
    assert not wrong, (name, level, seed, wrong)


# ------------------------------------------------------------------ reading rules found with photos

_SLIP = """Harbor Grill
877 Water Street
Bayside, FL 43432
Server: Maria   Table 16
Check #8364   Guests 4
10/19/2025 21:34
2 Caesar Salad   7.16
2 Draft Beer   28.80
1 Fish Tacos   7.68
1 Iced Tea   4.75
Subtotal   48.39
Sales Tax   3.39
Amount   51.78
Tip:   7.77
Total:   59.55
Suggested tip: 18% 8.71 20% 9.68"""


def test_an_unreadable_tip_is_worked_out_from_the_total_below_it():
    # A phone photo read "7.77" as "AT": the Total below the tip is still the amount paid.
    result = _web_result(_SLIP.replace("Tip:   7.77", "Tip:   AT"))
    fields = result["fields"]
    assert fields["total"] == "59.55" and fields["tip"] == "7.77" and fields["tax"] == "3.39"
    assert any("tip amount could not be read" in w for w in result["warnings"])
    assert not any(w.startswith("The total line read as") for w in result["warnings"])


def test_an_unreadable_tip_is_not_guessed_when_the_numbers_do_not_fit():
    # A "total" far above the bill (more than half again) is not taken as bill plus tip.
    fields = _web_result(_SLIP.replace("Tip:   7.77", "Tip:   AT").replace("Total:   59.55", "Total:   95.55"))["fields"]
    assert fields.get("tip") in (None, "")


def test_a_tax_read_without_its_decimal_point_is_restored_when_the_sums_agree():
    fields = _web_result(_SLIP.replace("Sales Tax   3.39", "Sales Tax   339   |"))["fields"]
    assert fields["tax"] == "3.39" and fields["total"] == "59.55"


def test_a_tax_without_decimal_point_that_does_not_fit_stays_empty():
    fields = _web_result(_SLIP.replace("Sales Tax   3.39", "Sales Tax   412   |"))["fields"]
    assert fields["tax"] in (None, "")
