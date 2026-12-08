"""Owner's real statement (2026-12-08) read as "No transactions were found": an online-banking export with
a row number before each date. Made-up copy of the layout in tests/statement_samples.numbered_export."""
from __future__ import annotations

from decimal import Decimal

from app import statement_store
from app import transaction_categories as tc
from tests import statement_samples as ss
from tests.test_bank_statements import read


def test_numbered_export_is_read_row_by_row_and_checked_against_the_printed_totals():
    data, key = ss.numbered_export()
    st = read(data)
    got = [(t["date"], t["description"], t["money_out"], t["money_in"]) for t in st["transactions"]]
    f = lambda v: None if v is None else f"{Decimal(v):.2f}"
    assert got == [(r["date"], r["description"], f(r["money_out"]), f(r["money_in"])) for r in key["rows"]]
    # The wrapped first row keeps its description and gets the amount from the line below; the
    # Reference column's "0" and the bank's code ("404167") are not part of the description.
    assert st["transactions"][0]["description"].endswith("10900001")
    assert st["printed_totals"] == {"money_out": key["total_out"], "money_in": key["total_in"]}
    assert st["check"]["balance_matches"] is True and st["check"]["basis"] == "printed_totals"
    assert st["opening_balance"] is None and st["flagged_count"] == 0 and not st["warnings"]
    assert st["currency"] == "USD" and st["date_order"] == "dmy"


def test_a_misread_is_caught_by_the_printed_totals():
    data, _ = ss.numbered_export(total_out="4000.00")
    st = read(data)
    assert st["check"]["balance_matches"] is False
    assert any("off by" in w and "totals printed" in w for w in st["warnings"])


def test_corrections_on_a_saved_statement_are_rechecked_against_the_printed_totals():
    st = read(ss.numbered_export()[0])
    st["transactions"][3]["money_out"] = "710.00"
    statement_store._recheck(st)
    assert st["check"]["balance_matches"] is False and st["check"]["money_out_difference"] == "10.00"
    st["transactions"][3]["money_out"] = "700.00"
    statement_store._recheck(st)
    assert st["check"]["balance_matches"] is True


def test_bank_charge_wording_is_suggested_as_bank_fees():
    tc_rows = {t["description"]: tc.suggest(t)[:2] for t in read(ss.numbered_export()[0])["transactions"]}
    assert tc_rows["Outgoing ACH IFT TRF Char"] == ("bank_fees", "suggested")
    assert tc_rows["CORPORATE PAYMENT COMMISSION"] == ("bank_fees", "suggested")
    assert tc_rows["Mthly Account Service Fee"] == ("bank_fees", "suggested")
    assert tc_rows["ACH INC BB Example Client A 10900002"] == ("income", "check")


def test_a_row_number_is_not_mistaken_for_a_day():
    """"12 Dec 2026 ..." is still a date, not row 12 followed by "Dec 2026"."""
    data, key = ss.layout_c()
    assert [t["date"] for t in read(data)["transactions"]] == [r["date"] for r in key["rows"]]
