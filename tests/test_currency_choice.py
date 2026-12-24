"""Currency chosen before uploading (owner request 2026-12-05). Left on "Auto" (the default),
results are exactly as before. A chosen currency replaces what the reader found, no longer needs
review, warns if the document showed another currency, and never converts amounts."""
from __future__ import annotations

import copy

from app import currency_choice as cc, jobs
from tests.test_background_jobs import big, ocr, storage_key  # noqa: F401 (fixtures)
from tests.test_web_app import env, pdf_bytes, register, upload  # noqa: F401 (fixture)

DOLLAR_ONLY = ["Acme Supplies LLC", "Invoice No: INV-1001", "Date: 2026-03-15", "Subtotal: $100.00",
               "Sales Tax: $8.25", "Total Due: $108.25"]


def result(currency="USD", review=("currency", "supplier_name")):
    return {"fields": {"currency": currency, "total": "108.25"}, "fields_needing_review": list(review),
            "warnings": ["Currency USD was inferred from a '$' sign (no currency code printed); confirm it.",
                         "Supplier name was not confidently identified."], "review_required": True}


def test_no_choice_changes_nothing():
    r = result()
    assert cc.apply(copy.deepcopy(r), None) == r and cc.apply(copy.deepcopy(r), "") == r


def test_chosen_currency_replaces_the_reading_and_needs_no_review():
    r = cc.apply(result(), "USD")
    assert r["fields"]["currency"] == "USD" and r["fields"]["total"] == "108.25"
    assert r["fields_needing_review"] == ["supplier_name"]
    assert not any("Currency" in w for w in r["warnings"]) and r["currency_source"] == "customer_choice"
    assert r["review_required"] is True                     # supplier still needs review
    r = cc.apply(result(review=("currency",)), "USD")
    assert r["review_required"] is False


def test_a_different_printed_currency_is_warned_about_but_the_choice_wins():
    r = cc.apply(result(currency="EUR", review=()), "USD")
    assert r["fields"]["currency"] == "USD"
    assert any("appears to show EUR" in w and "not converted" in w for w in r["warnings"])


def test_each_invoice_in_a_multi_invoice_file_gets_the_choice():
    r = {"fields": {"currency": None}, "invoices": [{"fields": {"currency": None}}, {"fields": {"currency": "MXN"}}]}
    cc.apply(r, "JMD")
    assert [p["fields"]["currency"] for p in r["invoices"]] == ["JMD", "JMD"] and r["fields"]["currency"] == "JMD"


def test_only_known_codes():
    assert cc.valid(" usd ") == "USD" and cc.valid("") is None and cc.valid(None) is None
    assert "XCD" in cc.CHOICES and cc.CHOICES[0] == "USD"
    for bad in ("US", "DOLLARS", "XXX"):
        try:
            cc.valid(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


# --- website -------------------------------------------------------------------------------

def test_website_upload_without_a_choice_is_exactly_as_before(env):
    c = register(env)
    plain = c.post("/web/api/invoices", files={"file": ("a.pdf", pdf_bytes(DOLLAR_ONLY), "application/pdf")}).json()
    empty = c.post("/web/api/invoices", files={"file": ("a.pdf", pdf_bytes(DOLLAR_ONLY), "application/pdf")},
                   data={"currency": ""}).json()
    assert plain["result"] == empty["result"]
    # A plain '$' counts as US dollars without a flag (owner's decision 2026-12-23).
    assert plain["result"]["fields"]["currency"] == "USD"
    assert "currency" not in plain["result"]["fields_needing_review"]


def test_website_upload_with_a_chosen_currency(env):
    c = register(env)
    assert c.get("/web/api/me").json()["currency_choices"][0] == "USD"
    d = c.post("/web/api/invoices", files={"file": ("a.pdf", pdf_bytes(DOLLAR_ONLY), "application/pdf")},
               data={"currency": "usd"}).json()
    assert d["result"]["fields"]["currency"] == "USD" and d["currency"] == "USD"
    assert "currency" not in d["result"]["fields_needing_review"] and "currency" not in d["needs_review"]
    # Shown in the list and exports like any other value.
    rows = c.get("/web/api/invoices").json()["items"]
    assert rows[0]["currency"] == "USD"
    # A printed USD invoice uploaded as TTD: saved as TTD, with a warning; amounts unchanged.
    d = upload(c).json()
    t = c.post("/web/api/invoices", files={"file": ("b.pdf", pdf_bytes(), "application/pdf")}, data={"currency": "TTD"}).json()
    assert t["result"]["fields"]["currency"] == "TTD" and t["result"]["fields"]["total"] == d["result"]["fields"]["total"]
    assert any("appears to show USD" in w for w in t["result"]["warnings"])


def test_unknown_currency_is_refused_before_anything_is_charged(env):
    c = register(env)
    before = c.get("/web/api/me").json()["usage"]["used"]
    r = c.post("/web/api/invoices", files={"file": ("a.pdf", pdf_bytes(), "application/pdf")}, data={"currency": "XXX"})
    assert r.status_code == 422 and "Choose a currency" in r.json()["error"]["message"]
    assert c.get("/web/api/me").json()["usage"]["used"] == before and c.get("/web/api/invoices").json()["total"] == 0


def test_large_file_read_in_the_background_keeps_the_choice(env, ocr):
    c = register(env)
    job = c.post("/web/api/invoices", files={"file": ("stack.pdf", big(18), "application/pdf")},
                 data={"currency": "CAD"}).json()["job"]
    jobs.run_until_idle()
    rows = c.get("/web/api/invoices", params={"job": job["id"], "limit": 100}).json()["items"]
    done = [r for r in rows if r["status"] == "done"]
    assert done and all(r["currency"] == "CAD" for r in done)
    # (Without a choice, background files are covered by tests/test_background_jobs.py, unchanged.)


def test_old_database_gets_the_new_column(tmp_path, monkeypatch):
    import sqlite3
    from app.security import init_db
    db = tmp_path / "old.db"
    monkeypatch.setenv("DATABASE_PATH", str(db))
    init_db()
    with sqlite3.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(background_jobs)")}
        assert "currency" in cols and conn.execute("PRAGMA user_version").fetchone()[0] >= 10
    init_db()  # running again is harmless


def test_upload_page_offers_auto_first():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "app.html").read_text()
    assert 'h("option", {value: ""}, "Auto (website reads it from each document)")' in html
