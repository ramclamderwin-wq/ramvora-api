"""The AI second reader: Claude re-reads only invoices whose free reading does not add up.

A fake client stands in for the Claude API, so no network call or cost happens here.
"""
from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pypdfium2 as pdfium
import pytest

from app import ai_fallback, jobs
from tests.test_web_app import INVOICE, env, pdf_bytes, register, upload  # noqa: F401  (env is a fixture)

SHORT = ["Acme Supplies LLC", "Invoice No: INV-1001", "Date: 2026-03-15", "Qty Description Unit Price Amount",
         "2 Olive oil 41.25 82.50", "Subtotal: 100.00", "Sales Tax: 8.25", "Total Due: USD 108.25"]


def line(desc, qty, price, total):
    return {"description": desc, "sku": None, "hs_code_as_printed": None, "quantity": qty, "unit_of_measure": None,
            "unit_price": price, "line_total": total, "currency": None, "country_of_origin": None}


GOOD = {"seller": {"name": "Acme Supplies LLC", "address": None, "tax_id": None}, "buyer": None,
        "invoice_number": "INV-1001", "invoice_date": "2026-03-15", "currency": "USD", "incoterm": None,
        "incoterm_place": None, "country_of_origin": None, "subtotal": "100.00", "discount": None, "freight": None,
        "insurance": None, "tax": "8.25", "total": "108.25",
        "line_items": [line("Olive oil", "2", "41.25", "82.50"), line("Paper towels", "3", "5.00", "15.00"),
                       line("Dish soap", "1", "2.50", "2.50")],
        "unreadable_or_uncertain": []}


class Fake:
    def __init__(self, payload=GOOD, fail=False):
        self.payload, self.fail, self.calls = payload, fail, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise TimeoutError("took too long")
        return SimpleNamespace(stop_reason="end_turn", model="claude-opus-5-5",
                               usage=SimpleNamespace(input_tokens=3000, output_tokens=900),
                               content=[SimpleNamespace(type="text", text=json.dumps(self.payload))])

    def pages_sent(self, n=-1):
        import base64
        block = self.calls[n]["messages"][0]["content"][0]
        doc = pdfium.PdfDocument(base64.standard_b64decode(block["source"]["data"]))
        try:
            return len(doc)
        finally:
            doc.close()


@pytest.fixture
def ai_on(monkeypatch):
    monkeypatch.setenv("RAMVORA_AI_ENABLED", "true")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    monkeypatch.setitem(ai_fallback._spend, "usd", 0.0)
    fake = Fake()
    monkeypatch.setattr(ai_fallback, "_default_client", lambda: fake)
    return fake


