"""Bookkeeper review 2026-12-22: wrong balances, wrong dates, missed payments and credits. Made-up
statements in more US layouts; each must read exactly, with balances that check."""
import threading
from collections import Counter

import pytest

from app import bank_statements as bs
from tests import statement_samples_more as more

SAMPLES = more.build()


def read(data):
    st, _, _ = bs.read_pdf(data, max_pages=50, max_scanned=15, lock=threading.Lock(), render_scan=None, ocr_words=None)
    return st


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_more_layouts_read_exactly(name):
    data, key = SAMPLES[name]
    st = read(data)
    assert Counter((t["date"], t["money_out"], t["money_in"]) for t in st["transactions"]) == Counter(tuple(r) for r in key["rows"])
    assert (st["opening_balance"], st["closing_balance"]) == (key["opening"], key["closing"])
    assert st["document_type"] == ("credit_card_statement" if key["card"] else "bank_statement")
    assert st["check"]["balance_matches"] is True


def test_card_payments_in_their_own_section_are_money_in():
    st = read(SAMPLES["card_sections"][0])
    paid = {t["description"]: t["money_in"] for t in st["transactions"] if t["money_in"]}
    assert paid == {"AUTOPAY PAYMENT RECEIVED": "1000.00", "RETURN: SUNRISE HARDWARE TUCSON AZ": "64.20",
                    "CASH BACK REWARDS REDEMPTION": "12.50"}


def test_dates_without_a_year_take_it_from_the_statement_date():
    st = read(SAMPLES["trailing_minus"][0])
    assert {t["date"][:4] for t in st["transactions"]} == {"2025"}


def test_an_unreadable_amount_is_worked_out_from_the_balance_and_flagged():
    st = read(SAMPLES["unreadable_amount"][0])
    last = st["transactions"][-1]
    assert (last["money_in"], last["needs_review"]) == ("1.37", True)
    assert any("running balance" in n for n in last["notes"])


def test_two_accounts_on_one_statement_are_named():
    st = read(SAMPLES["cu_two_accounts"][0])
    assert any("2 accounts" in w for w in st["warnings"])
    assert not any(t["needs_review"] for t in st["transactions"])
