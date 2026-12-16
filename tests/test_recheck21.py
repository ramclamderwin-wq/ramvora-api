"""Re-check 21 (2026-12-16): receipts 3 and 4 of the owner's scan showed no items when the page was
uploaded as a slightly different copy (re-saved by the uploading tool). All texts here are made up;
no customer document is used."""
from PIL import Image

from app import receipt_zone as Z
from app import receipts as R
from app.layout import Word
from app.web import _web_result


def test_a_zero_total_line_loses_to_the_amount_actually_paid():
    lines = ["x:   $18.02", "Total:   $0.00", "Paid:", "Debit   $18.02", "Total:   USD$ 18.02"]
    total, _sub, note = R._total(lines, "0.00", None, None)
    assert total == "18.02"
    assert "0.00" in note and "Check it against the receipt" in note


def test_a_zero_total_stays_when_nothing_positive_was_paid():
    lines = ["Store credit", "Total:   $0.00", "Paid:", "Debit   $0.00"]
    assert R._total(lines, "0.00", None, None)[0] == "0.00"


def test_the_shown_total_uses_the_payment_when_the_total_line_reads_zero():
    text = """Corner Market
12/13/2026 1:10 PM
BREAD   3.49
MILK   2.19
Total:   $0.00
Paid:
Debit   $5.68
Entry Method: Contactless
Approval Code: 693224
"""
    r = _web_result(text)
    assert r["fields"]["total"] == "5.68"
    assert "total" in r["fields_needing_review"]


def _words(lines):
    out = []
    for text, top in lines:
        left = 40
        for token in text.split():
            width = 16 * len(token)
            out.append(Word(token, left, top, left + width, top + 32))
            left += width + 16
    return out


def test_item_re_read_keeps_the_receipts_own_top_lines_when_rewriting_them_loses_the_items():
    # The first item is close to the top, so the area read again starts at the logo. The other
    # readings see the logo as "Tax", which would end the item list before it starts: the receipt's
    # own top lines are kept and only the item lines are rewritten.
    first = [("zz", 20), ("Corner Market", 70), ("BEVERAGE", 120), ("DONUTS 6PK $4.99", 170),
             ("WHEAT BREAD $94.59", 220), ("CHICKEN $2.95", 270), ("Subtotal $12.83", 320)]
    other = [("Tax", 20), ("Corner Market", 70), ("BEVERAGE", 120), ("DONUTS 6PK $4.99", 170),
             ("WHEAT BREAD $4.89", 220), ("CHICKEN $2.95", 270), ("Subtotal $12.83", 320)]
    tail = ["Total   $12.83", "Paid:", "Debit   $12.83", "Entry Method: Contactless", "Approval Code: 693224"]
    text = "\n".join([t for t, _ in first] + tail)
    words = _words(first)
    zone = Z.item_zone(words, 1.0)
    assert zone is not None and zone[2] == "zz"          # the area starts at the top of the receipt
    y0 = max(0, zone[0] - 4)
    crop_height = min(600, zone[1] + 2) - y0

    def read_words(version, _config):
        factor = version.height / crop_height
        return [Word(w.text, w.left * factor, (w.top - y0) * factor, w.right * factor, (w.bottom - y0) * factor)
                for w in _words(other) if w.top < zone[1]]

    before = _web_result(text)["line_items"]
    assert sum(float(i["line_total"]) for i in before) != 12.83
    new_text = Z.reread_items(Image.new("RGB", (800, 600), "white"), words, 1.0, text, read_words)
    assert new_text is not None
    assert new_text.splitlines()[:3] == ["zz", "Corner Market", "BEVERAGE"]
    r = _web_result(new_text)
    assert [i["line_total"] for i in r["line_items"]] == ["4.99", "4.89", "2.95"]
    assert r["fields"]["supplier_name"] == _web_result(text)["fields"]["supplier_name"]