def test_off_unless_switched_on_and_a_key_is_set(env, monkeypatch):
    monkeypatch.delenv("RAMVORA_AI_ENABLED", raising=False)
    monkeypatch.delenv("QUILLVORA_AI_ENABLED", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    assert ai_fallback.enabled() is False
    monkeypatch.setenv("RAMVORA_AI_ENABLED", "true")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert ai_fallback.enabled() is False
    fake = Fake()
    monkeypatch.setattr(ai_fallback, "_default_client", lambda: fake)
    doc = upload(register(env), SHORT).json()
    assert fake.calls == [] and len(doc["result"]["line_items"]) == 1      # exactly as before


def test_an_invoice_that_adds_up_is_never_sent(env, ai_on):
    doc = upload(register(env), INVOICE).json()
    assert ai_on.calls == []
    assert "ai_reader" not in doc["result"]["extraction_metadata"]


def test_missing_lines_are_read_by_the_ai_and_explained(env, ai_on):
    doc = upload(register(env), SHORT).json()
    assert len(ai_on.calls) == 1 and ai_on.pages_sent() == 1
    r = doc["result"]
    assert [i["description"] for i in r["line_items"]] == ["Olive oil", "Paper towels", "Dish soap"]
    assert r["line_items_total"] == "100.00" and "line_items" not in r["fields_needing_review"]
    assert all(i.get("tax_category") for i in r["line_items"])          # lines still get categories
    assert any("AI reader" in w and "did not add up" in w for w in r["warnings"])
    assert r["extraction_metadata"]["ai_reader"]["line_items_checked"] is True
    assert r["fields"]["total"] == "108.25"


def test_an_ai_answer_that_does_not_add_up_is_not_trusted(env, ai_on):
    ai_on.payload = {**GOOD, "line_items": GOOD["line_items"][:2]}      # 97.50, not 100.00
    doc = upload(register(env), SHORT).json()
    r = doc["result"]
    assert len(ai_on.calls) == 1
    # The paid AI reading is used where the free reader doubted its lines, but still flagged
    # (owner, 2026-12-23: a paid reading must not be thrown away).
    assert [i["description"] for i in r["line_items"]] == ["Olive oil", "Paper towels"]
    assert "line_items" in r["fields_needing_review"]


def test_an_ai_failure_leaves_the_upload_as_it_was(env, ai_on):
    ai_on.fail = True
    r = upload(register(env), SHORT)
    assert r.status_code == 200 and len(r.json()["result"]["line_items"]) == 1
    assert "ai_reader" not in r.json()["result"]["extraction_metadata"]


def test_the_daily_spend_cap_stops_calls(env, ai_on, monkeypatch):
    monkeypatch.setenv("RAMVORA_AI_DAILY_LIMIT_USD", "0.01")
    c = register(env)
    upload(c, SHORT)
    upload(c, SHORT)
    assert len(ai_on.calls) == 1                                          # first call cost ~$0.03


def test_a_different_total_is_flagged_not_hidden():
    result = {"fields": {"supplier_name": "Acme", "subtotal": "100.00", "tax": "8.25", "total": "180.25"},
              "line_items": [line("Olive oil", "2", "41.25", "82.50") | {"fields_needing_review": []}],
              "line_item_issues": [], "fields_needing_review": [], "warnings": []}
    fake = Fake()
    assert ai_fallback.improve(result, pdf_bytes(SHORT), ".pdf", client=fake)
    # Claude's three lines add up to 108.25 to the cent (100.00 + 8.25 tax): taken, with a note, not hidden.
    assert result["fields"]["total"] == "108.25" and "total" not in result["fields_needing_review"]
    assert any("first read as 180.25" in w and "add up to it exactly" in w for w in result["warnings"])


def test_a_different_total_that_does_not_add_up_exactly_stays_flagged():
    result = {"fields": {"supplier_name": "Acme", "subtotal": "100.00", "tax": "8.25", "total": "180.25"},
              "line_items": [line("Olive oil", "2", "41.25", "82.50") | {"fields_needing_review": []}],
              "line_item_issues": [], "fields_needing_review": [], "warnings": []}
    near = {**GOOD, "total": "108.27"}       # within the 5-cent check, not to the cent
    assert ai_fallback.improve(result, pdf_bytes(SHORT), ".pdf", client=Fake(near))
    assert result["fields"]["total"] == "108.27" and "total" in result["fields_needing_review"]


TRADER = {**GOOD, "seller": {"name": "CORNER MARKET", "address": None, "tax_id": None}, "invoice_number": None,
          "invoice_date": "2026-12-22", "subtotal": None, "tax": None, "total": "26.79",
          "line_items": [line(d, None, None, t) for d, t in (("Coconut water", "3.99"), ("Lemon", "0.49"),
                         ("Pumpkin pie", "2.99"), ("Turmeric", "1.99"), ("Juice shot", "1.99"), ("Bottle deposit", "0.05"),
                         ("Juice shot ginger", "1.99"), ("Bottle deposit", "0.05"), ("Chili pepper", "1.99"),
                         ("Oranges", "5.99"), ("Garlic", "1.99"), ("Onions", "1.29"), ("Ginger", "1.99"))]}


def test_receipt_lines_without_unit_prices_are_used_and_not_over_flagged():
    # Owner's receipt (made-up copy here), 2026-12-23: free reader total 28.79, no items. Claude's 13
    # lines (no quantity or unit price printed) add up to 26.79 exactly.
    result = {"fields": {"supplier_name": "CORNER MARKET", "invoice_number": None, "invoice_date": None, "total": "28.79"},
              "line_items": [], "line_item_issues": [],
              "fields_needing_review": ["invoice_date", "invoice_number", "line_items", "supplier_name", "total"],
              "warnings": []}
    assert ai_fallback.improve(result, pdf_bytes(SHORT), ".pdf", client=Fake(TRADER))
    assert result["fields"]["total"] == "26.79" and len(result["line_items"]) == 13
    assert result["fields"]["invoice_date"] == "2026-12-22"
    assert result["fields_needing_review"] == []
    assert all(not i["fields_needing_review"] for i in result["line_items"])


def test_only_the_invoice_that_does_not_add_up_is_sent_with_its_own_pages():
    two = io.BytesIO()
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(two)
    for page in (INVOICE, SHORT):
        for i, text in enumerate(page):
            c.drawString(50, 760 - 20 * i, text)
        c.showPage()
    c.save()
    from app.web import _web_result
    first, second = _web_result("\n".join(INVOICE)), _web_result("\n".join(SHORT))
    result = {"invoices": [{"index": 1, "page_start": 1, "page_end": 1, "pages": 1, "status": "ok", **first},
                           {"index": 2, "page_start": 2, "page_end": 2, "pages": 1, "status": "ok", **second}]}
    fake, seen = Fake(), []
    ai_fallback.improve_upload(result, two.getvalue(), "two.pdf", client=fake, recategorise=seen.append)
    assert len(fake.calls) == 1 and fake.pages_sent() == 1
    assert len(result["invoices"][0]["line_items"]) == 3 and len(result["invoices"][1]["line_items"]) == 3
    assert seen == [result]


def test_large_files_send_only_the_invoices_own_pages(monkeypatch, ai_on):
    sent = []
    monkeypatch.setattr(jobs, "_part_pdf", lambda row, s, e: sent.append((s, e)) or pdf_bytes(SHORT))
    from app.web import _web_result
    part = _web_result("\n".join(SHORT))
    jobs._ai_second_read({"id": "job1"}, part, 4, 5)
    assert sent == [(4, 5)] and len(part["line_items"]) == 3
    clean = _web_result("\n".join(INVOICE))
    jobs._ai_second_read({"id": "job1"}, clean, 6, 6)
    assert sent == [(4, 5)]                                               # a clean invoice is not sent


def test_too_many_pages_for_one_invoice_are_not_sent(ai_on, monkeypatch):
    monkeypatch.setenv("RAMVORA_AI_MAX_PAGES", "3")
    from app.web import _web_result
    part = _web_result("\n".join(SHORT))
    assert ai_fallback.improve(part, b"%PDF", ".pdf", pages=4) is False and ai_on.calls == []


def test_lines_that_add_up_but_have_a_flagged_detail_are_not_sent_unless_asked(monkeypatch):
    from app.web import _web_result
    part = _web_result("\n".join(INVOICE))
    part["line_items"][1]["fields_needing_review"] = ["unit_of_measure"]
    assert ai_fallback.problems(part) == []
    monkeypatch.setenv("RAMVORA_AI_RECHECK_FLAGGED_LINES", "true")
    assert ai_fallback.problems(part) == ["some line items could not be read cleanly"]


def test_every_ai_call_is_logged_at_warning_level():
    # The live server only shows warnings and above; a failed AI call must not be invisible.
    import inspect
    from app import ai_fallback
    src = inspect.getsource(ai_fallback.improve)
    assert 'logger.warning("ai_reader called ok=%s' in src


RESTAURANT = {**GOOD, "seller": {"name": "Harbor Grill", "address": None, "tax_id": None}, "invoice_number": None,
              "invoice_date": "2025-02-16", "subtotal": "71.04", "tax": "4.97", "tip": "13.68", "total": "89.69",
              "line_items": [line("Burger", "2", None, "37.46"), line("Shrimp Basket", "2", None, "28.96"),
                             line("Key Lime Pie", "1", None, "4.62")]}


def _restaurant_result(total="76.01"):
    return {"fields": {"supplier_name": None, "subtotal": None, "tax": None, "total": total},
            "line_items": [], "line_item_issues": [], "fields_needing_review": ["total"], "warnings": []}


def test_a_restaurant_total_includes_the_tip():
    # Live 2026-12-23 (made-up photo): Amount 76.01 + Tip 13.68 = Total 89.69 was kept as 76.01.
    result = _restaurant_result()
    assert ai_fallback.improve(result, pdf_bytes(SHORT), ".pdf", client=Fake(RESTAURANT))
    f = result["fields"]
    assert (f["subtotal"], f["tax"], f["tip"], f["total"]) == ("71.04", "4.97", "13.68", "89.69")
    assert "total" not in result["fields_needing_review"]
    assert any("first read as 76.01" in w and "tip of 13.68" in w for w in result["warnings"])


def test_a_tip_that_does_not_add_up_does_not_change_the_total():
    result = _restaurant_result()
    ai_fallback.improve(result, pdf_bytes(SHORT), ".pdf", client=Fake({**RESTAURANT, "tip": "12.00"}))
    assert result["fields"]["total"] == "76.01" and "tip" not in result["fields"]
    assert "total" in result["fields_needing_review"]


def test_the_ai_form_asks_for_the_tip():
    from app.ai_extraction import AI_INSTRUCTIONS, AI_SCHEMA
    assert "tip" in AI_SCHEMA["properties"] and "tip" in AI_SCHEMA["required"]
    assert "after the tip" in AI_INSTRUCTIONS


def test_a_total_smaller_than_an_item_is_sent_to_the_ai():
    # Live 2026-12-23: "Total Bottle Deposit $0.10" taken as the total; two $0.05 deposit lines "added up".
    # Items match the subtotal, so they "add up", but the total is smaller than one item.
    result = {"fields": {"supplier_name": "Corner Market", "subtotal": "6.09", "total": "0.10"},
              "line_items": [{"description": "Bottle Deposit", "line_total": "0.10"},
                             {"description": "Oranges", "line_total": "5.99"}]}
    assert "the total is smaller than one of the line items" in ai_fallback.problems(result)
    ok = {"fields": {"supplier_name": "Corner Market", "total": "6.09"},
          "line_items": [{"description": "Bottle Deposit", "line_total": "0.10"},
                         {"description": "Oranges", "line_total": "5.99"}]}
    assert ai_fallback.problems(ok) == []


def test_a_doubted_supplier_is_replaced_by_the_ai_reading():
    # Owner's receipt photo (made-up copy here), 2026-12-23: the free reader took "BSITE FOR CO" from
    # "SEE WEBSITE FOR COMPLETE RULES" and flagged it; Claude read the store name.
    ai = {**GOOD, "seller": {"name": "Corner Outlet", "address": None, "tax_id": None}}
    result = {"fields": {"supplier_name": "BSITE FOR CO", "subtotal": "100.00", "tax": "8.25", "total": "108.25"},
              "line_items": [], "line_item_issues": [], "fields_needing_review": ["line_items", "supplier_name"],
              "warnings": []}
    assert ai_fallback.improve(result, pdf_bytes(SHORT), ".pdf", client=Fake(ai))
    assert result["fields"]["supplier_name"] == "Corner Outlet"
    assert any("first read as BSITE FOR CO" in w for w in result["warnings"])


def test_a_supplier_the_free_reader_was_sure_of_is_kept():
    ai = {**GOOD, "seller": {"name": "Corner Outlet", "address": None, "tax_id": None}}
    result = {"fields": {"supplier_name": "Acme", "subtotal": "100.00", "tax": "8.25", "total": "108.25"},
              "line_items": [], "line_item_issues": [], "fields_needing_review": ["line_items"], "warnings": []}
    assert ai_fallback.improve(result, pdf_bytes(SHORT), ".pdf", client=Fake(ai))
    assert result["fields"]["supplier_name"] == "Acme"


def test_a_doubted_total_and_lines_are_replaced_even_when_they_do_not_add_up():
    # A paid AI reading is used wherever the free reader doubted itself, flagged for checking.
    ai = {**GOOD, "total": "13.66", "subtotal": "12.53", "tax": "1.13",
          "line_items": [line("Water", None, None, "1.49"), line("Haircare", None, None, "9.99")]}   # misread: does not add up
    result = {"fields": {"supplier_name": "Corner Outlet", "subtotal": None, "tax": None, "total": "1366"},
              "line_items": [line("junk", None, None, "0.05")], "line_item_issues": [],
              "fields_needing_review": ["line_items", "total"], "warnings": []}
    assert ai_fallback.improve(result, pdf_bytes(SHORT), ".pdf", client=Fake(ai))
    f = result["fields"]
    assert (f["total"], f["subtotal"], f["tax"]) == ("13.66", "12.53", "1.13")
    assert [i["description"] for i in result["line_items"]] == ["Water", "Haircare"]
    assert {"total", "line_items"} <= set(result["fields_needing_review"])     # not adding up: still checked


def test_a_total_the_free_reader_was_sure_of_is_not_replaced_by_lines_that_do_not_add_up():
    ai = {**GOOD, "total": "99.00", "line_items": [line("Water", None, None, "1.49")]}
    result = {"fields": {"supplier_name": "Acme", "subtotal": "100.00", "tax": "8.25", "total": "108.25"},
              "line_items": [], "line_item_issues": [], "fields_needing_review": ["line_items"], "warnings": []}
    assert ai_fallback.improve(result, pdf_bytes(SHORT), ".pdf", client=Fake(ai))
    assert result["fields"]["total"] == "108.25"


PANDA = {**GOOD, "seller": {"name": "Corner Wok", "address": None, "tax_id": None}, "invoice_number": "136850",
         "subtotal": "17.20", "tax": "1.94", "total": "19.14",
         "line_items": [line("2 Item Plate", None, None, "11.50"), line("Orange Chicken", None, None, None),
                        line("Chow Mein", None, None, None), line("Drink", None, None, "5.70")]}


def test_two_readers_agreeing_clears_the_flags():
    # Owner's restaurant receipt (made-up copy here), 2026-12-24: Claude read the same store, number and
    # amounts as the free reader, which add up, yet every flag stayed because nothing "changed".
    result = {"fields": {"supplier_name": "Corner Wok #0618", "invoice_number": "136850", "subtotal": "17.20",
                         "tax": "1.94", "total": "19.14"},
              "line_items": [], "line_item_issues": [],
              "fields_needing_review": ["invoice_number", "subtotal", "supplier_name", "tax", "total"], "warnings": []}
    assert ai_fallback.improve(result, pdf_bytes(SHORT), ".pdf", client=Fake(PANDA))
    assert result["fields"]["supplier_name"] == "Corner Wok #0618"
    assert result["fields_needing_review"] == []
    assert [i["line_total"] for i in result["line_items"]] == ["11.50", "0.00", "0.00", "5.70"]


def test_agreeing_amounts_that_do_not_add_up_stay_flagged():
    ai = {**PANDA, "total": "19.40", "line_items": []}
    result = {"fields": {"supplier_name": "Corner Wok", "subtotal": "17.20", "tax": "1.94", "total": "19.40"},
              "line_items": [], "line_item_issues": [], "fields_needing_review": ["supplier_name", "total"],
              "warnings": []}
    ai_fallback.improve(result, pdf_bytes(SHORT), ".pdf", client=Fake(ai))
    assert "total" in result["fields_needing_review"] and "supplier_name" not in result["fields_needing_review"]
