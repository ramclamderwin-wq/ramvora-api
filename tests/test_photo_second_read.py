"""A receipt photo whose numbers do not add up is read a second time at another size before the
result is shown, and the better reading is kept (owner's store receipts, 2026-12-19). Also: a
subtotal misread by one look-alike digit is put right from the item prices. Made-up shops."""
from __future__ import annotations

import io

from PIL import Image

from app import main as core
from app.web import _web_result
from tests.test_store_receipts_dec19 import DEPT_STORE

# The same receipt, read with the subtotal's 5 seen as a 6 and the "$" before 7.99 seen as a 9.
SUBTOTAL_MISREAD = DEPT_STORE.replace("Subtota]   25,95", "Subtota]   26,95")
# A reading where only one item price is misread.
ONE_PRICE_WRONG = DEPT_STORE.replace("$4.99", "$44.99")
# A reading where nothing adds up: item prices and subtotal misread.
BAD = DEPT_STORE.replace("$4.99", "$44.99").replace("Subtota]   25,95", "Subtota]   26.9")


def test_subtotal_misread_by_one_digit_is_put_right_from_the_items():
    r = _web_result(SUBTOTAL_MISREAD)
    f = r["fields"]
    assert (f["subtotal"], f["tax"], f["total"]) == ("25.95", "2.25", "28.20")
    assert "subtotal" in r["fields_needing_review"]
    assert [i["line_total"] for i in r["line_items"]] == ["7.99", "0.99", "4.99", "3.99", "7.99"]


def _photo(width: int = 1000, height: int = 3000) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(out, "JPEG")
    return out.getvalue()


def _fake_reader(monkeypatch, readings):
    sizes = []

    def fake(image):
        sizes.append(max(image.size))
        result = readings[len(sizes) - 1]
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(core, "_ocr_image", fake)
    return sizes


def test_a_receipt_that_does_not_add_up_is_read_again_and_the_better_reading_kept(monkeypatch):
    sizes = _fake_reader(monkeypatch, [BAD, DEPT_STORE])
    text = core._process_file_with_info(_photo(), ".jpg", "r.jpg")[0]
    assert len(sizes) == 2 and sizes[1] == 2000      # a large photo is read again smaller
    assert text == DEPT_STORE


def test_the_first_reading_is_kept_when_the_second_is_worse(monkeypatch):
    sizes = _fake_reader(monkeypatch, [ONE_PRICE_WRONG, BAD])
    assert core._process_file_with_info(_photo(), ".jpg", "r.jpg")[0] == ONE_PRICE_WRONG
    assert len(sizes) == 2


def test_a_second_reading_that_fails_never_fails_the_upload(monkeypatch):
    _fake_reader(monkeypatch, [BAD, RuntimeError("out of time")])
    assert core._process_file_with_info(_photo(), ".jpg", "r.jpg")[0] == BAD


def test_a_receipt_that_adds_up_is_read_once(monkeypatch):
    for reading in (DEPT_STORE, SUBTOTAL_MISREAD):
        sizes = _fake_reader(monkeypatch, [reading, BAD])
        assert core._process_file_with_info(_photo(), ".jpg", "r.jpg")[0] == reading
        assert len(sizes) == 1


def test_a_small_photo_is_read_again_larger(monkeypatch):
    sizes = _fake_reader(monkeypatch, [BAD, DEPT_STORE])
    core._process_file_with_info(_photo(600, 1500), ".jpg", "r.jpg")
    assert sizes == [1500, 2400]


def test_it_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(core, "PHOTO_SECOND_READ", False)
    sizes = _fake_reader(monkeypatch, [BAD, DEPT_STORE])
    assert core._process_file_with_info(_photo(), ".jpg", "r.jpg")[0] == BAD
    assert len(sizes) == 1


def test_the_two_readings_are_combined(monkeypatch):
    # First reading: store name right, one price misread. Second: prices right, store name lost.
    no_name = DEPT_STORE.replace("BRIGHTWAY\n11 OAK AVENUE\nSPRINGFIELD, CA 90001\nREGULAR SALE",
                                 "~~ ,,\n11 OAK AVENUE\nSPRINGFIELD, CA 90001\n.. ._").replace("BRIGHTWAY VALUES", "~~ VALUES")
    _fake_reader(monkeypatch, [ONE_PRICE_WRONG, no_name])
    text = core._process_file_with_info(_photo(), ".jpg", "r.jpg")[0]
    r = _web_result(text)
    assert r["fields"]["supplier_name"] == "BRIGHTWAY"
    assert [i["line_total"] for i in r["line_items"]] == ["7.99", "0.99", "4.99", "3.99", "7.99"]


def test_a_chain_is_named_from_its_store_number_line_when_the_logo_is_misread():
    text = """GRACE GATE aN
om
Northgate 41
4700 Elm Boulevard
Springfield
CA, 90001
GROCERY-TAXABLE
SD CTLRY PLSTC 00011225139178   $1.59 T
SD CUP PLSTC PR 0011225548970   $4.99 T
SUBTOTAL   $6.58
TAX   $0.63
TOTAL   $7.21
VISA   $7.21
CONTACTLESS
APPROVED
Cashier: 12
12/12/2026 10:41 AM
Customer Copy
Thank you for shopping with us
Visit www.northgatenar ket .com/careers
"""
    assert _web_result(text)["fields"]["supplier_name"] == "Northgate Market"
