"""Receipt item lines that a single reading misses (owner test, December 2026: scanned receipts
showed no items). All texts here are made up; no customer document is used."""
from decimal import Decimal

from app import receipt_zone as Z
from app.layout import Word
from app.web import _web_result

# Prices printed on the barcode line under the item's name, with regular price and savings lines.
_PHARMACY = """Corner Pharmacy
#0123 12 MAIN ST
SPRINGFIELD, IL 62701
12/04/2026 7:49 PM
BUY 1 GET 1 50% OFF
HAND CREAM VANILLA 3OZ
04155453963   A
REGULAR PRICE 13.49
MYREWARDS SAVINGS 6.75
RETURN VALUE 10.30
PENCIL BLACK 2PK
04155458891   A   11.49
RETURN VALUE 11.49
DARK TRUFFLE BAR
03746600006   A   0,99
RETURN VALUE 0.99
MINT GUM BOTTLE
07339001404   A
RETURN VALUE 5.99
LIP BALM 2PK
04116704212   A   5 99
SUBTOTAL   31.20
SALES TAX A=7.0%   2.18
TOTAL   33.38
DEBIT CARD   33.38
AUTH CODE   933074
CASHIER: 41
THANK YOU FOR SHOPPING. PLEASE KEEP YOUR RECEIPT
"""


def _items(text):
    r = _web_result(text)
    return r, [(i["description"], i["line_total"], i["fields_needing_review"]) for i in r["line_items"]]


def test_prices_on_the_barcode_line_under_the_name_are_read_and_unreadable_ones_worked_out():
    r, items = _items(_PHARMACY)
    assert [(d, t) for d, t, _ in items] == [
        ("HAND CREAM VANILLA 3OZ", "6.74"), ("PENCIL BLACK 2PK", "11.49"), ("DARK TRUFFLE BAR", "0.99"),
        ("MINT GUM BOTTLE", "5.99"), ("LIP BALM 2PK", "5.99")]
    # The two worked-out prices are flagged, the ones read are not.
    assert [bool(f) for _, _, f in items] == [True, False, False, True, False]
    messages = " ".join(i["message"] for i in r["line_item_issues"])
    assert "regular price 13.49 minus the savings 6.75" in messages and "subtotal minus the other items" in messages


def test_an_unreadable_price_is_not_worked_out_when_two_are_missing():
    text = _PHARMACY.replace("04155458891   A   11.49", "04155458891   A")
    _r, items = _items(text)
    assert ("PENCIL BLACK 2PK", "11.49") not in [(d, t) for d, t, _ in items]
    assert all(t != "16.98" for _, t, _ in items)          # never 31.20 minus the rest, split between two


_CUT = """Burger Barn #3541
12 HWY 87
COMFORT, TX 78013
KS# 2   12/09/2026 07:48 AM
Side1   Order 13
1 Egg Muffin Meal   7.6
1 Egg Muffin
1 Hash Brown
1 M Orange Juice   1.5
Subtotal   9.1
Tax   0.6
Take-Out Total   9.7
Cashless   9.7
Change   0.0
TRANSACTION AMOUNT   9.7
AUTHORIZATION CODE - 194403
Thank you, keep this receipt
"""


def test_prices_cut_off_at_the_edge_of_the_scan_are_read_when_they_add_up():
    r, items = _items(_CUT)
    assert r["fields"]["subtotal"] == "9.10" and r["fields"]["total"] == "9.70"
    assert [(d, t) for d, t, _ in items] == [("Egg Muffin Meal", "7.60"), ("M Orange Juice", "1.50")]
    assert all(f for _, _, f in items)                     # flagged: a 0 was added to each
    assert not any("does not equal" in w for w in r["warnings"])


def test_cut_off_prices_that_do_not_add_up_are_not_shown():
    _r, items = _items(_CUT.replace("M Orange Juice   1.5", "M Orange Juice   2.5"))
    assert items == []


# ------------------------------------------------------------------ re-reading the item area

def _line(text, cy, v=0, conf=90.0):
    return (cy, 20.0, text, conf)


def test_readings_are_lined_up_and_the_prices_that_add_up_are_chosen():
    readings = [
        [_line("GLAZED DONUTS 6PK   $4.99 F", 100), _line("WHEAT BREAD   $4.89 F", 140), _line("CHICKEN   $2.95 F", 180)],
        [_line("GLAZED DONUTS   4.99 F", 102), _line("WHEAT BREAD   $94.59", 141), _line("CHICKEN   $2.95", 181)],
        [_line("GLAZ DONUT 6PK   $4.99", 99), _line("WHEAT BREAD   4.89", 139), _line("CHICKEN FEET   $> 95", 179)],
    ]
    clusters = Z._clusters(readings)
    assert len(clusters) == 3
    picks = Z._exact_choice(clusters, Decimal("12.83"))
    assert picks == [(Decimal("4.99"),), (Decimal("4.89"),), (Decimal("2.95"),)]


