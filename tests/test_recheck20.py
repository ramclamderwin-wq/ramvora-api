"""Owner's Claude in Chrome re-check 20 (December 2026), on the live server. All texts here are
made up; no customer document is used."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app import invoice_store, main
from app.web import _web_result
from tests.test_web_app import env, register, upload  # noqa: F401  (fixture)

_DINER = """Harbor Diner
6201 N Ocean Ave
Fort Lauderdale, FL 33308
Server Pat   Table 12
Guest count: 2
Ordered:   12/5/26 9:30 AM
2 Coffee   $6.56
1 Veggie Bowl
$14.99
1 Eggs with Toast   $11.99
Subtotal   $33.56
Tax   £2.35
Total   $35.91
Card Type   Contactless
Visa   xxxxxxxx2490
Approval Code   729475
Transaction Type   Sale
Amount   $35.91
Thank you, please come again. Receipt
"""


def test_a_lone_pound_sign_on_a_dollar_receipt_is_not_the_currency():
    r = _web_result(_DINER)
    assert r["fields"]["currency"] == "USD"
    assert not any("GBP" in w or "More than one currency" in w for w in r["warnings"])


def test_a_euro_sign_inside_a_product_name_is_not_the_currency():
    text = """SUPERSTORE
Save money. Live better.
ST# 5758 OP# 167 TE# 48 TR# 1215
GV 101N 50€ 078742349390   4.77 X
DOG FOOD 15L 004700000123   16.85 X
SUBTOTAL   21.62
TAX 1 7.000 %   1.51
TOTAL   23.13
DEBIT TEND   23.13
# ITEMS SOLD 2
"""
    r = _web_result(text)
    assert r["fields"]["currency"] != "EUR"
    assert not any("EUR" in w for w in r["warnings"])


def test_real_euro_amounts_are_still_euro():
    text = """Café Lumière
Rue de Rivoli 12, 75001 Paris
Facture 2026-118   Date: 05/12/2026
2 Café crème   € 7,20
1 Croissant   € 2,10
Total HT   € 9,30
TVA 10%   € 0,93
Total TTC   € 10,23
"""
    assert _web_result(text)["fields"]["currency"] == "EUR"


def test_items_two_cents_off_the_printed_subtotal_are_flagged():
    r = _web_result(_DINER)
    items = r["line_items"]
    assert [i["line_total"] for i in items] == ["6.56", "14.99", "11.99"]       # 33.54, paper says 33.56
    assert all("line_total" in i["fields_needing_review"] for i in items)
    assert any("33.54" in i["message"] and "33.56" in i["message"] for i in r["line_item_issues"])
    assert "line_items" in r["fields_needing_review"]


def test_items_that_add_up_exactly_are_not_flagged():
    r = _web_result(_DINER.replace("$6.56", "$6.58"))
    assert r["line_items"] and not any(i["fields_needing_review"] for i in r["line_items"])


def test_reading_time_leaves_room_for_the_item_re_read_on_the_slower_server():
    # The live server reads about 1.7x slower than a developer machine: a long receipt needs more
    # than 30 s, and the item re-read needs time after the first reading.
    assert main.OCR_REQUEST_BUDGET_SECONDS >= 60
    assert main.OCR_SECONDS_PER_EXTRA_PAGE >= 45
    assert main.OCR_MAX_REQUEST_BUDGET_SECONDS >= main.OCR_REQUEST_BUDGET_SECONDS + 10 * main.OCR_SECONDS_PER_EXTRA_PAGE


def test_an_upload_stuck_at_processing_shows_as_failed_when_the_list_is_opened(env):  # noqa: F811
    c = register(env)
    with invoice_store._connect() as conn:
        user_id, account_id = conn.execute("SELECT id, account_id FROM users WHERE email='owner@acme.test'").fetchone()
    old = invoice_store.start_document(account_id, user_id, "web", "s_p04.pdf", "")
    new = invoice_store.start_document(account_id, user_id, "web", "busy.pdf", "")
    long_ago = (datetime.now(timezone.utc) - timedelta(minutes=invoice_store.STALE_PROCESSING_MINUTES + 5)).isoformat()
    with invoice_store._connect() as conn:
        conn.execute("UPDATE invoice_documents SET created_at=? WHERE id=?", (long_ago, old))
    rows = {r["id"]: r for r in c.get("/web/api/invoices").json()["items"]}
    assert rows[old]["status"] == "failed"
    assert rows[new]["status"] == "processing"      # still within its reading time


def test_an_interrupted_upload_is_marked_failed_at_once(env):  # noqa: F811
    c = register(env)

    async def cancelled(*a, **k):
        raise asyncio.CancelledError()
    real = main._extract_upload
    main._extract_upload = cancelled
    try:
        with pytest.raises(BaseException):
            upload(c)
    finally:
        main._extract_upload = real
    rows = c.get("/web/api/invoices").json()["items"]
    assert rows and rows[0]["status"] == "failed"
