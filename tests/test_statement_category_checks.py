"""Saved statements list: totals can add up while some categories are only guesses. The list and
the statement page say how many still need checking (owner request 2026-12-16). Made-up data."""
from __future__ import annotations

from app import invoice_store, statement_store
from tests.test_saved_statements import on, read  # noqa: F401 (fixture)
from tests.test_web_app import env, register  # noqa: F401 (fixture)

UNSURE = ("check", "uncategorised")


def _unsure(statement):
    return [i for i, r in enumerate(statement["transactions"]) if r.get("category_status") in UNSURE]


def test_the_list_counts_categories_to_check_next_to_totals_add_up(on):  # noqa: F811
    c = register(on)
    st = read(c).json()
    opened = c.get(f"/web/api/statements/{st['id']}").json()["statement"]
    item = c.get("/web/api/statements").json()["items"][0]
    assert item["balance_matches"] is True
    assert item["categories_to_check"] == len(_unsure(opened))


def test_confirming_a_category_lowers_the_count(on):  # noqa: F811
    c = register(on)
    st = read(c).json()
    opened = c.get(f"/web/api/statements/{st['id']}").json()["statement"]
    rows = opened["transactions"]
    # Make one row a guess, as the reader does for an unknown payee, then confirm it.
    rows[0]["category"], rows[0]["category_status"] = "office_expense", "check"
    for r in rows[1:]:
        r["category_status"] = "customer_set"
    assert c.post(f"/web/api/statements/{st['id']}/rows", json={"rows": rows}).status_code == 200
    assert c.get("/web/api/statements").json()["items"][0]["categories_to_check"] == 1
    r = c.post(f"/web/api/statements/{st['id']}/category", json={"row": 0, "category": rows[0]["category"]})
    assert r.status_code == 200, r.text
    assert c.get("/web/api/statements").json()["items"][0]["categories_to_check"] == 0


def test_statements_saved_before_the_count_existed_get_it_once(on):  # noqa: F811
    c = register(on)
    st = read(c).json()
    with invoice_store._connect() as conn:
        row = conn.execute("SELECT summary_enc FROM bank_statements WHERE id=?", (st["id"],)).fetchone()
        old = invoice_store._dec(row["summary_enc"])
        old.pop("categories_to_check")
        conn.execute("UPDATE bank_statements SET summary_enc=? WHERE id=?", (invoice_store._enc(old), st["id"]))
    opened = c.get(f"/web/api/statements/{st['id']}").json()["statement"]
    assert c.get("/web/api/statements").json()["items"][0]["categories_to_check"] == len(_unsure(opened))
    with invoice_store._connect() as conn:
        row = conn.execute("SELECT summary_enc FROM bank_statements WHERE id=?", (st["id"],)).fetchone()
    assert "categories_to_check" in invoice_store._dec(row["summary_enc"])     # kept, not counted again


def test_the_count_ignores_chosen_and_remembered_categories():
    statement = {"transactions": [{"category_status": s} for s in
                                  ("suggested", "check", "uncategorised", "remembered", "customer_set", None)]}
    assert statement_store.categories_to_check(statement) == 2