def test_savings_and_return_value_lines_are_never_items():
    readings = [
        [_line("HAND CREAM   04155453963   A", 100), _line("MYREWARDS SAVINGS 6.75", 140), _line("RETURN VALUE 10.30", 180)],
        [_line("HAND CREAM   04155453963   A", 100), _line("RETURN Vat oe AHS 6.75", 141), _line("RETURN VALUE 10.30", 181)],
        [_line("HAND CREAM", 100), _line("BHA REEWS 6.75", 139), _line("AL ea", 179)],
    ]
    clusters = Z._clusters(readings)
    assert all(not c["votes"] for c in clusters)


def test_a_price_only_one_reading_saw_is_not_used_unless_it_makes_the_sum_exact():
    readings = [[_line("BREAD   $3.49", 100), _line("MILK   $2.19", 140)],
                [_line("BREAD   $3.49", 100), _line("MILK   $7.19", 140)],
                [_line("BREAD   3.49", 100), _line("MILK", 140)]]
    clusters = Z._clusters(readings)
    assert Z._agreed_choice(clusters, 3) == [(Decimal("3.49"),), ()]
    assert Z._exact_choice(clusters, Decimal("5.68")) == [(Decimal("3.49"),), (Decimal("2.19"),)]


def test_a_tilted_receipt_lines_up_by_the_slope_of_its_lines():
    def words(y_left, y_right, texts):
        n = len(texts)
        return [Word(t, 40 + i * 200, y_left + (y_right - y_left) * i / max(1, n - 1),
                     160 + i * 200, y_left + (y_right - y_left) * i / max(1, n - 1) + 20) for i, t in enumerate(texts)]
    lines = [words(100, 160, ["CHICKEN", "FEET", "0020351", "$2.95"]), words(150, 210, ["WHEAT", "BREAD", "x", "$4.89"])]
    slope = Z._slope(lines, 800)
    assert 0.08 < slope < 0.12
    # Only the right half of a line was read: it still lines up with the whole line.
    half = Z._line_box(lines[0][2:], "0020351 $2.95", slope, 400)[0]
    whole = Z._line_box(lines[0], "CHICKEN FEET 0020351 $2.95", slope, 400)[0]
    assert abs(half - whole) < 10


def test_the_item_re_read_never_runs_on_receipts_whose_items_already_add_up():
    text = """Corner Market
12/13/2026 1:10 PM
BREAD   3.49
MILK   2.19
Subtotal   5.68
Tax   0.00
Total   5.68
"""
    def fail(*_a):
        raise AssertionError("no extra reading")
    assert Z.reread_items(None, [], 1.0, text, fail) is None


# ------------------------------------------------------------------ common US receipt lines

def _read(text):
    r = _web_result(text)
    return [(i["quantity"], i["description"], i["line_total"]) for i in r["line_items"]], r


def test_quantity_at_unit_price_lines_under_the_name():
    items, _r = _read("""HILLTOP MARKET
12 Oak Ave
TOMATO SAUCE   1.03 F
BANANAS
4 @ 3.76   15.04 F
235572591311 2X4X8 STUD KD
27.32
2 IBUPROFEN 200MG
@ 10.68   21.36B
SUBTOTAL   64.75
TAX   0.00
TOTAL   64.75
VISA TEND   64.75
CHANGE DUE   0.00
THANK YOU FOR SHOPPING. CASHIER 4. KEEP YOUR RECEIPT
""")
    assert items == [("1", "TOMATO SAUCE", "1.03"), ("4", "BANANAS", "15.04"), ("1", "2X4X8 STUD KD", "27.32"),
                     ("2", "IBUPROFEN 200MG", "21.36")]


def test_savings_and_coupons_are_subtracted_and_compare_at_lines_are_not_items():
    items, r = _read("""FAIRVIEW FOODS
STORE 967
LAUNDRY DET   10.96 T
SC STORE CARD SAVINGS   1.50-
E 1322195   KS PAPER TWL   25.77 Y
356838   /1322195   2.00-
93 ACTIVEWEAR   40.81
498055 Compare At $65.30
SUBTOTAL   74.04
TAX   1.32
**** BALANCE   75.36
VISA   75.36
CHANGE   0.00
YOUR CASHIER TODAY WAS PAT. KEEP YOUR RECEIPT
""")
    assert [(d, t) for _q, d, t in items] == [("LAUNDRY DET", "10.96"), ("SC STORE CARD SAVINGS", "-1.50"),
                                             ("KS PAPER TWL", "25.77"), ("Discount", "-2.00"), ("93 ACTIVEWEAR", "40.81")]
    assert r["line_items_total"] == "74.04" and not r["line_item_issues"]
